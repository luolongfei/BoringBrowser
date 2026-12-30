#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
cd "${BB_BUILD_ROOT:?}/src"
report="$BB_BUILD_ROOT/report"
mkdir -p "$report" "${CCACHE_DIR:?}" "${CCACHE_TEMPDIR:?}"
ccache --zero-stats
ccache --show-config | grep -E 'cache_dir|compiler_check|sloppiness|max_size'
siso query graph -C out/BB | python3 "$root/objects.py" "${1:?sample or N/M}" --report "$report"
start=$SECONDS
autoninja -C out/BB -j "${BB_JOBS:-4}" -f bb-shard.ninja bb_objects
echo "compile_seconds=$((SECONDS - start))"
ccache --show-stats --verbose | tee "$report/stats.txt"
ccache --print-stats > "$report/stats.tsv"
cd out/BB
xargs -r sha256sum < "$report/targets.txt" > "$report/result.sha256"
test -s "$report/result.sha256"
wc -l "$report/result.sha256"
size=$(du -sb "$CCACHE_DIR" | cut -f1)
echo "cache_bytes=$size"
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  {
    echo "graph=$(cat "$report/objects.sha256")"
    echo "results=$(sha256sum "$report/result.sha256" | cut -d' ' -f1)"
    echo "cache_bytes=$size"
    echo "hits=$(awk '$1=="direct_cache_hit" || $1=="preprocessed_cache_hit"{v+=$2} END{print v+0}' "$report/stats.tsv")"
    echo "selected=$(wc -l < "$report/targets.txt")"
  } >> "$GITHUB_OUTPUT"
fi
