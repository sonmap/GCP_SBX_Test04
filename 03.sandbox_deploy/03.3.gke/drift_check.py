#!/usr/bin/env python3
"""Drift check (Cloud Build step, runs as tf-manager).

For every item of the manifest the Provisioner wrote (task, stage, deployment,
bundle of the task's applied document), an Infrastructure Manager preview is
made against the deployment's state. A plan without changes = IN_SYNC; any
create / update / delete = DRIFT (someone changed the resource by hand, or the
document and the resource no longer agree). Moves (moved blocks) are not drift.

Report: gs://<bundles>/drift/<id>/report.json and gs://<bundles>/drift/latest.json

Usage: drift_check.py gs://<bundles>/drift/<id>/manifest.json
"""
import glob
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reconcile_postdeploy as base  # noqa: E402

IGNORED_ACTIONS = {"no-op", "read"}


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def plan_changes(plan):
    """[{address, actions}] of a Terraform JSON plan, without no-op / read."""
    changes = []
    for item in plan.get("resource_changes", []):
        actions = [action for action in item.get("change", {}).get("actions", []) if action not in IGNORED_ACTIONS]
        if actions:
            changes.append({"address": item.get("address", ""), "actions": actions})
    return changes


def preview_item(item, drift_id, env):
    project, region = env["SBX_GKE_PROJECT"], env["GCP_REGION"]
    preview_id = re.sub(r"[^a-z0-9-]+", "-", f"{drift_id}-{item['task']}-{item['stage']}".lower())[:63].rstrip("-")
    name = f"projects/{project}/locations/{region}/previews/{preview_id}"
    result = {key: item[key] for key in ("task", "stage", "deployment")}
    try:
        if base.gcloud_describe_or_none(["infra-manager", "deployments", "describe", item["deployment"]], env=env) is None:
            return {**result, "status": "NOT_DEPLOYED", "changes": []}
        args = ["infra-manager", "previews", "create", name, f"--deployment={item['deployment']}",
                f"--gcs-source={item['bundle']}", f"--service-account=projects/{project}/serviceAccounts/{env['TF_MANAGER']}",
                f"--worker-pool={env['WORKER_POOL']}", f"--tf-version-constraint={env.get('TF_VERSION_CONSTRAINT', '1.5.7')}",
                "--quiet"]
        if item.get("provider_source"):
            args.append(item["provider_source"])
        base.gcloud(*args, env=env)
        preview = json.loads(base.gcloud("infra-manager", "previews", "describe", name, "--format=json",
                                         env=env, quiet=True))
        if preview.get("state") != "SUCCEEDED":
            message = (preview.get("errorStatus") or {}).get("message") or preview.get("errorCode") or preview.get("state")
            return {**result, "status": "ERROR", "error": str(message)[:500], "changes": []}
        with tempfile.TemporaryDirectory() as work:
            base.gcloud("infra-manager", "previews", "export", name, f"--file={work}/plan", env=env, quiet=True)
            plans = [path for path in glob.glob(f"{work}/*.json")]
            if not plans:
                return {**result, "status": "ERROR", "error": "preview export has no JSON plan", "changes": []}
            changes = plan_changes(json.loads(Path(plans[0]).read_text(encoding="utf-8")))
        return {**result, "status": "DRIFT" if changes else "IN_SYNC", "changes": changes}
    except RuntimeError as error:
        return {**result, "status": "ERROR", "error": str(error)[-500:], "changes": []}
    finally:
        try:
            base.gcloud("infra-manager", "previews", "delete", name, "--quiet", env=env, quiet=True)
        except RuntimeError:
            pass


def main():
    if len(sys.argv) != 2:
        raise SystemExit("usage: drift_check.py gs://.../drift/<id>/manifest.json")
    env = dict(os.environ)
    env.pop("CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT", None)
    manifest = json.loads(base.gcloud("storage", "cat", sys.argv[1], env=env, quiet=True))
    started = now()
    items = []
    for item in manifest["items"]:
        checked = preview_item(item, manifest["drift_id"], env)
        print(f"[{checked['status']}] {item['task']} {item['stage']} "
              + ", ".join(f"{change['address']} {'/'.join(change['actions'])}" for change in checked["changes"]),
              flush=True)
        items.append(checked)
    counts = {}
    for item in items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    report = {"drift_id": manifest["drift_id"], "started_at": started, "finished_at": now(), "counts": counts,
              "status": "IN_SYNC" if set(counts) <= {"IN_SYNC", "NOT_DEPLOYED"} else "ATTENTION", "items": items}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False)
    bucket = env["BUNDLE_BUCKET"]
    base.gcloud("storage", "cp", stream.name, f"gs://{bucket}/drift/{manifest['drift_id']}/report.json", env=env)
    base.gcloud("storage", "cp", stream.name, f"gs://{bucket}/drift/latest.json", env=env)
    print(f"[OK] drift check {manifest['drift_id']}: {counts}", flush=True)


if __name__ == "__main__":
    main()
