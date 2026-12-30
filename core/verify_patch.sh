#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Called from a freshly configured Chromium src checkout.
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
report="${BB_REPORT_DIR:-$PWD/../report}"

snapshot() {
  local phase=$1
  local -a objects
  echo "### $phase"
  autoninja -C out/BB -j "${BB_JOBS:-3}" "../../$target^"
  mapfile -t objects < <(find out/BB/obj -type f -name "$object" | LC_ALL=C sort)
  (( ${#objects[@]} > 0 )) || { echo "No $object"; exit 1; }
  local output
  for output in "${objects[@]}"; do
    test -s "$output"
    readelf -h "$output" > /dev/null
  done
  sha256sum "${objects[@]}" | tee "$results/$phase.sha256"
}

# Isolate the rollback trap and the object hashes for each translation unit.
probe() (
  patch="$root/experiments/$1"
  target="$2"
  results="${3:-$report}"
  object="$(basename "$target" .cc).o"
  mkdir -p "$results"
  sha256sum "$patch" | cut -d ' ' -f1 > "$results/experiment-patch.sha256"
  echo "$target" > "$results/experiment-target.txt"
  git diff --exit-code HEAD -- "$target"
  git apply --check "$patch"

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
)

case "${BB_EXPERIMENT:-preloading}" in
  preloading)
    probe 0001-default-no-preloading.patch \
      chrome/browser/preloading/preloading_prefs.cc
    ;;
  image-limit)
    probe 0002-image-response-limit.patch \
      third_party/blink/renderer/platform/loader/fetch/resource_loader.cc
    ;;
  omnibox)
    probe 0003-omnibox-on-demand.patch \
      chrome/browser/ui/views/omnibox/omnibox_popup_presenter.cc
    probe tests/omnibox-on-demand.patch \
      chrome/browser/ui/views/omnibox/omnibox_webui_popup_defer_creation_browsertest.cc \
      "$report/browser-test"
    ;;
  *) echo 'Unknown C++ experiment' >&2; exit 2 ;;
esac
