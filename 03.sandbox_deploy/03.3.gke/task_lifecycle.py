#!/usr/bin/env python3
"""ARCHIVE / DELETE of one task (Cloud Build step, runs as tf-manager).

  archive : stop (replicas 0 / VM stop) -> snapshot every data disk ->
            remove the task's routes from the shared URL map ->
            task document: running=false, lifecycle ARCHIVED
            Restore = an UPDATE with running=true (a build adds the routes back).
  delete  : archive steps -> delete the task's backend services, Deployments and
            Services -> Infrastructure Manager deployment of the last stage is
            deleted with ABANDON (Terraform forgets it; nothing else is removed) ->
            lifecycle DELETED.
            Kept on purpose: project, group, BigQuery/GCS data, namespace, PVC/PV
            and the disks. Removing those is a separate, approved manual step.

Usage: task_lifecycle.py archive|delete gs://<bundles>/requests/<id>/lifecycle/approved-request.json
"""
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reconcile_postdeploy as base  # noqa: E402  (same image: gcloud / kubectl helpers)

VOLUME_HANDLE_RE = re.compile(r"projects/([^/]+)/zones/([^/]+)/disks/([^/]+)$")


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(uri, env):
    return json.loads(base.gcloud("storage", "cat", uri, env=env, quiet=True))


def write_json(uri, value, env):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False)
    base.gcloud("storage", "cp", stream.name, uri, env=env, quiet=True)


def pods_of(workload):
    """(pod name, claim, deployment, containers) of each Pod; same naming as 50-workload."""
    if "pods" in workload:
        return [(pod["name"], f"data-{pod['name']}", f"jupyter-{pod['name']}", pod["containers"])
                for pod in workload["pods"]]
    return [("", "data", "jupyter", workload["containers"])]


def stop_task(document, env):
    workload, task = document["workload"], document["task"]["name"]
    if workload.get("compute", "gke") == "vm":
        base.gcloud("compute", "instances", "stop", env["VM_NAME"], f"--zone={workload['storage']['zone']}",
                    f"--project={env['SBX_GKE_PROJECT']}", "--quiet", env=env)
        return
    namespace = workload["namespace"]
    for _, _, deployment, _ in pods_of(workload):
        base.run(["kubectl", "scale", f"deployment/{deployment}", "--replicas=0", f"--namespace={namespace}"],
                 env=env, quiet=True)
    # The disks must be detached before the snapshot (a consistent copy).
    try:
        base.run(["kubectl", "wait", "--for=delete", "pod", f"--selector=sandbox/task={task}",
                  f"--namespace={namespace}", "--timeout=300s"], env=env, quiet=True)
    except RuntimeError as error:
        if "no matching resources" not in str(error).lower():
            raise
    print(f"[OK] {task}: stopped", flush=True)


def task_disks(document, env):
    """(label, zone, disk) of every data disk of the task."""
    workload, task = document["workload"], document["task"]["name"]
    if workload.get("compute", "gke") == "vm":
        storage = workload["storage"]
        return [("vm", storage["zone"], storage.get("existing_disk") or f"disk-sbx-{task}-gpu-data")]
    disks = []
    for pod, claim, _, _ in pods_of(workload):
        volume = base.run(["kubectl", "get", "pvc", claim, f"--namespace={workload['namespace']}",
                           "--output=jsonpath={.spec.volumeName}"], env=env, quiet=True).strip()
        if not volume:
            print(f"[WARN] {claim}: not bound to a disk (never started); no snapshot", flush=True)
            continue
        handle = base.run(["kubectl", "get", "pv", volume, "--output=jsonpath={.spec.csi.volumeHandle}"],
                          env=env, quiet=True).strip()
        match = VOLUME_HANDLE_RE.search(handle)
        if not match:
            raise RuntimeError(f"{claim}: unexpected volume handle {handle!r}")
        disks.append((pod or "data", match.group(2), match.group(3)))
    return disks


def snapshot_name(task, label, stamp):
    name = re.sub(r"[^a-z0-9-]+", "-", f"snap-{task}-{label}-{stamp}".lower())
    return name[:63].rstrip("-")


def snapshot_disks(document, request_id, env):
    task, project = document["task"]["name"], env["SBX_GKE_PROJECT"]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    names = []
    for label, zone, disk in task_disks(document, env):
        name = snapshot_name(task, label, stamp)
        base.gcloud("compute", "snapshots", "create", name, f"--project={project}", f"--source-disk={disk}",
                    f"--source-disk-zone={zone}",
                    f"--labels=sandbox-task={task},sandbox-request={request_id.lower()[:63]}",
                    f"--description=sandbox {task} {label} before {request_id}", env=env)
        print(f"[OK] snapshot {name} <- {zone}/{disk}", flush=True)
        names.append(name)
    return names


def task_backends(document):
    task = document["task"]["name"]
    return [base.backend_name(task, container["name"], pod)
            for pod, _, _, containers in pods_of(document["workload"]) for container in containers]


def remove_routes(config, backends):
    """Drop path rules and host-scheme matchers that send traffic to these
    backends. Returns True when the map changed."""
    def ours(service):
        return any(base._same_service(service, name) for name in backends)

    changed = False
    removed_matchers = set()
    for matcher in config.get("pathMatchers", []):
        rules = matcher.get("pathRules", [])
        kept = [rule for rule in rules if not ours(rule.get("service", ""))]
        if len(kept) != len(rules):
            matcher["pathRules"] = kept
            changed = True
        if not matcher.get("pathRules") and ours(matcher.get("defaultService", "")):
            removed_matchers.add(matcher["name"])
    if removed_matchers:
        config["pathMatchers"] = [item for item in config["pathMatchers"] if item["name"] not in removed_matchers]
        config["hostRules"] = [item for item in config.get("hostRules", [])
                               if item.get("pathMatcher") not in removed_matchers]
        changed = True
    for matcher in config.get("pathMatchers", []):
        if "pathRules" in matcher and not matcher["pathRules"]:
            del matcher["pathRules"]
    return changed


def detach_from_url_map(document, env):
    import yaml

    project, region, name = env["SBX_GKE_PROJECT"], env["GCP_REGION"], env["SHARED_URL_MAP_NAME"]
    backends = task_backends(document)
    for attempt in range(6):
        config = yaml.safe_load(base.gcloud("compute", "url-maps", "export", name, f"--project={project}",
                                            f"--region={region}", env=env, quiet=True))
        if not remove_routes(config, backends):
            print("[OK] URL map has no route of this task", flush=True)
            return
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as stream:
            yaml.safe_dump(config, stream)
        try:
            # The exported fingerprint makes the import fail if another change came in between.
            base.gcloud("compute", "url-maps", "import", name, f"--project={project}", f"--region={region}",
                        f"--source={stream.name}", "--quiet", env=env)
            print(f"[OK] URL map: routes of {', '.join(backends)} removed", flush=True)
            return
        except RuntimeError as error:
            if "fingerprint" not in str(error).lower() and "412" not in str(error):
                raise
            print(f"[RETRY] URL map changed concurrently (attempt {attempt + 1})", flush=True)
            time.sleep(5 + attempt * 5)
    raise RuntimeError("URL map update kept conflicting with other changes; retry the request")


def delete_workload(document, env):
    project, region = env["SBX_GKE_PROJECT"], env["GCP_REGION"]
    workload = document["workload"]
    if workload.get("compute", "gke") != "vm":
        for backend in task_backends(document):
            if base.gcloud_describe_or_none(["compute", "backend-services", "describe", backend,
                                             f"--project={project}", f"--region={region}"], env=env):
                base.gcloud("compute", "backend-services", "delete", backend, f"--project={project}",
                            f"--region={region}", "--quiet", env=env)
                print(f"[OK] backend service {backend} deleted", flush=True)
        for _, _, deployment, _ in pods_of(workload):
            base.run(["kubectl", "delete", f"deployment/{deployment}", f"service/{deployment}",
                      f"--namespace={workload['namespace']}", "--ignore-not-found"], env=env)
    if env.get("LAST_DEPLOYMENT"):
        if base.gcloud_describe_or_none(["infra-manager", "deployments", "describe", env["LAST_DEPLOYMENT"]], env=env):
            # ABANDON: Terraform forgets the resources; disks, PVC and namespace stay.
            base.gcloud("infra-manager", "deployments", "delete", env["LAST_DEPLOYMENT"],
                        "--delete-policy=abandon", "--quiet", env=env)
            print(f"[OK] {env['LAST_DEPLOYMENT']} deleted (ABANDON)", flush=True)


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("archive", "delete"):
        raise SystemExit("usage: task_lifecycle.py archive|delete gs://.../approved-request.json")
    action, request_uri = sys.argv[1], sys.argv[2]
    env = dict(os.environ)
    env.pop("CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT", None)

    operation = read_json(request_uri, env)
    task = operation["task"]
    applied_uri = f"gs://{env['BUNDLE_BUCKET']}/tasks/{task}/applied-request.json"
    document = read_json(applied_uri, env)
    vm = document["workload"].get("compute", "gke") == "vm"
    if not vm:
        gke = document["gke"]
        base.gcloud("container", "clusters", "get-credentials", gke["cluster_name"], f"--project={gke['project_id']}",
                    f"--location={gke['location']}",
                    "--dns-endpoint" if env.get("GKE_ENDPOINT_MODE", "dns") == "dns" else "--internal-ip", env=env)

    stop_task(document, env)
    snapshots = []
    if operation.get("options", {}).get("snapshot", True):
        snapshots = snapshot_disks(document, operation["request_id"], env)
    if not vm:
        detach_from_url_map(document, env)
    if action == "delete":
        delete_workload(document, env)

    document["workload"]["running"] = False
    for pod in document["workload"].get("pods", []):
        pod["running"] = False
    document["document_version"] = document.get("document_version", 0) + 1
    document["lifecycle"] = {"status": "ARCHIVED" if action == "archive" else "DELETED", "changed_at": now(),
                             "request_id": operation["request_id"], "snapshots": snapshots}
    write_json(applied_uri, document, env)
    result = {"task": task, "action": action.upper(), "lifecycle": document["lifecycle"]["status"],
              "snapshots": snapshots, "finished_at": now()}
    write_json(request_uri.rsplit("/", 1)[0] + "/lifecycle-result.json", result, env)
    print(f"[OK] {task}: {result['lifecycle']} (snapshots: {', '.join(snapshots) or 'none'})", flush=True)


if __name__ == "__main__":
    main()
