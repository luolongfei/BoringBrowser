#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# The portable archive is extracted as the runner user and mounted read-only. Package
# scripts never run. The test process has no external network or host data.
set -euo pipefail
report="${RUNNER_TEMP:?}/candidate-report"
mkdir -p "$report"
image="bb-candidate-test"
docker build --target candidate-check -t "$image" .
run_check() {
  docker run --rm --network none --init --shm-size 1gb \
    --security-opt seccomp="$PWD/deploy/seccomp_profile.json" \
    --mount "type=bind,src=$RUNNER_TEMP/engine,dst=/candidate,readonly" \
    --mount "type=bind,src=$PWD/tests,dst=/tests,readonly" \
    --mount "type=bind,src=$PWD/tools,dst=/app/tools,readonly" \
    --mount "type=bind,src=$PWD/core/experiments,dst=/experiments,readonly" \
    -e BB_TEST_DESKTOP=1 -e BB_CHROME -e BB_EXPECTED_VERSION "$@"
}
run_check "$image" /tests/test_desktop_linux.py /tests/test_browsing.py \
  /tests/test_autoplay.py /tests/test_socks_browser.py /tests/test_tab_restore.py \
  /tests/test_image_limit.py /tests/test_proxy_check.py /tests/test_preference_lifecycle.py \
  /tests/test_controller.py /tests/test_proxy_browser.py /tests/test_context_proxy.py \
  /tests/test_context_routing.py /tests/test_proxy_events.py /tests/test_client_profiles.py \
  /tests/test_client_cdp_live.py /tests/test_borrow_running.py /tests/test_control_tabs_live.py \
  /tests/test_bit_storage_live.py /tests/test_bit_rpa_live.py \
  /tests/test_window_layout_linux.py /tests/test_startup_window.py /tests/test_resources.py | tee "$report/tests.log"

# One offline form and one short-lived tab. Never open more than two pages.
run_check -e PYTHONPATH=/app --entrypoint xvfb-run "$image" -a python -m tools.page_lifetime \
  | tee "$report/page-lifetime.json"

variant=--executable
if [[ "${BB_IMAGE_EXPERIMENT:-false}" == true ]]; then
  variant=--patched
  run_check -e BB_TEST_NATIVE_IMAGES=1 "$image" /tests/test_candidate_images.py -rA --show-capture=no \
    | tee "$report/driver-images.log"
fi
run_check --entrypoint python "$image" /experiments/smoke_image_limit.py \
  "$variant" "${BB_CHROME:?}" | tee "$report/image-limit.log"
if [[ "${BB_MEASURE:-false}" != true ]]; then
  exit 0
fi
run_check -e PYTHONPATH=/app --entrypoint python "$image" /experiments/measure_images.py \
  "$variant" "$BB_CHROME" --rounds 6 | tee "$report/images.jsonl"
run_check --entrypoint python "$image" -m tools.benchmark \
  --counts 1 4 8 --rounds 3 --seconds 5 | tee "$report/benchmark.jsonl"
python3 - "$report/benchmark.jsonl" <<'PY'
import json
import os
import sys
from pathlib import Path

rows = [json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()]
if len(rows) != 9 or any(r["chromium"] != os.environ["BB_EXPECTED_VERSION"] or r["failures"] for r in rows):
    raise SystemExit("Package version or benchmark run mismatch")
PY
