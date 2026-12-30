#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Called from a freshly configured Chromium src checkout.
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
patch="$root/experiments/0001-default-no-preloading.patch"
target=chrome/browser/preloading/preloading_prefs.cc
results="${BB_REPORT_DIR:-$PWD/../report}"
mkdir -p "$results"
git diff --exit-code HEAD -- "$target"
git apply --check "$patch"

snapshot() {
  local phase=$1
  local -a objects
  echo "### $phase"
  autoninja -C out/BB -j "${BB_JOBS:-3}" "../../$target^"
  mapfile -t objects < <(find out/BB/obj -type f -name 'preloading_prefs.o' | LC_ALL=C sort)
  (( ${#objects[@]} > 0 )) || { echo "No preloading_prefs object"; exit 1; }
  for object in "${objects[@]}"; do
    test -s "$object"
    readelf -h "$object" > /dev/null
  done
  sha256sum "${objects[@]}" | tee "$results/$phase.sha256"
}

snapshot baseline
git apply "$patch"
revert() {
  git apply -R --check "$patch" && git apply -R "$patch"
}
trap revert EXIT
snapshot experiment
if cmp -s "$results/baseline.sha256" "$results/experiment.sha256"; then
  echo "Experiment did not change the compiled object" >&2
  exit 1
fi
revert
trap - EXIT
git diff --exit-code HEAD -- "$target"
snapshot restored
cmp "$results/baseline.sha256" "$results/restored.sha256"
echo 'Baseline, patched object and clean rollback verified.'
