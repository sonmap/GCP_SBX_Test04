#!/usr/bin/env bash
# 하루 작업을 끝낼 때 (infra-son01 에서 실행). 비용이 나가는 것을 멈추고 데이터는 그대로 둠.
#   1) 모든 과제 Pod 중지 (자동 종료 예외 과제 포함, Deployment 0개 · 디스크 유지)
#   2) 내부 ALB 전달 규칙 2개 삭제 (설정은 .local/ 에 저장 · URL 맵 · 백엔드 · 인증서 · IP 는 유지)
#   3) 포탈 웹 · 예약 실행기 · PostgreSQL 중지
# 다시 켜기: ./03.sandbox_deploy/platform-resume.sh [과제 …]
# infra-son01 VM 자체 중지는 PC · Cloud Shell 에서 (README 참고)
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SBX_GKE_PROJECT="gcp-sbx-gke01"
REGION="asia-northeast3"
ADMIN_ACCOUNT="${ADMIN_ACCOUNT:-user01@sonmap.net}"
TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
AUTH=(--account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}")
cd "${ROOT}"
mkdir -p .local

echo "== 1/3 모든 과제 Pod 중지"
./03.sandbox_deploy/submit-request.sh v21-scale-all-force.json || echo "일괄 중지 요청 실패 (위 출력 확인)"
for attempt in $(seq 1 18); do
  left="$(kubectl get pods -A --no-headers 2>/dev/null | awk '$1 ~ /^sbx-/' | wc -l)"
  echo "  $(date +%H:%M:%S) 남은 과제 Pod ${left}개"
  [ "${left}" -eq 0 ] && break
  sleep 10
done

echo "== 2/3 내부 ALB 전달 규칙 삭제"
for rule in fr-alb-sbxtest01-shared-http fr-alb-sbxtest01-shared-https; do
  if gcloud compute forwarding-rules describe "${rule}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
      "${AUTH[@]}" --format=json > ".local/${rule}.json" 2>/dev/null; then
    gcloud compute forwarding-rules delete "${rule}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
      "${AUTH[@]}" --quiet && echo "삭제: ${rule}"
  else
    echo "없음: ${rule}"
  fi
done

echo "== 3/3 포탈 웹 · 예약 실행기 · PostgreSQL 중지"
sudo systemctl stop sandbox-portal-scheduler.timer sandbox-portal.service postgresql
systemctl is-active sandbox-portal-scheduler.timer sandbox-portal.service postgresql | paste -sd' ' -

echo
"${ROOT}/03.sandbox_deploy/platform-status.sh"
