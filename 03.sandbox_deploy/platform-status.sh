#!/usr/bin/env bash
# 현재 상태 한눈에 (infra-son01 에서 실행 · 읽기 전용)
#   포탈 웹 · 예약 실행기 · PostgreSQL / 내부 ALB 전달 규칙 / 과제 Pod / 과제별 running
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SBX_GKE_PROJECT="gcp-sbx-gke01"
REGION="asia-northeast3"
ADMIN_ACCOUNT="${ADMIN_ACCOUNT:-user01@sonmap.net}"
TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
AUTH=(--account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}")

echo "==================== 상태 $(date '+%Y-%m-%d %H:%M:%S %Z') ===================="
echo "[infra-son01 서비스]"
for unit in postgresql sandbox-portal.service sandbox-portal-scheduler.timer; do
  printf '  %-34s %s\n' "${unit}" "$(systemctl is-active "${unit}" 2>/dev/null)"
done
printf '  %-34s %s\n' "포탈 http://127.0.0.1:8088/login" \
  "HTTP $(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:8088/login)"

echo "[내부 ALB 전달 규칙 · 172.31.96.2]"
rules="$(gcloud compute forwarding-rules list --project="${SBX_GKE_PROJECT}" --regions="${REGION}" "${AUTH[@]}" \
  --format="value(name,IPAddress,portRange)" 2>/dev/null)"
[ -n "${rules}" ] && printf '%s\n' "${rules}" | sed 's/^/  /' || echo "  없음 (삭제됨 · 접속 불가 · 비용 없음)"

echo "[과제 Pod]"
pods="$(kubectl get pods -A --no-headers 2>/dev/null | awk '$1 ~ /^sbx-/ {printf "  %-26s %-38s %-5s %s\n",$1,$2,$3,$4}')"
[ -n "${pods}" ] && printf '%s\n' "${pods}" || echo "  없음 (모두 중지)"

echo "[과제별 running (과제 문서)]"
"${ROOT}/03.sandbox_deploy/provisioner-get.sh" /tasks 2>/dev/null | sed '$d' | python3 -c '
import json, sys
try:
    tasks = json.load(sys.stdin)["tasks"]
except Exception:
    print("  조회 실패 (Provisioner)"); sys.exit()
for item in tasks:
    exempt = (item.get("schedule") or {}).get("exempt_until", "")
    url = item["urls"][0] if item.get("urls") else ""
    running = "true" if item["running"] else "false"
    note = "  자동종료예외~" + exempt if exempt else ""
    print("  %-10s running=%-5s %s%s" % (item["task"], running, url, note))
'
