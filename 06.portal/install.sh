#!/usr/bin/env bash
# Installs the portal on infra-son01 (Ubuntu): PostgreSQL, a Python virtualenv,
# the database, and two systemd units (web + scheduler timer).
#
# Usage (repository root, as the VM login user with sudo):
#   ./06.portal/install.sh
# Run it again after `git pull` to update; it keeps config.json, .env and the data.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
RUN_USER="${SUDO_USER:-$(id -un)}"
DB_NAME="sandbox_portal"
DB_USER="sandbox_portal"
ENV_FILE="${HERE}/.env"

echo "== 1/5 패키지 (PostgreSQL · Python)"
sudo apt-get update -qq
sudo apt-get install -y -qq postgresql python3-venv python3-pip >/dev/null

echo "== 2/5 설정 파일"
if [ ! -f "${HERE}/config.json" ]; then
  cp "${HERE}/config.example.json" "${HERE}/config.json"
  echo "config.json 을 만들었습니다. billing_account · folder_id · gcloud_account 를 채우세요."
fi
if [ ! -f "${ENV_FILE}" ]; then
  DB_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
  SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
  umask 077
  cat > "${ENV_FILE}" <<ENV
DATABASE_URL=postgresql://${DB_USER}:${DB_PASSWORD}@127.0.0.1:5432/${DB_NAME}
PORTAL_SECRET_KEY=${SECRET_KEY}
PORTAL_CONFIG=${HERE}/config.json
ENV
  umask 022
  NEW_DB_PASSWORD="${DB_PASSWORD}"
fi

echo "== 3/5 데이터베이스"
if ! sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='${DB_USER}'" | grep -q 1; then
  [ -n "${NEW_DB_PASSWORD:-}" ] || { echo ".env 는 있는데 DB 계정이 없습니다. .env 를 지우고 다시 실행하세요."; exit 1; }
  sudo -u postgres psql -qc "CREATE ROLE ${DB_USER} LOGIN PASSWORD '${NEW_DB_PASSWORD}'"
fi
sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='${DB_NAME}'" | grep -q 1 \
  || sudo -u postgres createdb -O "${DB_USER}" "${DB_NAME}"

echo "== 4/5 Python 환경 · 테이블"
[ -d "${HERE}/.venv" ] || python3 -m venv "${HERE}/.venv"
"${HERE}/.venv/bin/pip" install -q --upgrade pip
"${HERE}/.venv/bin/pip" install -q -r "${HERE}/requirements.txt"
( cd "${HERE}" && set -a && . "${ENV_FILE}" && set +a && .venv/bin/python manage.py init-db )

echo "== 5/5 서비스 등록"
for unit in sandbox-portal.service sandbox-portal-scheduler.service sandbox-portal-scheduler.timer; do
  sed -e "s#@HERE@#${HERE}#g" -e "s#@USER@#${RUN_USER}#g" "${HERE}/systemd/${unit}" | sudo tee "/etc/systemd/system/${unit}" >/dev/null
done
sudo systemctl daemon-reload
sudo systemctl enable -q --now sandbox-portal.service sandbox-portal-scheduler.timer
sudo systemctl restart sandbox-portal.service
sleep 2
systemctl is-active sandbox-portal.service sandbox-portal-scheduler.timer
echo "완료. 다음: 운영자 계정 만들기 → README 3번"
