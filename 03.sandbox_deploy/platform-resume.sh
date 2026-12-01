#!/usr/bin/env bash
# 비용 절감 중지 뒤 다시 켜기 (infra-son01 에서 실행). 이미 켜진 것은 건너뜀.
#   0) PostgreSQL · 포탈 웹 · 예약 실행기 시작
#   1) 내부 ALB 전달 규칙 2개 (80 · 443) — 없을 때만 생성
#   2) 과제 시작 (인자로 받은 과제, 생략 시 task01)
#
# 사용: ./03.sandbox_deploy/platform-resume.sh [task01 task02 …]
# 전제: infra-son01 VM 이 켜져 있음 (PC · Cloud Shell 에서 gcloud compute instances start)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SBX_GKE_PROJECT="gcp-sbx-gke01"
REGION="asia-northeast3"
VPC_HOST_PROJECT="gcp-prod-edp-hub-vpchost"
NETWORK="vpc-prod-edp-hub"
ADMIN_ACCOUNT="${ADMIN_ACCOUNT:-user01@sonmap.net}"
TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
ILB_VIP_SUBNET="subnet-prod-edp-alb-frontend-an3"
ALB_ADDRESS_NAME="ip-alb-sbxtest01-shared"
TASKS=("$@")
[ ${#TASKS[@]} -gt 0 ] || TASKS=(task01)

AUTH=(--account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}")
NETWORK_ARGS=(--load-balancing-scheme=INTERNAL_MANAGED
  --network="projects/${VPC_HOST_PROJECT}/global/networks/${NETWORK}"
  --subnet="projects/${VPC_HOST_PROJECT}/regions/${REGION}/subnetworks/${ILB_VIP_SUBNET}"
  --address="${ALB_ADDRESS_NAME}" --allow-global-access)

ensure_rule() {
  local name="$1" port="$2" proxy_kind="$3" proxy_name="$4"
  if gcloud compute forwarding-rules describe "${name}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
      "${AUTH[@]}" --format="value(name)" >/dev/null 2>&1; then
    echo "있음: ${name}"
  else
    gcloud compute forwarding-rules create "${name}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
      "${NETWORK_ARGS[@]}" --ports="${port}" "--target-${proxy_kind}-proxy=${proxy_name}" \
      "--target-${proxy_kind}-proxy-region=${REGION}" "${AUTH[@]}" --quiet
  fi
}

echo "== 0/3 PostgreSQL · 포탈 웹 · 예약 실행기"
sudo systemctl start postgresql sandbox-portal.service sandbox-portal-scheduler.timer
systemctl is-active postgresql sandbox-portal.service sandbox-portal-scheduler.timer | paste -sd' ' -

echo "== 1/3 내부 ALB 전달 규칙"
ensure_rule fr-alb-sbxtest01-shared-http 80 http http-proxy-alb-sbxtest01-shared
ensure_rule fr-alb-sbxtest01-shared-https 443 https https-proxy-alb-sbxtest01-shared
gcloud compute forwarding-rules list --project="${SBX_GKE_PROJECT}" --regions="${REGION}" "${AUTH[@]}" \
  --format="table(name,IPAddress,portRange)" 2>/dev/null

echo "== 2/3 과제 시작: ${TASKS[*]}"
for task in "${TASKS[@]}"; do
  "${ROOT}/03.sandbox_deploy/update-task.sh" "${task}" running=true || echo "시작 실패: ${task} (위 출력 확인)"
done

echo "== 3/3 Pod 준비 대기 (최대 5분)"
for attempt in $(seq 1 30); do
  not_ready="$(kubectl get pods -A --no-headers 2>/dev/null | awk '$1 ~ /^sbx-/ {split($3, r, "/"); if (r[1] != r[2] || $4 != "Running") print}' | wc -l)"
  total="$(kubectl get pods -A --no-headers 2>/dev/null | awk '$1 ~ /^sbx-/' | wc -l)"
  echo "  $(date +%H:%M:%S) Pod ${total}개 중 준비 안 됨 ${not_ready}개"
  [ "${total}" -gt 0 ] && [ "${not_ready}" -eq 0 ] && break
  sleep 10
done
kubectl get pods -A --no-headers 2>/dev/null | awk '$1 ~ /^sbx-/ {printf "%-28s %-40s %-6s %s\n",$1,$2,$3,$4}'
echo
"${ROOT}/03.sandbox_deploy/platform-status.sh"
echo
echo "PC 에서 연결: 11.daily-ops/README.md 의 '3. PC 연결'"
