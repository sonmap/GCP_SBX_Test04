#!/usr/bin/env bash
# Builds a new image the way the portal form "새 이미지 만들기" does (action BUILD_IMAGE).
# Each option is one field of that form. The JSON is written to .local/ and
# submitted with submit-request.sh (upload -> Cloud Run /provision).
#
# Usage (infra-son01, repository root):
#   ./03.sandbox_deploy/build-image.sh --name jupyter-ml --tag v2 --pip pandas==2.2.2 --pip tabulate --watch
#   ./03.sandbox_deploy/build-image.sh --name jupyter-java --tag v1 --apt openjdk-17-jre-headless --dry-run
#
# Options (form field):
#   --name NAME            이름. 소문자·숫자·- (저장소에는 sbx-user- 가 앞에 붙음)
#   --tag TAG              태그
#   --base IMAGE           바탕 이미지. 생략 = 시험 Jupyter 이미지(sbxtest01-jupyter-test:v1)
#                          <저장소>/<이름>@sha256:<digest> 또는 <이름>:<태그> (ar-sbxtest01-platform 안)
#   --pip SPEC             pip 패키지 (여러 번 지정 가능, 한 번에 하나)
#   --pip-file FILE        pip 패키지 파일 (한 줄에 하나, # 주석 허용)
#   --apt NAME             OS 패키지 (여러 번 지정 가능)
#   --apt-file FILE        OS 패키지 파일 (한 줄에 하나)
#   --sudoers LINE         sudoers 줄 (여러 번 지정 가능 · 예: 'ALL ALL=(root) NOPASSWD: /opt/conda/lib/R/bin/R')
#   --preset NAME          VM 호환 작업: gcloud-sdk · gcc11 · python-build (여러 번 지정 가능)
#   --index-url URL        패키지 저장소 주소 (생략 = 이미지 기본값)
#   --description TEXT     설명
#   --requested-by EMAIL   요청자 (생략 = user01@sonmap.net)
#   --dry-run              JSON 만 만들어 보여 주고 제출하지 않음
#   --watch                제출 후 완료까지 상태를 따라감
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ADMIN_ACCOUNT="user01@sonmap.net"
TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
AR_REPO="asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-platform"
PLACEHOLDER_BASE="${AR_REPO}/replace-me-jupyter@sha256:$(printf '0%.0s' $(seq 64))"

IMAGE_NAME=""; IMAGE_TAG=""; BASE_IMAGE=""; INDEX_URL=""; DESCRIPTION=""
REQUESTED_BY="${ADMIN_ACCOUNT}"; DRY_RUN="false"; WATCH=""
PIP_PACKAGES=(); APT_PACKAGES=(); SUDOERS_LINES=(); PRESETS=""

read_list_file() {
  [ -f "$1" ] || { echo "파일 없음: $1" >&2; exit 1; }
  sed -e 's/#.*//' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' "$1" | grep -v '^$' || true
}

while [ $# -gt 0 ]; do
  case "$1" in
    --name) IMAGE_NAME="$2"; shift 2 ;;
    --tag) IMAGE_TAG="$2"; shift 2 ;;
    --base) BASE_IMAGE="$2"; shift 2 ;;
    --pip) PIP_PACKAGES+=("$2"); shift 2 ;;
    --pip-file) while IFS= read -r line; do PIP_PACKAGES+=("$line"); done < <(read_list_file "$2"); shift 2 ;;
    --apt) APT_PACKAGES+=("$2"); shift 2 ;;
    --apt-file) while IFS= read -r line; do APT_PACKAGES+=("$line"); done < <(read_list_file "$2"); shift 2 ;;
    --sudoers) SUDOERS_LINES+=("$2"); shift 2 ;;
    --preset) PRESETS="${PRESETS:+${PRESETS},}$2"; shift 2 ;;
    --index-url) INDEX_URL="$2"; shift 2 ;;
    --description) DESCRIPTION="$2"; shift 2 ;;
    --requested-by) REQUESTED_BY="$2"; shift 2 ;;
    --dry-run) DRY_RUN="true"; shift ;;
    --watch) WATCH="--watch"; shift ;;
    -h|--help) sed -n '2,27p' "$0"; exit 0 ;;
    *) echo "알 수 없는 옵션: $1 (--help 참고)" >&2; exit 1 ;;
  esac
done

[ -n "${IMAGE_NAME}" ] || { echo "--name 이 필요합니다" >&2; exit 1; }
[ -n "${IMAGE_TAG}" ] || { echo "--tag 가 필요합니다" >&2; exit 1; }
[ "${#PIP_PACKAGES[@]}" -gt 0 ] || [ "${#APT_PACKAGES[@]}" -gt 0 ] || [ "${#SUDOERS_LINES[@]}" -gt 0 ] || [ -n "${PRESETS}" ] \
  || { echo "--pip · --apt · --sudoers · --preset 중 하나 이상 필요합니다" >&2; exit 1; }

# 바탕 이미지: 생략 -> submit-request.sh 가 시험 Jupyter 이미지 digest 로 채움.
#              <이름>:<태그> -> 저장소에서 digest 를 찾아 고정.
case "${BASE_IMAGE}" in
  "") BASE_IMAGE="${PLACEHOLDER_BASE}" ;;
  *@sha256:*) ;;
  */*) echo "--base 는 digest(@sha256:…) 주소 또는 <이름>:<태그> 입니다" >&2; exit 1 ;;
  *)
    BASE_DIGEST="$(gcloud artifacts docker images describe "${AR_REPO}/${BASE_IMAGE}" \
      --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
      --format='value(image_summary.digest)' 2>/dev/null || true)"
    [ -n "${BASE_DIGEST}" ] || { echo "바탕 이미지를 찾지 못했습니다: ${AR_REPO}/${BASE_IMAGE}" >&2; exit 1; }
    BASE_IMAGE="${AR_REPO}/${BASE_IMAGE%%:*}@${BASE_DIGEST}"
    ;;
esac

mkdir -p "${ROOT}/.local"
OUT="${ROOT}/.local/build-image-request.json"
python3 - "${OUT}" "${IMAGE_NAME}" "${IMAGE_TAG}" "${BASE_IMAGE}" "${INDEX_URL}" "${DESCRIPTION}" "${REQUESTED_BY}" \
  "${ROOT}/03.sandbox_deploy/03.1.request/image-build.schema.json" "${PRESETS}" "${#PIP_PACKAGES[@]}" "${#APT_PACKAGES[@]}" \
  ${PIP_PACKAGES[@]+"${PIP_PACKAGES[@]}"} ${APT_PACKAGES[@]+"${APT_PACKAGES[@]}"} ${SUDOERS_LINES[@]+"${SUDOERS_LINES[@]}"} <<'PY'
import json, re, sys
out, name, tag, base, index_url, description, requested_by, schema, presets, pip_count, apt_count, *packages = sys.argv[1:]
presets = [item for item in presets.split(",") if item]
pip_count, apt_count = int(pip_count), int(apt_count)
pip, apt = packages[:pip_count], packages[pip_count:pip_count + apt_count]
sudoers = packages[pip_count + apt_count:]
sudoers_pattern = json.load(open(schema, encoding="utf-8"))["properties"]["image"]["properties"]["sudoers"]["items"]["pattern"]
# Same rules as image-build.schema.json, checked here so a typo fails before upload.
rules = [
    ("이름", name, r"[a-z]([-a-z0-9]{0,38}[a-z0-9])?"),
    ("태그", tag, r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}"),
    ("바탕 이미지", base, r"[a-z0-9./_:-]+@sha256:[0-9a-f]{64}"),
    ("요청자", requested_by, r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
]
rules += [("pip 패키지", item, r"[A-Za-z0-9][A-Za-z0-9._\[\],<>=!~-]{0,119}") for item in pip]
rules += [("OS 패키지", item, r"[a-z0-9][a-z0-9+.-]{0,79}(=[A-Za-z0-9.:~+-]{1,60})?") for item in apt]
rules += [("sudoers 줄", item, sudoers_pattern.strip("^$")) for item in sudoers]
if index_url:
    rules.append(("패키지 저장소 주소", index_url, r"https?://[A-Za-z0-9._~:/?#@!$&'()*+,;=%-]{1,300}"))
errors = [f"{label} 형식 오류: {value!r}" for label, value, pattern in rules if not re.fullmatch(pattern, value)]
for label, items, limit in (("pip 패키지", pip, 100), ("OS 패키지", apt, 50)):
    if len(items) != len(set(items)):
        errors.append(f"{label} 중복")
    if len(items) > limit:
        errors.append(f"{label} 최대 {limit}개")
if len(description) > 200:
    errors.append("설명은 200자 이하")
if errors:
    sys.exit("\n".join(errors))
image = {"name": name, "tag": tag, "base": base}
if pip:
    image["pip"] = pip
if apt:
    image["apt"] = apt
if sudoers:
    image["sudoers"] = sudoers
if presets:
    allowed = json.load(open(schema, encoding="utf-8"))["properties"]["image"]["properties"]["presets"]["items"]["enum"]
    wrong = [item for item in presets if item not in allowed]
    if wrong:
        sys.exit(f"알 수 없는 --preset {wrong} (가능: {allowed})")
    image["presets"] = list(dict.fromkeys(presets))
if index_url:
    image["index_url"] = index_url
if description:
    image["description"] = description
request = {
    "schema_version": "2.1",
    "request_id": "REQ-IMG-DRAFT",  # submit-request.sh gives a new one
    "requested_by": requested_by,
    "approval": {"status": "APPROVED", "approval_id": "cli-build-image", "approved_at": "2026-01-01T00:00:00Z"},
    "action": "BUILD_IMAGE",
    "image": image,
}
json.dump(request, open(out, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
PY

echo "== 요청 내용 (${OUT})"
cat "${OUT}"
echo
echo "새 이미지: ${AR_REPO}/sbx-user-${IMAGE_NAME}:${IMAGE_TAG}"
[ "${BASE_IMAGE}" = "${PLACEHOLDER_BASE}" ] && echo "바탕 이미지: replace-me-jupyter@sha256:000… → 제출할 때 시험 Jupyter 이미지(sbxtest01-jupyter-test:v1) digest 로 바뀜"
if [ "${DRY_RUN}" = "true" ]; then
  echo "--dry-run: 제출하지 않았습니다."
  exit 0
fi
exec "${ROOT}/03.sandbox_deploy/submit-request.sh" "${OUT}" ${WATCH}
