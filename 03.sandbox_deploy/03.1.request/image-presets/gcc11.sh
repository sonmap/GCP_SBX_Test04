#!/bin/bash
# Image preset "gcc11": what the notebook VM startup script did at every boot,
# done once in the image (migration):
#   1. gcc / g++ 11 or newer (Ubuntu: toolchain PPA when the release has no gcc-11)
#   2. conda compiler names -> system gcc / g++
#   3. conda libstdc++ -> system libstdc++ (newer GLIBCXX for compiled packages)
# Runs as root in "새 이미지 만들기", after the apt step.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
current="$(gcc -dumpversion 2>/dev/null | cut -d. -f1 || true)"
if [ -z "$current" ] || [ "$current" -lt 11 ]; then
  apt-get update
  if ! apt-cache show gcc-11 >/dev/null 2>&1 && grep -qi '^ID=ubuntu' /etc/os-release; then
    apt-get install -y --no-install-recommends software-properties-common gnupg
    add-apt-repository -y ppa:ubuntu-toolchain-r/test
    apt-get update
  fi
  apt-get install -y --no-install-recommends gcc-11 g++-11
  ln -sf /usr/bin/gcc-11 /usr/bin/gcc
  ln -sf /usr/bin/g++-11 /usr/bin/g++
  rm -rf /var/lib/apt/lists/*
else
  echo "gcc ${current} is new enough"
fi
gcc --version | head -1

if [ -d /opt/conda/bin ]; then
  ln -sf /usr/bin/gcc /opt/conda/bin/x86_64-conda-linux-gnu-cc
  cxx=/opt/conda/bin/x86_64-conda-linux-gnu-c++
  if [ -e "$cxx" ] && [ ! -L "$cxx" ]; then mv "$cxx" "${cxx}.bk"; fi
  ln -sf /usr/bin/g++ "$cxx"
  echo "conda compilers -> system gcc / g++"
fi

system_lib="$(ls /usr/lib/x86_64-linux-gnu/libstdc++.so.6 2>/dev/null || true)"
if [ -d /opt/conda/lib ] && [ -n "$system_lib" ]; then
  ln -sf "$system_lib" /opt/conda/lib/libstdc++.so.6
  echo "conda libstdc++ -> $system_lib"
fi
