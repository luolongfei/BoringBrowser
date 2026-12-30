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
    limit=$((292 * 60))
    started=$SECONDS
    timeout --signal=INT --kill-after=90s "${limit}s" \
      autoninja -C out/BB -j "${BB_JOBS:-4}" -f bb-shard.ninja bb_objects || code=$?
    elapsed=$((SECONDS - started))
    echo "$code" > "$report/warm-status"
    ccache --show-stats --verbose > "$report/stats.txt" || true
    ccache --print-stats > "$report/stats.tsv" || : > "$report/stats.tsv"
    report_code=0
    python3 "$here/warm_report.py" "$report" "$elapsed" "$limit" \
      | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}" || report_code=$?
    if [[ "$code" != 0 && "$code" != 124 ]]; then exit "$code"; fi
    if [[ "$report_code" != 0 ]]; then exit "$report_code"; fi
    df -h .
    ;;
  *) exit 2 ;;
esac
