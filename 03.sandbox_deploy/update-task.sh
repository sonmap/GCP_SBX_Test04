#!/usr/bin/env bash
# Changes one existing task from the command line, the way the portal does:
#   read the current task document -> change the given values -> upload the whole
#   document as UPDATE -> call Cloud Run /provision.
#
# Usage (infra-son01, repository root):
#   ./03.sandbox_deploy/update-task.sh task01 running=false          # 중지 (바로 적용)
#   ./03.sandbox_deploy/update-task.sh task01 running=true           # 기동 (바로 적용)
#   ./03.sandbox_deploy/update-task.sh task01 stop=22:00             # 종료 시각 (바로 적용)
#   ./03.sandbox_deploy/update-task.sh task01 cpu=4 memory_gib=16 --watch   # 자원 변경 (Cloud Build)
#   ./03.sandbox_deploy/update-task.sh task01 pip=pandas==2.2.2,scikit-learn --watch
#   ./03.sandbox_deploy/update-task.sh task01 disk_gb=200 --watch
#
#   ./03.sandbox_deploy/update-task.sh task01 env.DLK_SBX_PORT=8081 host.172.31.94.24=ldap.example.com hostname=sbx-task01 --watch
#   ./03.sandbox_deploy/update-task.sh task01 notebook_pip=user repository=true --watch
#
# Keys: running cpu memory_gib disk_gb image pip upgrade_pip stop start exempt_until gpu
#       env.<NAME> host.<IP> hostname notebook_pip repository shared_site_packages gcs_mount
# (see task_update.py). Add --dry-run to only write the request file.
set -euo pipefail

TASK="${1:?usage: $0 <task> key=value [key=value ...] [--watch] [--dry-run]}"
shift
PAIRS=(); WATCH=""; DRY=""
for arg in "$@"; do
  case "${arg}" in
    --watch) WATCH="1" ;;
    --dry-run) DRY="1" ;;
    *=*) PAIRS+=("${arg}") ;;
    *) echo "알 수 없는 인자: ${arg}"; exit 1 ;;
  esac
done
[ "${#PAIRS[@]}" -gt 0 ] || { echo "바꿀 항목이 없습니다 (예: running=false)"; exit 1; }

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "${HERE}/.." && pwd)"
cd "${ROOT}"
mkdir -p .local
. "${HERE}/platform-env.sh"

echo "== 1/4 현재 과제 문서 (GET /tasks/${TASK})"
CODE="$(curl -sS -o .local/current-task.json -w '%{http_code}' "${PROVISIONER_URL}/tasks/${TASK}" \
  -H "Authorization: Bearer ${ID_TOKEN}")"
[ "${CODE}" = "200" ] || { echo "HTTP ${CODE}"; cat .local/current-task.json; echo; exit 1; }
python3 -c 'import json,sys; d=json.load(open(sys.argv[1]))["document"]; w=d["workload"]; print("document_version:", d.get("document_version", "-"), "| running:", w["running"], "| cpu:", w.get("cpu", "-"), "| memory_gib:", w.get("memory_gib", "-"))' .local/current-task.json

echo "== 2/4 요청 파일 (UPDATE)"
RELEASE_ID="$(gcloud storage ls -l "gs://${BUNDLE_BUCKET}/platform-releases/*/release.json" --account="${ADMIN_ACCOUNT}" \
  | grep release.json | sort -k2 | tail -n1 | sed -E 's#.*/platform-releases/([^/]+)/release.json#\1#')"
gcloud storage cat "gs://${BUNDLE_BUCKET}/platform-releases/${RELEASE_ID}/release.json" \
  --account="${ADMIN_ACCOUNT}" > .local/release.json
OUT=".local/update-request.json"
RESULT="$(python3 "${HERE}/task_update.py" .local/current-task.json .local/release.json "${OUT}" "${PAIRS[@]}")"
REQUEST_ID="${RESULT%% *}"
MODE="${RESULT##* }"
echo "REQUEST_ID=${REQUEST_ID}"
echo "처리 방식 예상: $([ "${MODE}" = "direct" ] && echo '바로 적용 (Cloud Build 없음)' || echo "Cloud Build (릴리스 ${RELEASE_ID})")"
echo "요청 파일: ${ROOT}/${OUT}"
[ -z "${DRY}" ] || { echo "--dry-run: 여기서 멈춥니다."; exit 0; }

echo "== 3/4 업로드"
gcloud storage cp --if-generation-match=0 "${OUT}" "gs://${REQUEST_BUCKET}/approved/${REQUEST_ID}/request.json" \
  --account="${ADMIN_ACCOUNT}"

echo "== 4/4 Cloud Run 호출"
RESPONSE="$(curl -sS -X POST "${PROVISIONER_URL}/provision" \
  -H "Authorization: Bearer ${ID_TOKEN}" -H "Content-Type: application/json" \
  -d "{\"request_id\":\"${REQUEST_ID}\"}" -w '\n%{http_code}')"
HTTP_CODE="$(echo "${RESPONSE}" | tail -n1)"
echo "${RESPONSE}" | sed '$d' | python3 -m json.tool --no-ensure-ascii 2>/dev/null || echo "${RESPONSE}" | sed '$d'
echo "HTTP ${HTTP_CODE}"
case "${HTTP_CODE}" in
  200) echo "→ 바로 적용됨." ;;
  202) echo "→ 접수 완료. 상태 조회: ./03.sandbox_deploy/request-status.sh ${REQUEST_ID} --watch" ;;
  400) echo "→ 요청 거절. 위 error 를 확인하세요."; exit 1 ;;
  *) echo "→ 호출 실패"; exit 1 ;;
esac
if [ -n "${WATCH}" ] && [ "${HTTP_CODE}" = "202" ]; then
  exec "${HERE}/request-status.sh" "${REQUEST_ID}" --watch
fi
