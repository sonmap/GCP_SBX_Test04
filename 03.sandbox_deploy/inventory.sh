#!/usr/bin/env bash
# 프로젝트별 현재 자원 조회 (읽기 전용). 아무것도 만들거나 바꾸지 않음.
#
# 사용 (infra-son01, 저장소 최상위):
#   ./03.sandbox_deploy/inventory.sh                 # 전체 프로젝트
#   ./03.sandbox_deploy/inventory.sh gke01           # 플랫폼 프로젝트만
#   ./03.sandbox_deploy/inventory.sh edge hub tasks  # 여러 개
#   ./03.sandbox_deploy/inventory.sh asset           # Cloud Asset 으로 프로젝트별 자원 종류 · 개수 요약
#
# 대상 (인자 이름):
#   gke01  gcp-sbx-gke01             플랫폼: GKE · Cloud Run · 버킷 · Worker Pool · ALB · Infra Manager · 과제 Pod
#   edge   gcp-prod-edp-edge-509423  Artifact Registry (이미지 · PyPI)
#   hub    gcp-prod-edp-hub-vpchost  Shared VPC · 서브넷 · infra-son01 · Router/NAT · 방화벽 · DNS
#   admin  pjt-c-admin               데이터 레이크 (BigQuery · GCS)
#   tasks  폴더 아래 과제 프로젝트    프로젝트마다 상태 · 서비스 계정 · 버킷 · BigQuery
#
# 결과는 화면과 .local/inventory-<시각>.txt 에 같이 남음.
# 권한이 없는 조회는 "조회 불가 (권한 또는 API)" 로 표시하고 다음으로 넘어감.
# 환경 변수로 바꿀 수 있음: ADMIN_ACCOUNT, IMPERSONATE_SA (빈 값 = 가장 안 함), FOLDER_ID
set -uo pipefail

ADMIN_ACCOUNT="${ADMIN_ACCOUNT:-user01@sonmap.net}"
IMPERSONATE_SA="${IMPERSONATE_SA-tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com}"
FOLDER_ID="${FOLDER_ID:-154455658682}"
REGION="asia-northeast3"
SBX_GKE_PROJECT="gcp-sbx-gke01"
EDGE_PROJECT="gcp-prod-edp-edge-509423"
HUB_PROJECT="gcp-prod-edp-hub-vpchost"
DATALAKE_PROJECT="pjt-c-admin"
GKE_CLUSTER_NAME="gke-sbx-main-an3"
TASK_PROJECT_PREFIX="gcp-sbx-edp-"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "${ROOT}/.local"
REPORT_FILE="${ROOT}/.local/inventory-$(date +%Y%m%d-%H%M%S).txt"
exec > >(tee "${REPORT_FILE}") 2>&1

AUTH_ARGS=(--account="${ADMIN_ACCOUNT}")
[ -n "${IMPERSONATE_SA}" ] && AUTH_ARGS+=(--impersonate-service-account="${IMPERSONATE_SA}")

section() { printf '\n==================== %s ====================\n' "$*"; }
item() { printf '\n--- %s\n' "$*"; }

# gcloud 한 번 실행. 실패해도 멈추지 않고 사유 한 줄만 보여 줌.
run() {
  local output
  if output="$(gcloud "$@" "${AUTH_ARGS[@]}" --quiet 2>&1)"; then
    output="$(printf '%s\n' "${output}" | grep -v "^WARNING: This command is using service account impersonation")"
    [ -n "${output}" ] && printf '%s\n' "${output}" || echo "(없음)"
  else
    echo "조회 불가 (권한 또는 API): $(printf '%s\n' "${output}" | grep -E "ERROR|PERMISSION|denied|not enabled|Restricted" | head -1 | cut -c1-200)"
  fi
}

# BigQuery 데이터셋 목록 (REST · gcloud 토큰 사용 → 같은 계정 · 가장으로 조회)
bq_datasets() {
  local token
  token="$(gcloud auth print-access-token "${AUTH_ARGS[@]}" 2>/dev/null)" || { echo "조회 불가 (토큰)"; return; }
  curl -s -H "Authorization: Bearer ${token}" \
    "https://bigquery.googleapis.com/bigquery/v2/projects/$1/datasets?all=true&maxResults=200" \
  | python3 -c '
import json, sys
body = json.load(sys.stdin)
if "error" in body:
    print("조회 불가 (권한 또는 API):", body["error"].get("message", "")[:200])
else:
    rows = ["%s  (%s)" % (d["datasetReference"]["datasetId"], d.get("location", "")) for d in body.get("datasets", [])]
    print("\n".join(rows) or "(없음)")
'
}

inventory_gke01() {
  local project="${SBX_GKE_PROJECT}"
  section "${project} · 플랫폼"
  item "GKE 클러스터"
  run container clusters list --project="${project}" --format="table(name,location,status,currentMasterVersion,autopilot.enabled)"
  item "Cloud Run 서비스"
  run run services list --project="${project}" --region="${REGION}" --format="table(metadata.name,status.url,status.conditions[0].status:label=READY)"
  item "Cloud Run 현재 릴리스"
  run run services describe run-sbxtest01-provisioner --project="${project}" --region="${REGION}" \
    --format="value(spec.template.spec.containers[0].env)" | tr ';' '\n' | grep -o "PLATFORM_RELEASE_ID[^}]*" || true
  item "GCS 버킷"
  run storage buckets list --project="${project}" --format="table(name,location,storage_class)"
  item "Cloud Build Worker Pool"
  run builds worker-pools list --project="${project}" --region="${REGION}" --format="table(name.basename(),state)"
  item "Cloud Build 최근 10건"
  run builds list --project="${project}" --region="${REGION}" --limit=10 \
    --format="table(id.slice(0:8),createTime.date('%m-%d %H:%M'),status,tags.list())"
  item "Infrastructure Manager 배포"
  run infra-manager deployments list --project="${project}" --location="${REGION}" \
    --format="table(name.basename(),state,labels.task,labels.stage,updateTime.date('%m-%d %H:%M'))"
  item "서비스 계정"
  run iam service-accounts list --project="${project}" --format="table(email,disabled)"
  item "내부 ALB · URL 맵 · 백엔드 서비스 · 전달 규칙"
  run compute url-maps list --project="${project}" --regions="${REGION}" --format="table(name,defaultService.basename())"
  run compute backend-services list --project="${project}" --regions="${REGION}" --format="table(name,protocol,backends.len():label=NEG수)"
  run compute forwarding-rules list --project="${project}" --regions="${REGION}" --format="table(name,IPAddress,portRange,target.basename())"
  run compute addresses list --project="${project}" --regions="${REGION}" --format="table(name,address,addressType,status)"
  item "인증서 (Certificate Manager)"
  run certificate-manager certificates list --project="${project}" --location="${REGION}" \
    --format="table(name.basename(),sanDnsnames.list(),managed.state)"
  item "VM · 디스크 (GPU VM 과제)"
  run compute instances list --project="${project}" --format="table(name,zone.basename(),machineType.basename(),status)"
  run compute disks list --project="${project}" --format="table(name,zone.basename(),sizeGb,users.len():label=연결)"
  item "GKE 과제 Namespace · Pod (kubectl)"
  if command -v kubectl >/dev/null 2>&1; then
    if kubectl get namespaces >/dev/null 2>&1; then
      echo "[Deployment: Namespace · 이름 · READY]"
      kubectl get deploy -A --no-headers 2>/dev/null | awk '$1 ~ /^sbx-/ {printf "%-28s %-30s %s\n",$1,$2,$3}'
      echo "[Pod: Namespace · 이름 · READY · 상태]"
      kubectl get pods -A --no-headers 2>/dev/null | awk '$1 ~ /^sbx-/ {printf "%-28s %-45s %-6s %s\n",$1,$2,$3,$4}'
      echo "[PVC]"
      kubectl get pvc -A --no-headers 2>/dev/null | awk '$1 ~ /^sbx-/ {printf "%-28s %-30s %-8s %s\n",$1,$2,$3,$5}'
    else
      echo "조회 불가 (kubectl 인증 · 접속)"
    fi
  else
    echo "kubectl 없음"
  fi
}

inventory_edge() {
  local project="${EDGE_PROJECT}"
  section "${project} · Artifact Registry"
  item "저장소"
  run artifacts repositories list --project="${project}" --location="${REGION}" \
    --format="table(name.basename(),format,mode,sizeBytes.size(units_out=M):label=크기MB)"
  item "플랫폼 저장소 이미지 (ar-sbxtest01-platform)"
  run artifacts docker images list "${REGION}-docker.pkg.dev/${project}/ar-sbxtest01-platform" --include-tags \
    --format="table(package.basename(),tags.list(),updateTime.date('%m-%d %H:%M'))" --sort-by="~updateTime" --limit=30
}

inventory_hub() {
  local project="${HUB_PROJECT}"
  section "${project} · Shared VPC"
  item "VPC · 서브넷"
  run compute networks list --project="${project}" --format="table(name,x_gcloud_subnet_mode)"
  run compute networks subnets list --project="${project}" --regions="${REGION}" \
    --format="table(name,network.basename(),ipCidrRange,privateIpGoogleAccess)"
  item "VM"
  run compute instances list --project="${project}" --format="table(name,zone.basename(),machineType.basename(),status,networkInterfaces[0].networkIP)"
  item "Cloud Router · NAT"
  run compute routers list --project="${project}" --regions="${REGION}" --format="table(name,network.basename(),nats.len():label=NAT수)"
  item "방화벽 규칙"
  run compute firewall-rules list --project="${project}" --format="table(name,network.basename(),direction,sourceRanges.list(),allowed[].map().firewall_rule().list())"
  item "Shared VPC 연결 프로젝트"
  run compute shared-vpc associated-projects list "${project}"
  item "Cloud DNS 영역"
  run dns managed-zones list --project="${project}" --format="table(name,dnsName,visibility)"
}

inventory_admin() {
  local project="${DATALAKE_PROJECT}"
  section "${project} · 데이터 레이크"
  item "BigQuery 데이터셋"
  bq_datasets "${project}"
  item "GCS 버킷"
  run storage buckets list --project="${project}" --format="table(name,location)"
}

inventory_tasks() {
  section "과제 프로젝트 (폴더 ${FOLDER_ID})"
  local projects
  projects="$(gcloud projects list --filter="parent.id=${FOLDER_ID}" --format="value(projectId)" "${AUTH_ARGS[@]}" 2>/dev/null)"
  if [ -z "${projects}" ]; then
    projects="$(gcloud projects list --filter="projectId:${TASK_PROJECT_PREFIX}*" --format="value(projectId)" "${AUTH_ARGS[@]}" 2>/dev/null)"
  fi
  [ -n "${projects}" ] || { echo "과제 프로젝트 없음 또는 조회 불가"; return; }
  run projects list --filter="parent.id=${FOLDER_ID} OR projectId:${TASK_PROJECT_PREFIX}*" \
    --format="table(projectId,name,lifecycleState,createTime.date('%Y-%m-%d'))"
  local project
  for project in ${projects}; do
    item "${project}"
    echo "[서비스 계정]"
    run iam service-accounts list --project="${project}" --format="value(email)"
    echo "[GCS 버킷]"
    run storage buckets list --project="${project}" --format="value(name)"
    echo "[켜진 API 수]"
    run services list --enabled --project="${project}" --format="value(config.name)" | grep -vc "^조회 불가" || true
    echo "[BigQuery 데이터셋]"
    bq_datasets "${project}"
  done
  echo
  echo "결제 연결 상태는 infra-son01 에서 조회 불가 (Restricted VIP). Cloud Shell 에서:"
  echo "  gcloud billing projects describe <프로젝트> --format='value(billingEnabled,billingAccountName)'"
}

inventory_asset() {
  section "Cloud Asset · 프로젝트별 자원 종류 · 개수"
  local project
  for project in "${SBX_GKE_PROJECT}" "${EDGE_PROJECT}" "${HUB_PROJECT}" "${DATALAKE_PROJECT}"; do
    item "${project}"
    run asset search-all-resources --scope="projects/${project}" --format="value(assetType)" \
      | sort | uniq -c | sort -rn | head -40
  done
}

TARGETS=("$@")
[ ${#TARGETS[@]} -gt 0 ] || TARGETS=(gke01 edge hub admin tasks)
echo "조회 시각: $(date '+%Y-%m-%d %H:%M:%S %Z') · 계정: ${ADMIN_ACCOUNT}${IMPERSONATE_SA:+ · 가장: ${IMPERSONATE_SA}}"
for target in "${TARGETS[@]}"; do
  case "${target}" in
    gke01|edge|hub|admin|tasks|asset) "inventory_${target}" ;;
    *) echo "알 수 없는 대상: ${target} (gke01 edge hub admin tasks asset)" ;;
  esac
done
echo
echo "저장: ${REPORT_FILE}"
