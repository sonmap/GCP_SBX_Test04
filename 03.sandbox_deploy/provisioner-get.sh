#!/usr/bin/env bash
# Calls one read-only path of the Provisioner (Cloud Run) and prints the JSON.
# These are the lookups a portal uses to show the state of the environment.
#
# Usage (infra-son01, repository root):
#   ./03.sandbox_deploy/provisioner-get.sh /healthz
#   ./03.sandbox_deploy/provisioner-get.sh /tasks
#   ./03.sandbox_deploy/provisioner-get.sh /tasks/task01
#   ./03.sandbox_deploy/provisioner-get.sh /tasks/task01/resources
#   ./03.sandbox_deploy/provisioner-get.sh /images
#   ./03.sandbox_deploy/provisioner-get.sh /requests/<요청번호>
set -euo pipefail

PATH_ARG="${1:?usage: $0 </healthz | /tasks | /tasks/<과제> | /tasks/<과제>/resources | /images | /requests/<요청번호>>}"
. "$(dirname "$0")/platform-env.sh"

RESPONSE="$(curl -sS "${PROVISIONER_URL}${PATH_ARG}" -H "Authorization: Bearer ${ID_TOKEN}" -w '\n%{http_code}')"
echo "${RESPONSE}" | sed '$d' | python3 -m json.tool --no-ensure-ascii 2>/dev/null || echo "${RESPONSE}" | sed '$d'
echo "HTTP $(echo "${RESPONSE}" | tail -n1)"
