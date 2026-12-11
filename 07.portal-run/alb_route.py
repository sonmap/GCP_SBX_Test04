"""Add (or remove) the portal path on the shared internal ALB's URL map.

    python3 07.portal-run/alb_route.py --project P --region R --url-map M \
        --host sbx.sonmap.net --path /portal/ --backend bes-alb-sbxtest01-portal [--dry-run | --remove]

Same read · merge · write as the task routes (03.3.gke/reconcile_postdeploy.merge_route):
the map is exported with its fingerprint, the one path rule is added beside the
task rules (nothing else is touched), and the import fails if someone changed
the map in between, in which case it reads again. gcloud runs with the account
and impersonation in CLOUDSDK_CORE_ACCOUNT / CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT.
"""
import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "03.sandbox_deploy" / "03.3.gke"))
from reconcile_postdeploy import _same_service, merge_route  # noqa: E402

try:
    import yaml
except ImportError:  # python3-yaml on Ubuntu / pip install PyYAML
    sys.exit("PyYAML is needed: sudo apt-get install -y python3-yaml")


def gcloud(*args: str) -> str:
    result = subprocess.run(["gcloud", *args], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[-600:])
    return result.stdout


def remove_path(config: dict, host: str, base_path: str, backend_uri: str) -> bool:
    paths = {base_path.rstrip("/"), base_path + "*"}
    rule = next((item for item in config.get("hostRules", []) if host in item.get("hosts", [])), None)
    if rule is None:
        return False
    matcher = next(item for item in config["pathMatchers"] if item["name"] == rule["pathMatcher"])
    kept = [item for item in matcher.get("pathRules", [])
            if not (set(item.get("paths", [])) & paths and _same_service(item.get("service"), backend_uri))]
    changed = len(kept) != len(matcher.get("pathRules", []))
    matcher["pathRules"] = kept
    if not kept:
        matcher.pop("pathRules")
    return changed


def main() -> int:
    parser = argparse.ArgumentParser()
    for name in ("project", "region", "url-map", "host", "path", "backend"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args()
    if not (args.path.startswith("/") and args.path.endswith("/") and len(args.path) > 2):
        parser.error("--path looks like /portal/")
    location = [f"--project={args.project}", f"--region={args.region}"]
    backend_uri = f"projects/{args.project}/regions/{args.region}/backendServices/{args.backend}"
    for attempt in range(5):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "url-map.yaml"
            gcloud("compute", "url-maps", "export", args.url_map, *location, f"--destination={source}", "--quiet")
            config = yaml.safe_load(source.read_text())
            if args.remove:
                changed = remove_path(config, args.host, args.path, backend_uri)
            else:
                changed = merge_route(config, args.host, args.path, backend_uri)
            if not changed:
                print(f"[OK] nothing to change: https://{args.host}{args.path} -> {args.backend}")
                return 0
            source.write_text(yaml.safe_dump(config))
            if args.dry_run:
                print(source.read_text())
                print("[DRY-RUN] the URL map above would be imported")
                return 0
            try:
                gcloud("compute", "url-maps", "import", args.url_map, *location, f"--source={source}", "--quiet")
            except RuntimeError as error:
                if "fingerprint" not in str(error).lower() and "412" not in str(error):
                    raise
                print(f"[RETRY] URL map changed meanwhile (attempt {attempt + 1})")
                time.sleep(5)
                continue
        print(f"[OK] {'removed' if args.remove else 'added'}: https://{args.host}{args.path} -> {args.backend}")
        return 0
    print("[FAIL] URL map kept changing; run again")
    return 1


if __name__ == "__main__":
    sys.exit(main())
