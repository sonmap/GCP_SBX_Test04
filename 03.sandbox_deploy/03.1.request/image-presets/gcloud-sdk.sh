#!/bin/bash
# Image preset "gcloud-sdk": what the notebook VM startup script did at every boot,
# done once in the image (migration: gcloud SDK upgrade, NVIDIA apt key).
#   1. NVIDIA apt repositories: replace the revoked key (7fa2af80) with the
#      current one, so apt-get update works again
#   2. Google Cloud apt key: refresh (expired keys stop apt-get update)
#   3. gcloud SDK: upgrade the google-cloud-* packages the image has
#      (google-cloud-cli when it has none)
# Runs as root in "새 이미지 만들기", before the apt / pip steps.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
sources="/etc/apt/sources.list /etc/apt/sources.list.d"
apt_key() { command -v apt-key >/dev/null 2>&1; }

if ! command -v curl >/dev/null 2>&1 || ! command -v gpg >/dev/null 2>&1; then
  # Without working keys apt-get update may fail; install from what is reachable.
  apt-get update || true
  apt-get install -y --no-install-recommends ca-certificates curl gnupg
fi

for repo in $(grep -rhoE 'https?://developer\.download\.nvidia\.com/compute/(cuda|machine-learning)/repos/[a-z0-9]+/x86_64' $sources 2>/dev/null | sort -u); do
  case "$repo" in
    */cuda/*) key="3bf863cc.pub" ;;
    *) key="7fa2af80.pub" ;;
  esac
  echo "NVIDIA key ${key} for ${repo}"
  if apt_key; then
    apt-key del 7fa2af80 >/dev/null 2>&1 || true
    curl -fsSL "${repo/http:/https:}/${key}" | apt-key add -
  fi
  # Trusted for every source line, also where apt-key no longer exists.
  curl -fsSL "${repo/http:/https:}/${key}" | gpg --batch --yes --dearmor -o "/etc/apt/trusted.gpg.d/nvidia-${key%.pub}.gpg"
done

if grep -rqs packages.cloud.google.com $sources; then
  echo "Google Cloud apt key refresh"
  # The keyring the existing source line names (signed-by), else the global one.
  keyring="$(grep -rhE 'packages\.cloud\.google\.com' $sources 2>/dev/null | grep -oE 'signed-by=[^] ]+' | head -1 | cut -d= -f2 || true)"
  curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg \
    | gpg --batch --yes --dearmor -o "${keyring:-/etc/apt/trusted.gpg.d/cloud.google.gpg}"
  if apt_key; then curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg | apt-key add -; fi
else
  echo "deb [signed-by=/usr/share/keyrings/cloud.google.gpg] https://packages.cloud.google.com/apt cloud-sdk main" \
    > /etc/apt/sources.list.d/google-cloud-sdk.list
  curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg | gpg --batch --yes --dearmor -o /usr/share/keyrings/cloud.google.gpg
fi

apt-get update
# dpkg-query exits 1 when nothing matches (a base without gcloud): not an error here.
installed="$( (dpkg-query -W -f='${binary:Package} ${db:Status-Status}\n' 'google-cloud-*' 2>/dev/null || true) \
  | awk '$2 == "installed" {print $1}')"
if [ -n "$installed" ]; then
  echo "upgrade: $installed"
  # shellcheck disable=SC2086
  apt-get install -y --only-upgrade $installed
else
  apt-get install -y --no-install-recommends google-cloud-cli
fi
gcloud --version | head -1
rm -rf /var/lib/apt/lists/*
