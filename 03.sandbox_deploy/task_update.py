"""Builds the UPDATE request for update-task.sh.

    task_update.py <current task document> <release.json> <out file> key=value ...

It starts from the task document the Provisioner holds (GET /tasks/<task>),
changes the given values and writes the whole document back as an UPDATE, the
same way the portal does. Keys:

    running=true|false        start / stop
    cpu=<n> memory_gib=<n>    size of the Pod
    disk_gb=<n>               data disk (grow only)
    image=<uri@sha256:...>    image of the first container
    pip=<a,b,...>             pip packages ("pip=" removes the list)
    upgrade_pip=true|false
    stop=HH:MM start=HH:MM    schedule ("stop=" removes the value)
    exempt_until=YYYY-MM-DD   no automatic stop until this day ("exempt_until=" removes it)
    gpu=<model>[:<count>]     attach or change the Pod GPU, e.g. gpu=nvidia-l4:1 ("gpu=" removes it)
    env.<NAME>=<value>        environment variable of every container ("env.<NAME>=" removes it)
    host.<IP>=<name>[,<name>] /etc/hosts entry of every Pod ("host.<IP>=" removes it)
    hostname=<name>           hostname of the Pod (Pod 1개 과제 · "hostname=" removes it)
    notebook_pip=user|task|image  where pip install in a notebook goes
    repository=true|false     task Git repository
    shared_site_packages=<path>   shared pip folder on the data disk, e.g. /opt/conda/dlk/site-packages ("" = off)
    gcs_mount=<path>          task GCS bucket as a folder, e.g. /home/jupyter/gcs ("" = off)
"""
import copy
import json
import re
import sys
import time

RUNTIME_ONLY_IGNORED = ("schema_version", "request_id", "approval", "action", "document_version", "requested_by")


def only_runtime_changes(new: dict, old: dict) -> bool:
    """Same rule as the Provisioner: running flags and schedule need no build."""
    def static_part(document: dict) -> dict:
        document = copy.deepcopy(document)
        for key in RUNTIME_ONLY_IGNORED:
            document.pop(key, None)
        workload = document["workload"]
        workload.pop("running", None)
        workload.pop("schedule", None)
        for pod in workload.get("pods", []):
            pod.pop("running", None)
        return document

    return static_part(new) == static_part(old)


def boolean(value: str) -> bool:
    if value not in ("true", "false"):
        raise ValueError(f"true 또는 false 여야 합니다: {value}")
    return value == "true"


def apply_changes(document: dict, changes: dict[str, str]) -> dict:
    document = copy.deepcopy(document)
    workload = document["workload"]
    single_pod = "containers" in workload and workload.get("compute", "gke") == "gke"
    for key, value in changes.items():
        if key == "running":
            workload["running"] = boolean(value)
        elif key in ("stop", "start", "exempt_until"):
            schedule = workload.setdefault("schedule", {})
            schedule.pop(key, None)
            if value:
                schedule[key] = value
            if not schedule:
                del workload["schedule"]
        elif key == "disk_gb":
            workload["storage"]["size_gb"] = int(value)
        elif key == "gpu":
            if workload.get("compute", "gke") != "gke":
                raise ValueError("gpu 는 GKE Pod 과제에서만 바꿀 수 있습니다 (GPU VM 의 모델은 바꿀 수 없음)")
            workload.pop("gpu", None)
            if value:
                model, _, count = value.partition(":")
                workload["gpu"] = {"type": model, "count": int(count or 1)}
        elif key.startswith(("env.", "host.")) or key in ("hostname", "notebook_pip", "shared_site_packages", "gcs_mount"):
            if workload.get("compute", "gke") != "gke":
                raise ValueError(f"{key} 는 GKE Pod 과제에서만 바꿀 수 있습니다")
            name = key.split(".", 1)[1] if "." in key else ""
            if key.startswith("env."):
                containers = [item for pod in workload.get("pods", []) for item in pod["containers"]]
                for container in containers + workload.get("containers", []):
                    env = container.setdefault("env", {})
                    env.pop(name, None)
                    if value:
                        env[name] = value
                    if not env:
                        del container["env"]
            elif key.startswith("host."):
                aliases = [item for item in workload.get("host_aliases", []) if item["ip"] != name]
                if value:
                    aliases.append({"ip": name, "hostnames": [item.strip() for item in value.split(",") if item.strip()]})
                workload.pop("host_aliases", None)
                if aliases:
                    workload["host_aliases"] = aliases
            elif key == "hostname" and "pods" in workload:
                raise ValueError("Pod 여러 개 과제는 포탈의 JSON 직접 수정에서 pods[].hostname 을 바꾸세요")
            elif key == "gcs_mount":
                workload.pop(key, None)
                if value:
                    workload[key] = {"path": value}
            else:
                workload.pop(key, None)
                if value:
                    workload[key] = value
        elif key == "repository":
            document["repository"] = {**document.get("repository", {}), "create": boolean(value)}
        elif key in ("cpu", "memory_gib", "image", "pip", "upgrade_pip"):
            if not single_pod:
                raise ValueError(f"{key} 는 Pod 1개 과제에서만 이 스크립트로 바꿀 수 있습니다 (그 외는 포탈의 JSON 직접 수정)")
            if key in ("cpu", "memory_gib"):
                workload[key] = int(value)
                for container in workload["containers"]:
                    container.pop(key, None)
            elif key == "image":
                workload["containers"][0]["image"] = value
            else:
                packages = workload.setdefault("packages", {})
                if key == "pip":
                    packages.pop("pip", None)
                    if value:
                        packages["pip"] = [item.strip() for item in value.split(",") if item.strip()]
                elif boolean(value):
                    packages["upgrade_pip"] = True
                else:
                    packages.pop("upgrade_pip", None)
                if not packages:
                    del workload["packages"]
        else:
            raise ValueError(f"알 수 없는 항목: {key}")
    return document


def build_update(current: dict, changes: dict[str, str], latest_source: dict, requested_by: str = "") -> dict:
    document = apply_changes(current, changes)
    stamp = time.strftime("%Y%m%d%H%M%S", time.gmtime())
    request_id = f"REQ-{re.sub(r'[^A-Z0-9]', '', current['task']['name'].upper())}-{stamp}"
    document.update(
        schema_version="2.1", request_id=request_id, action="UPDATE",
        document_version=current.get("document_version", 0) + 1,
        approval={"status": "APPROVED", "approval_id": request_id,
                  "approved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
    )
    if requested_by:
        document["requested_by"] = requested_by
    # Keep the release for a start/stop or schedule change, so it is applied directly.
    document["source"] = current["source"] if only_runtime_changes(document, current) else latest_source
    return document


def main(argv: list[str]) -> int:
    current_path, release_path, out_path, *pairs = argv
    try:
        changes = dict(pair.split("=", 1) for pair in pairs)
    except ValueError:
        print("항목은 key=value 형식이어야 합니다", file=sys.stderr)
        return 1
    current = json.load(open(current_path, encoding="utf-8"))["document"]
    release = json.load(open(release_path, encoding="utf-8"))
    latest = {key: release[key] for key in ("release_id", "archive_uri", "generation", "sha256")}
    try:
        document = build_update(current, changes, latest)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    json.dump(document, open(out_path, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    direct = document["source"] == current["source"] and only_runtime_changes(document, current)
    print(document["request_id"], "direct" if direct else "build")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
