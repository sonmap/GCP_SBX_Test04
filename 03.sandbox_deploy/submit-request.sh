#!/usr/bin/env bash
# Submits any request JSON (schema 2.1) the way the portal does, from infra-son01:
#   give it a new request_id -> fill the release and image placeholders -> upload
#   -> call Cloud Run /provision -> show the answer.
# Works for every action: CREATE / UPDATE (task document), SCALE, BUILD_IMAGE,
# ARCHIVE / DELETE / RETRY / UPGRADE (task operation).
#
# Usage (infra-son01, repository root):
#   ./03.sandbox_deploy/submit-request.sh v21-scale-tasks.json
#   ./03.sandbox_deploy/submit-request.sh v21-image-build.json --watch
#   ./03.sandbox_deploy/submit-request.sh /path/to/my-request.json
#
# A file name without a directory is looked up in 03.1.request/examples/.
#   TASK=task02 ./03.sandbox_deploy/submit-request.sh v21-archive-task01.json   # ARCHIVE / DELETE 대상
#   RETRY_OF=REQ-... ./03.sandbox_deploy/submit-request.sh v21-retry.json       # RETRY 대상
# Optional environment overrides: JUPYTER_IMAGE_NAME, JUPYTER_IMAGE_TAG, BILLING_ACCOUNT, CALLER_SA, TASK, RETRY_OF.
set -euo pipefail

FILE="${1:?usage: $0 <request json> [--watch]}"
WATCH="${2:-}"
SBX_GKE_PROJECT="gcp-sbx-gke01"
REGION="asia-northeast3"
ADMIN_ACCOUNT="user01@sonmap.net"
TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
CALLER_SA="${CALLER_SA:-sbx-manager@gcp-sbx-gke01.iam.gserviceaccount.com}"
BUNDLE_BUCKET="gcp-sbx-gke01-sbxtest01-bundles"
REQUEST_BUCKET="gcp-sbx-gke01-sbxtest01-requests"
AR_REPO="asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-platform"
JUPYTER_IMAGE_NAME="${JUPYTER_IMAGE_NAME:-sbxtest01-jupyter-test}"
JUPYTER_IMAGE_TAG="${JUPYTER_IMAGE_TAG:-v1}"
BILLING_ACCOUNT="${BILLING_ACCOUNT:-019BE7-53DD39-AF5098}"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
case "${FILE}" in
  */*) SRC="${FILE}" ;;
  *)   SRC="${ROOT}/03.sandbox_deploy/03.1.request/examples/${FILE}" ;;
esac
[ -f "${SRC}" ] || { echo "파일 없음: ${SRC}"; exit 1; }
cd "${ROOT}"
mkdir -p .local

echo "== 1/4 최신 릴리스 · 이미지 digest"
RELEASE_ID="$(gcloud storage ls -l "gs://${BUNDLE_BUCKET}/platform-releases/*/release.json" --account="${ADMIN_ACCOUNT}" \
  | grep release.json | sort -k2 | tail -n1 | sed -E 's#.*/platform-releases/([^/]+)/release.json#\1#')"
[ -n "${RELEASE_ID}" ] || { echo "게시된 릴리스가 없습니다 → README 1번"; exit 1; }
gcloud storage cat "gs://${BUNDLE_BUCKET}/platform-releases/${RELEASE_ID}/release.json" \
  --account="${ADMIN_ACCOUNT}" > .local/release.json
JUPYTER_DIGEST="$(gcloud artifacts docker images describe "${AR_REPO}/${JUPYTER_IMAGE_NAME}:${JUPYTER_IMAGE_TAG}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --format='value(image_summary.digest)' 2>/dev/null || true)"
echo "RELEASE_ID=${RELEASE_ID}"
echo "JUPYTER_DIGEST=${JUPYTER_DIGEST:-(없음)}"

echo "== 2/4 요청 파일"
OUT=".local/submit-request.json"
REQUEST_ID="$(python3 - "${SRC}" .local/release.json "${AR_REPO}/${JUPYTER_IMAGE_NAME}@${JUPYTER_DIGEST}" "${OUT}" "${BILLING_ACCOUNT}" <<'PY'
import json, os, re, sys, time
src, rel, image, out, billing = sys.argv[1:]
request = json.load(open(src, encoding="utf-8"))
release = json.load(open(rel, encoding="utf-8"))
action = request["action"]
if action in ("ARCHIVE", "DELETE") and os.environ.get("TASK"):
    request["task"] = os.environ["TASK"]
if action == "RETRY" and os.environ.get("RETRY_OF"):
    request["retry_of"] = os.environ["RETRY_OF"]
task = request.get("task")
name = task["name"] if isinstance(task, dict) else (task or "")
label = {"SCALE": "SCALE", "BUILD_IMAGE": "IMG", "RETRY": "RETRY", "UPGRADE": "UPGRADE"}.get(action) \
    or ({"ARCHIVE": "ARC", "DELETE": "DEL"}.get(action, "") + name).upper()
request["request_id"] = f"REQ-{re.sub(r'[^A-Z0-9]', '', label)}-{time.strftime('%Y%m%d%H%M%S', time.gmtime())}"
placeholder = "0" * 64


def fill(value):
    """Example files carry an all-zero digest where a real image belongs."""
    if isinstance(value, dict):
        return {key: fill(item) for key, item in value.items()}
    if isinstance(value, list):
        return [fill(item) for item in value]
    if isinstance(value, str) and value.endswith("@sha256:" + placeholder):
        if not re.fullmatch(r"[a-z0-9./_:-]+@sha256:[0-9a-f]{64}", image):
            sys.exit("이미지 digest 를 찾지 못했습니다 → README 2-0")
        return image
    return value


if action in ("CREATE", "UPDATE"):
    request["source"] = {key: release[key] for key in ("release_id", "archive_uri", "generation", "sha256")}
    if request["project"].get("billing_account", "").startswith("000000"):
        request["project"]["billing_account"] = billing
request = fill(request)
json.dump(request, open(out, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
print(request["request_id"])
PY
)"
echo "REQUEST_ID=${REQUEST_ID}"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); t=d.get("task"); print("action          :", d["action"], (t["name"] if isinstance(t, dict) else t or d.get("retry_of", "")))' "${OUT}"

echo "== 3/4 업로드"
gcloud storage cp --if-generation-match=0 "${OUT}" "gs://${REQUEST_BUCKET}/approved/${REQUEST_ID}/request.json" \
  --account="${ADMIN_ACCOUNT}"

echo "== 4/4 Cloud Run 호출"
PROVISIONER_URL="$(gcloud run services describe run-sbxtest01-provisioner --project="${SBX_GKE_PROJECT}" \
  --region="${REGION}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --format='value(status.url)' 2>/dev/null)"
ID_TOKEN="$(gcloud auth print-identity-token --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${CALLER_SA}" --audiences="${PROVISIONER_URL}" 2>/dev/null)"
RESPONSE="$(curl -sS -X POST "${PROVISIONER_URL}/provision" \
  -H "Authorization: Bearer ${ID_TOKEN}" -H "Content-Type: application/json" \
  -d "{\"request_id\":\"${REQUEST_ID}\"}" -w '\n%{http_code}')"
HTTP_CODE="$(echo "${RESPONSE}" | tail -n1)"
echo "${RESPONSE}" | sed '$d' | python3 -m json.tool 2>/dev/null || echo "${RESPONSE}" | sed '$d'
echo "HTTP ${HTTP_CODE}"
case "${HTTP_CODE}" in
  200) echo "→ 바로 적용됨 (Cloud Build 없음)." ;;
  202) echo "→ 접수 완료 (status 가 WAITING 이면 대기열 순서대로 자동 시작). 상태 조회: ./03.sandbox_deploy/request-status.sh ${REQUEST_ID} --watch" ;;
  400) echo "→ 요청 거절. 위 error 를 확인하세요."; exit 1 ;;
  401|403) echo "→ 호출 권한 없음. ${CALLER_SA} 의 roles/run.invoker (1차 3-21) 를 확인하세요."; exit 1 ;;
  *) echo "→ 호출 실패"; exit 1 ;;
esac
if [ "${WATCH}" = "--watch" ] && [ "${HTTP_CODE}" = "202" ]; then
  exec "${ROOT}/03.sandbox_deploy/request-status.sh" "${REQUEST_ID}" --watch
fi
