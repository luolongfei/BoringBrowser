#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
out="${RUNNER_TEMP:?}/samples.jsonl"
: > "$out"
lscpu | grep -E '^Architecture:|^CPU\(s\):|^Model name:'
declare -A binary=([bb]=opt/chromium.org/chromium/chrome [chrome]=chrome-linux64/chrome [cloak]=chrome [camoucat]=camoucat)
failed=0
sample() {
  local engine=$1 mode=$2 count=$3 trial=$4 seconds=$5
  local -a display=() bridge=()
  if [[ "$engine" == camoucat || "$engine" == cloak ]]; then
    bridge=(-e PYTHONPATH=/opt/pw162:/app)
  fi
  if [[ "$mode" == desktop ]]; then
    display=(xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp')
  fi
  echo "Trial $trial: $engine $mode x$count"
  # One isolated container per sample. Only the test programs and one browser
  # directory are visible. No networking, host profiles or CI credentials.
  if ! timeout 105 docker run --rm --init --network none --shm-size 1gb \
    --security-opt seccomp="$PWD/deploy/seccomp_profile.json" \
    --mount "type=bind,src=$PWD/boringbrowser,dst=/app/boringbrowser,readonly" \
    --mount "type=bind,src=$PWD/tools,dst=/app/tools,readonly" \
    --mount "type=bind,src=$RUNNER_TEMP/engines/$engine,dst=/engine,readonly" \
    "${bridge[@]}" bb-compare "${display[@]}" python -m tools.browser_compare \
    "$engine" "/engine/${binary[$engine]}" "$mode" "$count" "$trial" --seconds "$seconds" | tee -a "$out"; then
    failed=1
    return 1
  fi
}
# Prime files in the OS cache. A failed preflight must not erase other engines' data.
declare -A unavailable=()
for engine in bb chrome cloak camoucat; do
  sample "$engine" desktop 1 0 1 || sample "$engine" desktop 1 0 1 || unavailable[$engine]=1
done
cases=(bb:desktop cloak:desktop camoucat:desktop chrome:desktop
       bb:headless cloak:headless camoucat:headless chrome:headless
       bb:compact bb:software)
for trial in 1 2 3; do
  for count in 1 4; do
    for i in "${!cases[@]}"; do
      config=${cases[(i + (trial - 1) * 3) % ${#cases[@]}]}
      engine=${config%:*}
      mode=${config#*:}
      if [[ -z "${unavailable[$engine]:-}" ]]; then
        sample "$engine" "$mode" "$count" "$trial" 4 || true
      fi
    done
  done
done
exit "$failed"
