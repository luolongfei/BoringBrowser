#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
report="${BB_BUILD_ROOT:?}/report"
cd "$BB_BUILD_ROOT/src"
case "${1:?select or warm}" in
  select)
    case "${BB_PART:?}" in
      common) target=common ;;
      part-[0-7]) target="leaf:${BB_PART#part-}/8" ;;
      link) target=0/1 ;;
      *) exit 2 ;;
    esac
    siso query graph -C out/BB | python3 "$here/objects.py" "$target" --report "$report" --defer-above 1024
    graph=$(cat "$report/partition.sha256")
    if [[ "$BB_PART" != common ]]; then test "$graph" = "${BB_GRAPH:?}"; fi
    echo "BB_GRAPH=$graph" >> "$GITHUB_ENV"
    echo "graph=$graph" >> "$GITHUB_OUTPUT"
    cat "$report/summary.json" | tee -a "$GITHUB_STEP_SUMMARY"
    ;;
  warm)
    test "${CCACHE_REMOTE_ONLY:?}" = 1
    test -n "${CCACHE_REMOTE_STORAGE:?}"
    mkdir -p "$CCACHE_DIR" "$CCACHE_TEMPDIR"
    ccache --zero-stats
    code=0
    # A partial cache is valid. Never accept a compiler failure as a timeout.
    timeout --signal=INT --kill-after=90s 292m \
      autoninja -C out/BB -j "${BB_JOBS:-4}" -f bb-shard.ninja bb_objects || code=$?
    if [[ "$code" == 124 ]]; then
      echo "Warm-up time limit reached. The link job rebuilds cache misses." | tee -a "$GITHUB_STEP_SUMMARY"
    elif [[ "$code" != 0 ]]; then
      exit "$code"
    fi
    echo "$code" > "$report/warm-status"
    ccache --show-stats --verbose | tee "$report/stats.txt"
    ccache --print-stats > "$report/stats.tsv"
    python3 - "$report" <<'PY'
from pathlib import Path
import sys
report = Path(sys.argv[1])
targets = (report/"targets.txt").read_text().splitlines()
built = sum((Path("out/BB") / target).is_file() for target in targets)
print(f"Compiled {built}/{len(targets)} selected objects")
if not built or (built != len(targets) and (report/"warm-status").read_text().strip()=="0"):
    raise SystemExit("Unexpected object count")
PY
    df -h .
    ;;
  *) exit 2 ;;
esac
