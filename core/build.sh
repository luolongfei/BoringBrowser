#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
source "$root/revisions.env"
work="${BB_BUILD_ROOT:-$root/work}"
mkdir -p "$work"
cd "$work"
test "$(uname -sm)" = "Linux x86_64" || { echo "Linux x64 required"; exit 1; }
report() {
  echo "### $1"
  df -h .
  free -h
  echo "cpus=$(nproc) chromium=$CHROMIUM_REV"
}
report preflight
if [[ "${1:-}" == --check ]]; then exit 0; fi
if (( $(df -Pk . | awk 'NR==2 {print $4}') < 100000000 )); then
  echo "Insufficient disk for Chromium (100 GB preflight)."
  exit 2
fi
test ! -e src || { echo 'Use an empty BB_BUILD_ROOT for a clean build'; exit 2; }
git init -q depot_tools
git -C depot_tools fetch --depth=1 https://chromium.googlesource.com/chromium/tools/depot_tools.git "$DEPOT_TOOLS_REV"
git -C depot_tools checkout --detach FETCH_HEAD
export PATH="$PWD/depot_tools:$PATH" DEPOT_TOOLS_UPDATE=0
# A pinned depot_tools skips its implicit update and Python bootstrap.
"$PWD/depot_tools/ensure_bootstrap"
"$PWD/depot_tools/python-bin/python3" --version
gclient config --unmanaged https://chromium.googlesource.com/chromium/src.git
git init -q src
git -C src remote add origin https://chromium.googlesource.com/chromium/src.git
git -C src fetch --depth=1 origin "$CHROMIUM_REV"
git -C src checkout --detach FETCH_HEAD
gclient sync --no-history --nohooks --revision "src@$CHROMIUM_REV" -j 3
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
mkdir -p out/BB
cp "$root/args.gn" out/BB/
report configuring
gn gen out/BB --fail-on-unused-args
report generated
autoninja -C out/BB -j "${BB_JOBS:-3}" chrome
report compiled
out/BB/chrome --version
sha256sum out/BB/chrome
