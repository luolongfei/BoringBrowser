#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
out="${RUNNER_TEMP:?}/samples.jsonl"
: > "$out"
lscpu | grep -E '^Architecture:|^CPU\(s\):|^Model name:'
declare -A binary=([bb]=opt/chromium.org/chromium/chrome [candidate]=opt/chromium.org/chromium/chrome [chrome]=chrome-linux64/chrome [cloak]=chrome [camoucat]=camoucat)
failed=0
sample() {
  local engine=${1%+} mode=$2 count=$3 trial=$4 seconds=$5
  local -a display=() bridge=() policy=()
  if [[ "$1" == *+ ]]; then
    policy=(--on-demand)
  fi
  if [[ "$engine" == camoucat || "$engine" == cloak ]]; then
    bridge=(-e PYTHONPATH=/opt/pw162:/app)
  fi
  if [[ "$mode" == desktop ]]; then
    display=(xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp')
  fi
  echo "Trial $trial: $1 $mode x$count"
  # One isolated container per sample. Only the test programs and one browser
  # directory are visible. No networking, host profiles or CI credentials.
  if ! timeout 105 docker run --rm --init --network none --shm-size 1gb \
    --security-opt seccomp="$PWD/deploy/seccomp_profile.json" \
    --mount "type=bind,src=$PWD/boringbrowser,dst=/app/boringbrowser,readonly" \
    --mount "type=bind,src=$PWD/tools,dst=/app/tools,readonly" \
    --mount "type=bind,src=$RUNNER_TEMP/engines/$engine,dst=/engine,readonly" \
    "${bridge[@]}" bb-compare "${display[@]}" python -m tools.browser_compare \
    "$engine" "/engine/${binary[$engine]}" "$mode" "$count" "$trial" --seconds "$seconds" "${policy[@]}" | tee -a "$out"; then
    return 1
  fi
}
# With no new build, isolate the renderer policy on the release and stock Chrome.
# With a build, compare both versions, the isolated change and the other engines.
engines=(bb bb+ chrome chrome+ cloak camoucat)
if [[ -n "${BB_CANDIDATE_RUN:-}" ]]; then
  test -x "$RUNNER_TEMP/engines/candidate/${binary[candidate]}"
  engines=(bb candidate candidate+ chrome cloak camoucat)
fi
if [[ "${BB_PGO_REFERENCE:-}" == 1 ]]; then
  binary[pgo]=${binary[bb]}
  test -x "$RUNNER_TEMP/engines/pgo/${binary[pgo]}"
  engines+=(pgo)
fi
cases=()
for engine in "${engines[@]}"; do
  for mode in desktop headless; do
    sample "$engine" "$mode" 1 0 1 || sample "$engine" "$mode" 1 0 1 || exit 1
    cases+=("$engine:$mode")
  done
done
for trial in 1 2 3 4 5; do
  for count in 1 4; do
    for i in "${!cases[@]}"; do
      index=$(( (i + (trial - 1) * 5) % ${#cases[@]} ))
      if (( trial % 2 == 0 )); then index=$(( ${#cases[@]} - index - 1 )); fi
      config=${cases[index]}
      engine=${config%:*}
      mode=${config#*:}
      sample "$engine" "$mode" "$count" "$trial" 4 || failed=1
    done
  done
done
exit "$failed"
