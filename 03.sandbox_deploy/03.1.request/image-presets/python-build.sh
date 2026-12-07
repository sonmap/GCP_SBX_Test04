#!/bin/bash
# Image preset "python-build": libraries pip needs to build packages from source
# (the notebook VM installed them at every boot for Python 3.11). A package the
# distribution does not have (e.g. libncurses5-dev on newer releases) is skipped.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
for package in sqlite3 libsqlite3-dev bzip2 libbz2-dev libncurses5-dev libncursesw5-dev libffi-dev \
               libreadline-dev openssl libssl-dev xz-utils liblzma-dev build-essential; do
  apt-get install -y --no-install-recommends "$package" || echo "skip ${package} (not in this release)"
done
rm -rf /var/lib/apt/lists/*
