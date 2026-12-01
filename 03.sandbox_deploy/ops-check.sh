#!/usr/bin/env bash
# 운영 점검 (개선 ③ ⑧ ⑨ ⑩): 배포 대기열 · ALB 경로 대조 · 드리프트 · 주기 작업.
# 포탈의 '운영 점검' 화면과 같은 호출을 명령으로 실행함.
#
# 사용 (infra-son01, 저장소 루트):
#   ./03.sandbox_deploy/ops-check.sh queue                 # 실행 중 배포 + WAITING 요청
#   ./03.sandbox_deploy/ops-check.sh tick                  # 대기 요청 시작 + 완료 알림
#   ./03.sandbox_deploy/ops-check.sh alb [과제]            # ALB 경로 대조 (생략 = 전체 + 고아 경로)
#   ./03.sandbox_deploy/ops-check.sh drift-start [과제…]   # 드리프트 점검 시작 (생략 = 전체, 마지막 단계)
#   ./03.sandbox_deploy/ops-check.sh drift [drift-id]      # 결과 (생략 = 최근)
#   ./03.sandbox_deploy/ops-check.sh drift-wait [과제…]    # 시작 → 끝날 때까지 기다려 결과 출력 (매일 실행용)
set -euo pipefail

COMMAND="${1:?usage: $0 queue | tick | alb [task] | drift-start [task…] | drift [id] | drift-wait [task…]}"
shift
. "$(dirname "$0")/platform-env.sh"

call() {  # call METHOD PATH [BODY]
  local response
  response="$(curl -sS -X "$1" "${PROVISIONER_URL}$2" -H "Authorization: Bearer ${ID_TOKEN}" \
    -H "Content-Type: application/json" ${3:+--data "$3"} -w '\n%{http_code}')"
  BODY="$(echo "${response}" | sed '$d')"
  CODE="$(echo "${response}" | tail -n1)"
}

show() {
  echo "${BODY}" | python3 -m json.tool --no-ensure-ascii 2>/dev/null || echo "${BODY}"
  echo "HTTP ${CODE}"
}

tasks_json() {  # ["task01","task02"] or empty
  [ "$#" -gt 0 ] || return 0
  python3 -c 'import json,sys; print(json.dumps({"tasks": sys.argv[1:]}))' "$@"
}

case "${COMMAND}" in
  queue) call GET /queue; show ;;
  tick) call POST /tick; show ;;
  alb)
    if [ "$#" -gt 0 ]; then call GET "/tasks/$1/alb"; else call GET /alb/check; fi
    echo "${BODY}" | python3 -c '
import json, sys
report = json.load(sys.stdin)
if "items" not in report:
    print(report)
    sys.exit(0)
print("%s · 문제 %s건 · %s" % (report["status"], report["problems"], report["url_map"]))
for item in report["items"]:
    health = "%s/%s" % (item.get("healthy", "-"), item.get("endpoints", "-"))
    print("  %-22s %-12s %-50s %s %s" % (item["result"], item["task"], item["url"], item["backend"], health))
for item in report["orphans"]:
    print("  %-22s %-62s %s" % ("ORPHAN", item["paths"], item["backend"]))
' 2>/dev/null || show
    echo "HTTP ${CODE}" ;;
  drift-start) call POST /drift "$(tasks_json "$@")"; show ;;
  drift) call GET "/drift${1:+/$1}"; show ;;
  drift-wait)
    call POST /drift "$(tasks_json "$@")"
    [ "${CODE}" = "202" ] || { show; exit 1; }
    DRIFT_ID="$(echo "${BODY}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["drift_id"])')"
    echo "드리프트 점검 ${DRIFT_ID} 시작 · 결과 대기 (최대 60분)"
    for attempt in $(seq 1 120); do
      sleep 30
      call GET "/drift/${DRIFT_ID}"
      [ "${CODE}" = "200" ] && break
    done
    show
    echo "${BODY}" | python3 -c 'import json,sys; sys.exit(0 if json.load(sys.stdin).get("status") == "IN_SYNC" else 2)' ;;
  *) echo "unknown command: ${COMMAND}" >&2; exit 1 ;;
esac
