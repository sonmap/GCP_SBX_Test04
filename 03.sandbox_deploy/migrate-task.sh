#!/usr/bin/env bash
# 기존 VM 과제를 GKE 로 이전 (task.origin = MIGRATED).
#   스냅샷에서 복원한 데이터 디스크(PD)를 정적 PV · PVC 로 붙이고, 기존 이미지로 Pod 를 띄움.
#   그룹 · 프로젝트 · 데이터 단계는 건너뜀 (기존 프로젝트 · 서비스 계정 재사용). 50-workload 만 실행.
#
# 사용 (infra-son01, 저장소 최상위):
#   ./03.sandbox_deploy/migrate-task.sh --task mig01 --disk disk-20261201-123837 \
#     --image asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/cloud-run-source-deploy/base-notebook:latest \
#     --project gcp-sbx-edp-task01 --gsa sa-sbx-task01-notebook-1-user@gcp-sbx-edp-task01.iam.gserviceaccount.com \
#     --check-only            # 1) 점검만 (디스크 · 이미지 · 요청 JSON)
#   … 같은 인자 + --watch     # 2) 제출하고 완료까지 따라감
#
# 옵션:
#   --task NAME        새 과제 이름 (소문자 시작 3~20자). 기존 과제와 겹치면 안 됨
#   --disk NAME        gcp-sbx-gke01 에 만들어 둔 데이터 디스크 (VM 에 붙어 있으면 안 됨)
#   --image IMAGE      이전 대상 이미지. 태그 주소면 digest 로 고정
#   --task-code CODE   --image 대신: 과제 이미지 2.3-<CODE> 를 찾아 digest 로 고정 (개선 8)
#                      -merged 가 있으면 그것, -needs-merge 만 있으면 중단 (05.migration/00_precheck.py image)
#   --image-repo PATH  --task-code 로 찾을 이미지 경로 (기본 00_precheck.py 의 DEFAULT_IMAGE)
#   --project ID       기존 과제 프로젝트 (새로 만들지 않음)
#   --gsa EMAIL        기존 노트북 서비스 계정 (그 프로젝트 소속)
#   --members LIST     과제원 이메일 (쉼표 구분, 포탈 표시용 · 선택)
#   --area AREA        general (기본) · sa · com
#   --cpu N --memory N CPU · 메모리 GiB (기본 4 · 16)
#   --mode MODE        auto (기본) · MANAGED · IMAGE
#                      auto: 이미지에 jupyterhub 가 있으면 MANAGED (플랫폼 Hub 설정),
#                            없으면 IMAGE (이미지의 jupyter lab 을 base_url · 포트를 맞춰 실행)
#   --expires DATE     만료일 (기본 1년 뒤)
#   --env NAME=VALUE   컨테이너 환경 변수 (VM 의 docker run -e · 여러 번)
#   --host IP=NAME[,NAME]  /etc/hosts 항목 (VM 의 --add-host · 여러 번)
#   --hostname NAME    Pod hostname (이미지 안 스크립트가 호스트 이름으로 과제코드를 구할 때)
#   --notebook-pip M   노트북 pip install 위치 user (기본) · task · image
#   --repository       과제 Git 저장소 만들기 (플랫폼에 GIT_PROVIDER 설정 시)
#   --shared-site-packages PATH  VM 의 공용 pip 폴더를 데이터 디스크로 (기본 /opt/conda/dlk/site-packages · "" = 끔)
#   --gcs-mount PATH   과제 GCS 버킷을 폴더로 연결 (예: /home/jupyter/gcs · VM 의 gcsfuse 대신)
#   --check-only       점검과 JSON 만, 제출 안 함
#   --watch            제출 후 완료까지 상태 표시
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SBX_GKE_PROJECT="gcp-sbx-gke01"
REGION="asia-northeast3"
ADMIN_ACCOUNT="${ADMIN_ACCOUNT:-user01@sonmap.net}"
TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
JUPYTER_HOST="sbx.sonmap.net"
HUB_PORT=8081
DATA_MOUNT_PATH="/home/jupyter"
CHECK_NAMESPACE="default"

TASK=""; DISK=""; IMAGE=""; PROJECT=""; GSA=""; MEMBERS=""; AREA="general"; CPU=4; MEMORY=16
MODE="auto"; EXPIRES="$(date -d '+1 year' +%Y-%m-%d)"; CHECK_ONLY="false"; WATCH=""
TASK_CODE=""; IMAGE_REPO=""; HOSTNAME_VALUE=""; NOTEBOOK_PIP="user"; REPOSITORY="false"; ENV_PAIRS=(); HOST_PAIRS=()
SHARED_SITE_PACKAGES="/opt/conda/dlk/site-packages"; GCS_MOUNT=""

while [ $# -gt 0 ]; do
  case "$1" in
    --task) TASK="$2"; shift 2 ;;
    --disk) DISK="$2"; shift 2 ;;
    --image) IMAGE="$2"; shift 2 ;;
    --project) PROJECT="$2"; shift 2 ;;
    --gsa) GSA="$2"; shift 2 ;;
    --members) MEMBERS="$2"; shift 2 ;;
    --area) AREA="$2"; shift 2 ;;
    --cpu) CPU="$2"; shift 2 ;;
    --memory) MEMORY="$2"; shift 2 ;;
    --mode) MODE="$2"; shift 2 ;;
    --expires) EXPIRES="$2"; shift 2 ;;
    --task-code) TASK_CODE="$2"; shift 2 ;;
    --image-repo) IMAGE_REPO="$2"; shift 2 ;;
    --env) ENV_PAIRS+=("$2"); shift 2 ;;
    --host) HOST_PAIRS+=("$2"); shift 2 ;;
    --hostname) HOSTNAME_VALUE="$2"; shift 2 ;;
    --notebook-pip) NOTEBOOK_PIP="$2"; shift 2 ;;
    --repository) REPOSITORY="true"; shift ;;
    --shared-site-packages) SHARED_SITE_PACKAGES="$2"; shift 2 ;;
    --gcs-mount) GCS_MOUNT="$2"; shift 2 ;;
    --check-only) CHECK_ONLY="true"; shift ;;
    --watch) WATCH="--watch"; shift ;;
    -h|--help) sed -n '2,40p' "$0"; exit 0 ;;
    *) echo "알 수 없는 옵션: $1 (--help 참고)" >&2; exit 1 ;;
  esac
done
if [ -z "${IMAGE}" ] && [ -n "${TASK_CODE}" ]; then
  echo "== 0/5 과제 이미지 찾기 (2.3-${TASK_CODE})"
  PRECHECK_ARGS=(image --task-code "${TASK_CODE}" --json)
  [ -n "${IMAGE_REPO}" ] && PRECHECK_ARGS+=(--image "${IMAGE_REPO}")
  PICKED="$(python3 "${ROOT}/05.migration/00_precheck.py" "${PRECHECK_ARGS[@]}" || true)"
  echo "${PICKED}"
  IMAGE="$(printf '%s' "${PICKED}" | python3 -c 'import json,sys
try:
    item = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
print(item["reference"] if item.get("verdict") != "FAIL" else "")')"
  [ -n "${IMAGE}" ] || { echo "과제 이미지를 쓸 수 없습니다 (위 detail · action 참고)" >&2; exit 1; }
fi
for pair in "task:${TASK}" "disk:${DISK}" "image:${IMAGE}" "project:${PROJECT}" "gsa:${GSA}"; do
  [ -n "${pair#*:}" ] || { echo "--${pair%%:*} 가 필요합니다 (--help 참고)" >&2; exit 1; }
done

AUTH=(--account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}")
mkdir -p "${ROOT}/.local"

echo "== 1/5 데이터 디스크 ${DISK}"
DISK_INFO="$(gcloud compute disks list --project="${SBX_GKE_PROJECT}" "${AUTH[@]}" \
  --filter="name=${DISK}" --format="value(zone.basename(),sizeGb,status,type.basename(),users.len())" 2>/dev/null)"
[ -n "${DISK_INFO}" ] || { echo "디스크를 찾지 못했습니다: ${SBX_GKE_PROJECT} / ${DISK}" >&2; exit 1; }
# users.len() last: it prints nothing when no VM uses the disk
read -r DISK_ZONE DISK_SIZE DISK_STATUS DISK_TYPE DISK_USERS <<<"${DISK_INFO}"
DISK_USERS="${DISK_USERS:-0}"
echo "zone=${DISK_ZONE} size=${DISK_SIZE}GB status=${DISK_STATUS} type=${DISK_TYPE} 연결된VM=${DISK_USERS}"
case "${DISK_ZONE}" in "${REGION}"-*) ;; *) echo "디스크 영역이 ${REGION} 이 아닙니다" >&2; exit 1 ;; esac
[ "${DISK_STATUS}" = "READY" ] || { echo "디스크 상태가 READY 가 아닙니다" >&2; exit 1; }
if [ "${DISK_USERS}" != "0" ]; then
  echo "디스크가 VM 에 연결되어 있습니다. 먼저 분리하세요:" >&2
  gcloud compute disks describe "${DISK}" --zone="${DISK_ZONE}" --project="${SBX_GKE_PROJECT}" "${AUTH[@]}" \
    --format="value(users)" >&2
  exit 1
fi

echo "== 2/5 이미지 digest"
if [[ "${IMAGE}" == *@sha256:* ]]; then
  IMAGE_DIGEST_REF="${IMAGE}"
else
  IMAGE_DIGEST="$(gcloud artifacts docker images describe "${IMAGE}" --account="${ADMIN_ACCOUNT}" \
    --format='value(image_summary.digest)' 2>/dev/null || true)"
  [ -n "${IMAGE_DIGEST}" ] || { echo "이미지를 찾지 못했습니다: ${IMAGE}" >&2; exit 1; }
  IMAGE_DIGEST_REF="${IMAGE%:*}@${IMAGE_DIGEST}"
fi
echo "${IMAGE_DIGEST_REF}"

echo "== 3/5 이미지 점검 (GKE 에서 임시 Pod 로 실행 · 끝나면 삭제)"
CHECK_POD="sbx-image-check-$(date +%H%M%S)"
kubectl run "${CHECK_POD}" -n "${CHECK_NAMESPACE}" --image="${IMAGE_DIGEST_REF}" --restart=Never \
  --command -- sh -c 'echo "uid=$(id -u) user=$(id -un 2>/dev/null)"; for c in jupyterhub configurable-http-proxy sudospawner jupyter start-notebook.py start-notebook.sh; do printf "%s=%s\n" "$c" "$(command -v $c || echo -)"; done; python3 --version 2>&1' >/dev/null
PHASE=""
for attempt in $(seq 1 60); do
  PHASE="$(kubectl get pod "${CHECK_POD}" -n "${CHECK_NAMESPACE}" -o jsonpath='{.status.phase}' 2>/dev/null || true)"
  WAITING="$(kubectl get pod "${CHECK_POD}" -n "${CHECK_NAMESPACE}" -o jsonpath='{.status.containerStatuses[0].state.waiting.reason}' 2>/dev/null || true)"
  [ "${PHASE}" = "Succeeded" ] || [ "${PHASE}" = "Failed" ] && break
  case "${WAITING}" in ErrImagePull|ImagePullBackOff|InvalidImageName) break ;; esac
  sleep 5
done
CHECK_LOG="$(kubectl logs "${CHECK_POD}" -n "${CHECK_NAMESPACE}" 2>/dev/null || true)"
if [ "${PHASE}" != "Succeeded" ]; then
  kubectl describe pod "${CHECK_POD}" -n "${CHECK_NAMESPACE}" | sed -n '/Events:/,$p' | tail -8
  kubectl delete pod "${CHECK_POD}" -n "${CHECK_NAMESPACE}" --wait=false >/dev/null 2>&1 || true
  echo "이미지 점검 실패 (phase=${PHASE:-없음} ${WAITING}). 이미지를 받지 못하면 GKE 노드 계정에 그 저장소 읽기 권한이 필요합니다." >&2
  exit 1
fi
kubectl delete pod "${CHECK_POD}" -n "${CHECK_NAMESPACE}" --wait=false >/dev/null 2>&1 || true
echo "${CHECK_LOG}"
value_of() { printf '%s\n' "${CHECK_LOG}" | sed -n "s/^$1=//p" | head -1; }
IMAGE_UID="$(printf '%s\n' "${CHECK_LOG}" | sed -n 's/^uid=\([0-9]*\).*/\1/p')"
# The platform Hub config (MANAGED) needs jupyterhub, configurable-http-proxy and sudospawner.
HAS_HUB="$( [ "$(value_of jupyterhub)" != "-" ] && [ "$(value_of configurable-http-proxy)" != "-" ] \
  && [ "$(value_of sudospawner)" != "-" ] && echo yes || echo no)"
HAS_JUPYTER="$( [ "$(value_of jupyter)" != "-" ] && echo yes || echo no)"
if [ "${MODE}" = "auto" ]; then
  if [ "${HAS_HUB}" = "yes" ]; then MODE="MANAGED"; elif [ "${HAS_JUPYTER}" = "yes" ]; then MODE="IMAGE"; else
    echo "이미지에 jupyterhub 도 jupyter 도 없습니다. --mode IMAGE 와 command 를 직접 정해야 합니다." >&2; exit 1; fi
fi
echo "실행 방식: ${MODE} (jupyterhub=${HAS_HUB}, jupyter=${HAS_JUPYTER}, uid=${IMAGE_UID:-?})"

echo "== 4/5 요청 JSON"
OUT="${ROOT}/.local/migrate-${TASK}.json"
python3 - "${OUT}" "${TASK}" "${AREA}" "${PROJECT}" "${GSA}" "${MEMBERS}" "${CPU}" "${MEMORY}" "${DISK}" \
  "${DISK_ZONE}" "${DISK_SIZE}" "${IMAGE_DIGEST_REF}" "${MODE}" "${IMAGE_UID:-1000}" "${EXPIRES}" \
  "${JUPYTER_HOST}" "${HUB_PORT}" "${DATA_MOUNT_PATH}" "${SBX_GKE_PROJECT}" "${REGION}" \
  "${HOSTNAME_VALUE}" "${NOTEBOOK_PIP}" "${REPOSITORY}" "${SHARED_SITE_PACKAGES}" "${GCS_MOUNT}" "${#ENV_PAIRS[@]}" \
  ${ENV_PAIRS[@]+"${ENV_PAIRS[@]}"} ${HOST_PAIRS[@]+"${HOST_PAIRS[@]}"} <<'PY'
import datetime, json, sys
(out, task, area, project, gsa, members, cpu, memory, disk, zone, size, image, mode, uid, expires,
 host, port, mount, gke_project, region, hostname, notebook_pip, repository, shared_site_packages, gcs_mount,
 env_count, *pairs) = sys.argv[1:]
env_pairs, host_pairs = pairs[:int(env_count)], pairs[int(env_count):]
base_path = f"/{area}/{task}/"
container = {"name": "jupyter", "image": image, "hub_port": int(port), "host": host, "base_path": base_path}
workload = {
    "area": area, "namespace": f"sbx-{area}-{task}", "running": True, "cpu": int(cpu), "memory_gib": int(memory),
    "storage": {"size_gb": int(size), "zone": zone, "existing_disk": disk},
    "containers": [container],
    # No automatic evening stop for the first 30 days after the move (verification period).
    "schedule": {"exempt_until": (datetime.date.today() + datetime.timedelta(days=30)).isoformat(),
                 "exempt_reason": "이전 직후 검증 기간"},
}
if mode == "IMAGE":
    workload["hub_config"] = "IMAGE"
    container["command"] = ["jupyter", "lab"]
    container["args"] = [f"--ip=0.0.0.0", f"--port={port}", "--no-browser", f"--ServerApp.base_url={base_path}",
                         f"--ServerApp.root_dir={mount}", "--ServerApp.allow_remote_access=True"]
    if uid == "0":
        container["args"].append("--allow-root")
# What the VM got from docker run (-e, --add-host, --hostname) and the notebook settings.
if env_pairs:
    container["env"] = dict(pair.split("=", 1) for pair in env_pairs)
aliases = {}
for pair in host_pairs:
    ip, _, names = pair.partition("=")
    aliases.setdefault(ip, []).extend(name for name in names.split(",") if name and name not in aliases.get(ip, []))
if aliases:
    workload["host_aliases"] = [{"ip": ip, "hostnames": names} for ip, names in aliases.items()]
if hostname:
    workload["hostname"] = hostname
if notebook_pip != "image" and mode != "IMAGE":
    workload["notebook_pip"] = notebook_pip
if shared_site_packages:
    workload["shared_site_packages"] = shared_site_packages
if gcs_mount:
    workload["gcs_mount"] = {"path": gcs_mount}
request = {
    "schema_version": "2.1",
    "request_id": f"REQ-MIG-{task.upper()}-DRAFT",
    "requested_by": "user01@sonmap.net",
    "approval": {"status": "APPROVED", "approval_id": f"migrate-{task}", "approved_at": "2026-01-01T00:00:00Z"},
    "action": "CREATE",
    "document_version": 1,
    "task": {"name": task, "display_name": f"{task} (VM 이전)", "expires_on": expires, "origin": "MIGRATED"},
    "identity": {"group_email": f"pgrp-gcp-dev-{task}@sonmap.net", "manage_group": False,
                 "jupyter_gsa": {"email": gsa, "create": False}},
    "project": {"manage": False, "project_id": project},
    "data": {"manage": False},
    "gke": {"project_id": gke_project, "cluster_name": "gke-sbx-main-an3", "location": region},
    "workload": workload,
}
if repository == "true":
    request["repository"] = {"create": True}
member_list = [item.strip() for item in members.split(",") if item.strip()]
if member_list:
    request["identity"]["members"] = member_list
json.dump(request, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY
cat "${OUT}"
echo

echo "== 5/5 제출"
if [ "${CHECK_ONLY}" = "true" ]; then
  echo "--check-only: 제출하지 않았습니다. 같은 인자에서 --check-only 를 빼고 --watch 를 붙여 실행하세요."
  exit 0
fi
"${ROOT}/03.sandbox_deploy/submit-request.sh" "${OUT}" ${WATCH}
echo
echo "확인: kubectl get pods,pvc -n sbx-${AREA}-${TASK}"
echo "접속: https://${JUPYTER_HOST}/${AREA}/${TASK}/"
[ "${MODE}" = "IMAGE" ] && echo "로그인 토큰: kubectl logs -n sbx-${AREA}-${TASK} deploy/jupyter | grep -o 'token=[0-9a-f]*' | tail -1"
exit 0
