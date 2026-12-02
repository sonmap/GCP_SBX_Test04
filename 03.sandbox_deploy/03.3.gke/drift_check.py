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


SECRET_WORDS = ("secret", "token", "password", "private_key", "client_id")
MAX_DIFFS = 12


def _short(value):
    text = json.dumps(value, ensure_ascii=False, sort_keys=True) if not isinstance(value, str) else value
    return text if len(text) <= 160 else text[:157] + "..."


def attribute_diffs(before, after, unknown=None, sensitive=None, path=""):
    """[{path, before, after}] where a value changes. Values known only after
    apply are "(known after apply)"; sensitive or secret-like values are hidden."""
    if isinstance(unknown, bool) and unknown:
        return [{"path": path or "(all)", "before": _short(before), "after": "(known after apply)"}]
    if isinstance(sensitive, bool) and sensitive or any(word in path.lower() for word in SECRET_WORDS):
        return [] if before == after else [{"path": path, "before": "(hidden)", "after": "(hidden)"}]
    if isinstance(before, dict) and isinstance(after, dict):
        diffs = []
        for key in sorted(set(before) | set(after)):
            diffs += attribute_diffs(before.get(key), after.get(key),
                                     unknown.get(key) if isinstance(unknown, dict) else None,
                                     sensitive.get(key) if isinstance(sensitive, dict) else None,
                                     f"{path}.{key}" if path else key)
        return diffs
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        diffs = []
        for index, (old, new) in enumerate(zip(before, after)):
            diffs += attribute_diffs(old, new,
                                     unknown[index] if isinstance(unknown, list) and index < len(unknown) else None,
                                     sensitive[index] if isinstance(sensitive, list) and index < len(sensitive) else None,
                                     f"{path}[{index}]")
        return diffs
    if before == after or (before in (None, "", [], {}) and after in (None, "", [], {})):
        return []
    return [{"path": path, "before": _short(before), "after": _short(after)}]


def plan_changes(plan):
    """[{address, actions, diffs}] of a Terraform JSON plan, without no-op / read.
    diffs = the attributes that change (first MAX_DIFFS), to see why."""
    changes = []
    for item in plan.get("resource_changes", []):
        change = item.get("change", {})
        actions = [action for action in change.get("actions", []) if action not in IGNORED_ACTIONS]
        if actions:
            entry = {"address": item.get("address", ""), "actions": actions}
            if actions == ["update"]:
                diffs = attribute_diffs(change.get("before"), change.get("after"), change.get("after_unknown"),
                                        change.get("after_sensitive"))
                entry["diffs"] = diffs[:MAX_DIFFS]
                if len(diffs) > MAX_DIFFS:
                    entry["diffs_more"] = len(diffs) - MAX_DIFFS
            changes.append(entry)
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
        for change in checked["changes"]:
            for diff in change.get("diffs", []):
                print(f"    {diff['path']}: {diff['before']} -> {diff['after']}", flush=True)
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
