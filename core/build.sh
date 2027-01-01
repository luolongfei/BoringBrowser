#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
source "$root/revisions.env"
work="${BB_BUILD_ROOT:-$root/work}"
mkdir -p "$work"
cd "$work"
work=$PWD
test "$(uname -sm)" = "Linux x86_64" || { echo "Linux x64 required"; exit 1; }
report() {
  echo "### $1"
  df -h .
  free -h
  echo "cpus=$(nproc) chromium=$CHROMIUM_REV"
}
export PATH="$PWD/depot_tools:$PATH" DEPOT_TOOLS_UPDATE=0
export BB_REPORT_DIR="${BB_REPORT_DIR:-$PWD/report}"
jobs="${BB_JOBS:-3}"
[[ "$jobs" =~ ^[1-9][0-9]*$ ]] || { echo "BB_JOBS must be positive"; exit 2; }
mkdir -p "$BB_REPORT_DIR"
build_args() {
  cat "$root/args.gn"
  if [[ "${BB_CACHE_BUILD:-0}" == 1 ]]; then
    # The stock Ubuntu ccache cannot safely cache Clang modules.
    printf '%s\n' 'use_clang_modules = false' 'cc_wrapper = "ccache"'
  fi
}
# Retry a pinned network transfer once. Never retry a compiler or test failure.
download() {
  "$@" && return 0
  echo "Retrying interrupted source transfer."
  sleep 8
  "$@"
}

# The upstream bucket serves gzip transparently. Check the actual LLVM bytes
# before GN, so every shard and the final link use exactly the same profile.
profile() {
  local name dir=chrome/build/pgo_profiles
  name=$(cat chrome/build/linux.pgo.txt)
  [[ "$name" =~ ^chrome-linux-[a-z0-9-]+[.]profdata$ ]] || return 2
  [[ "$LINUX_PGO_SHA256" =~ ^[a-f0-9]{64}$ ]] || return 2
  if [[ "$1" == fetch ]]; then
    mkdir -p "$dir"
    curl --fail --silent --show-error --location --proto '=https' --retry 3 \
      --max-time 300 --compressed --output "$dir/$name.part" \
      "https://storage.googleapis.com/chromium-optimization-profiles/pgo_profiles/$name"
    echo "$LINUX_PGO_SHA256  $dir/$name.part" | sha256sum -c -
    mv "$dir/$name.part" "$dir/$name"
  else
    echo "$LINUX_PGO_SHA256  $dir/$name" | sha256sum -c -
  fi
}

prepare() {
  if (( $(df -Pk . | awk 'NR==2 {print $4}') < 100000000 )); then
    echo "Insufficient disk for Chromium (100 GB preflight)."
    exit 2
  fi
  test ! -e src || { echo 'Use an empty BB_BUILD_ROOT for a clean build'; exit 2; }
  git init -q depot_tools
  download git -C depot_tools fetch --depth=1 https://chromium.googlesource.com/chromium/tools/depot_tools.git "$DEPOT_TOOLS_REV"
  git -C depot_tools checkout --detach FETCH_HEAD
  # A pinned depot_tools skips its implicit update and Python bootstrap.
  "$PWD/depot_tools/ensure_bootstrap"
  "$PWD/depot_tools/python-bin/python3" --version
  gclient config --unmanaged https://chromium.googlesource.com/chromium/src.git
  git init -q src
  git -C src remote add origin https://chromium.googlesource.com/chromium/src.git
  download git -C src fetch --depth=1 origin "$CHROMIUM_REV"
  git -C src checkout --detach FETCH_HEAD
  download gclient sync --no-history --nohooks --revision "src@$CHROMIUM_REV" -j 3
  cd src
  test "$(git rev-parse HEAD)" = "$CHROMIUM_REV"
  report checkout
  ./build/install-build-deps.sh --no-prompt --no-arm --no-chromeos-fonts
  gclient runhooks
  for patch in "$root"/patches/*.patch; do
    [[ -f "$patch" ]] || continue
    git apply --check "$patch"
    git apply "$patch"
  done
  profile fetch
  mkdir -p out/BB
  build_args > out/BB/args.gn
  report configuring
  gn gen out/BB --fail-on-unused-args
  report generated
  cp "$root/revisions.env" out/BB/args.gn "$BB_REPORT_DIR/"
}

configured() {
  cd "$work/src"
  test "$(git rev-parse HEAD)" = "$CHROMIUM_REV"
  test "$(git -C ../depot_tools rev-parse HEAD)" = "$DEPOT_TOOLS_REV"
  build_args | cmp - out/BB/args.gn
  profile check
  test -s out/BB/build.ninja
}

compile() {
  autoninja -C out/BB -j "$jobs" chrome
  report compiled
  out/BB/chrome --version | tee "$BB_REPORT_DIR/version.txt"
  sha256sum out/BB/chrome | tee "$BB_REPORT_DIR/chrome.sha256"
}

package() {
  gn desc out/BB //chrome/installer/linux:stable_deb outputs
  autoninja -C out/BB -j "$jobs" chrome/installer/linux:stable_deb
  local -a packages
  mapfile -t packages < <(find out/BB -maxdepth 1 -type f -name '*stable*amd64.deb')
  (( ${#packages[@]} == 1 )) || { echo "Expected one amd64 deb"; exit 1; }
  local package="${packages[0]}"
  test "$(dpkg-deb -f "$package" Architecture)" = "amd64"
  dpkg-deb -f "$package" Package Version Architecture | tee "$BB_REPORT_DIR/package.txt"
  dpkg-deb -c "$package" > "$BB_REPORT_DIR/files.txt"
  grep -Eq '/(chrome|chromium)(-browser)?$' "$BB_REPORT_DIR/files.txt"
  mkdir -p "$work/packages"
  cp "$package" "$work/packages/"
  (cd "$work/packages" && sha256sum ./*.deb > SHA256SUMS)
  report packaged
}

report preflight
case "${1:-}" in
  --check) exit 0 ;;
  --prepare) prepare ;;
  --probe) configured; bash "$root/verify_patch.sh" ;;
  --compile) configured; compile ;;
  --package) configured; package ;;
  "") prepare; compile ;;
  *) echo "Usage: build.sh [--check|--prepare|--probe|--compile|--package]" >&2; exit 2 ;;
esac
