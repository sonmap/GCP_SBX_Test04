#!/usr/bin/env bash
# Asks Cloud Run for the result of one request, the way the portal does:
#   GET /requests/<request_id>  ->  status, stages, URLs, failure
#
# Usage (infra-son01):
#   ./03.sandbox_deploy/request-status.sh REQ-TEST-TASK01-012
#   ./03.sandbox_deploy/request-status.sh REQ-TEST-TASK11-001 --watch    # every 60s until done
#
# Optional environment override: CALLER_SA (the portal's identity), INTERVAL (seconds).
set -euo pipefail

REQUEST_ID="${1:?usage: $0 <REQUEST_ID> [--watch]}"
WATCH="${2:-}"
SBX_GKE_PROJECT="gcp-sbx-gke01"
REGION="asia-northeast3"
ADMIN_ACCOUNT="user01@sonmap.net"
TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
CALLER_SA="${CALLER_SA:-sbx-manager@gcp-sbx-gke01.iam.gserviceaccount.com}"
INTERVAL="${INTERVAL:-60}"

PROVISIONER_URL="$(gcloud run services describe run-sbxtest01-provisioner --project="${SBX_GKE_PROJECT}" \
  --region="${REGION}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --format='value(status.url)' 2>/dev/null)"

SHOW_PY="$(cat <<'PY'
import json, sys
code, raw = sys.argv[1], sys.stdin.read()
try:
    r = json.loads(raw)
except ValueError:
    print("HTTP", code, raw[:300])
    sys.exit(0)
print("[{}] {}  task={}  project={}".format(
    r.get("status", "?"), r.get("request_id", ""), r.get("task", "-"), r.get("project_id", "-")))
build = r.get("build") or {}
if build:
    steps = "  ".join("{}={}".format(s["id"], s["status"]) for s in build.get("steps", []))
    print("  build  : {} {}   {}".format(build.get("id"), build.get("status"), steps))
for item in r.get("stages", []):
    print("  stage  : {:12} {} {}".format(item["stage"], item["state"], item.get("error", "")[:160]))
for url in r.get("urls", []):
    print("  url    : " + url)
for item in r.get("packages", []):
    print("  pip    : {} {}".format(item.get("pod") or "jupyter", "OK" if item.get("ok") else "FAILED"))
for warning in r.get("warnings", []):
    print("  warning: " + warning.replace("\n", " / "))
image = r.get("image")
if isinstance(image, dict):
    print("  image  : {}".format(image.get("uri") or image.get("name")))
if isinstance(r.get("vm"), dict):
    print("  vm     : {} ({})".format(r["vm"]["name"], r["vm"]["zone"]))
for item in r.get("tasks", []) if r.get("action") in ("SCALE", "UPGRADE") else []:
    print("  task   : {:20} {} {} {}".format(item["task"], item["result"], item.get("request_id", ""), item.get("error", "")))
if r.get("status") == "WAITING":
    print("  queue  : {}번째 · {}".format(r.get("queue_position", "?"), r.get("reason", "")))
if isinstance(r.get("result"), dict) and "snapshots" in r["result"]:
    print("  result : {} · 스냅샷 {}".format(r["result"].get("lifecycle"), ", ".join(r["result"]["snapshots"]) or "없음"))
if r.get("error"):
    print("  error  : {}".format(r["error"]))
    print("  log    : {}".format(build.get("log_url", "")))
if code != "200":
    print("  http   : " + code)
PY
)"
show() { python3 -c "${SHOW_PY}" "$1"; }

while true; do
  ID_TOKEN="$(gcloud auth print-identity-token --account="${ADMIN_ACCOUNT}" \
    --impersonate-service-account="${CALLER_SA}" --audiences="${PROVISIONER_URL}" 2>/dev/null)"
  RESPONSE="$(curl -sS "${PROVISIONER_URL}/requests/${REQUEST_ID}" -H "Authorization: Bearer ${ID_TOKEN}" -w '\n%{http_code}')"
  HTTP_CODE="$(echo "${RESPONSE}" | tail -n1)"
  BODY="$(echo "${RESPONSE}" | sed '$d')"
  echo "--- $(date '+%H:%M:%S')"
  echo "${BODY}" | show "${HTTP_CODE}"
  STATUS="$(echo "${BODY}" | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("status",""))
except ValueError: print("")')"
  if [ "${WATCH}" != "--watch" ]; then break; fi
  case "${STATUS}" in
    SUCCEEDED) echo "완료: 위 url 로 접속합니다."; break ;;
    DISPATCHED) echo "접수 완료: 과제별 요청(task 줄의 REQ-…-U001)을 각각 조회합니다."; break ;;
    FAILED|PARTIAL|NOT_FOUND) echo "중단: 위 error · log 를 확인합니다."; exit 1 ;;
  esac
  if [ "${HTTP_CODE}" = "404" ] && [ -z "${STATUS}" ]; then
    echo "Cloud Run 에 /requests 가 없습니다 (예전 버전) → README 1번(릴리스 게시) 후 다시."; exit 1
  fi
  sleep "${INTERVAL}"
done
