# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the actual warm-up branch without a compiler or a live cache."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from warm_report import cache_stats

SCRIPT = Path(__file__).with_name("shards.sh").resolve()
LIMIT = 292 * 60


class WarmReportTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.report = self.root / "report"
        self.report.mkdir()
        (self.report / "targets.txt").write_text("obj/private-1.o\nobj/private-2.o\n")
        self.objects = self.root / "src/out/BB/obj"
        self.objects.mkdir(parents=True)
        self.summary = self.root / "summary"
        self.summary.write_text("Earlier step\n")
        # Replace Bash's clock and advance it in the same shell as the build.
        self.clock = self.root / "clock.sh"
        self.clock.write_text(
            """unset SECONDS
SECONDS=0
timeout() {
  test "$1 $2 $3 $4" = "--signal=INT --kill-after=90s ${EXPECTED_LIMIT}s autoninja" || return 42
  SECONDS=$FAKE_ELAPSED
  return "$FAKE_STATUS"
}
"""
        )
        self.stub(
            "ccache",
            """case "$1" in
  --zero-stats) exit 0 ;;
  --show-stats) echo "$CCACHE_DIR" ;;
  --print-stats)
    printf 'direct_cache_hit\\t18\\npreprocessed_cache_hit\\t0\\ncache_miss\\t3\\n'
    printf 'direct_cache_miss\\t63\\nremote_storage_hit\\t99\\n'
    exit "$FAKE_STATS" ;;
  *) exit 2 ;;
esac""",
        )

    def stub(self, name, source):
        script = self.root / name
        script.write_text("#!/bin/sh\n" + source + "\n")
        script.chmod(0o700)

    def warm(self, code, count, *, expected=0, stats=0, elapsed=0):
        for i in range(1, count + 1):
            (self.objects / f"private-{i}.o").touch()
        result = subprocess.run(
            ["bash", str(SCRIPT), "warm"],
            env=dict(
                os.environ,
                PATH=f"{self.root}{os.pathsep}{os.environ['PATH']}",
                CCACHE_REMOTE_ONLY="1",
                CCACHE_REMOTE_STORAGE="synthetic-backend",
                CCACHE_DIR=str(self.root / "cache"),
                CCACHE_TEMPDIR=str(self.root / "tmp"),
                BB_BUILD_ROOT=str(self.root),
                BB_PART="part-3",
                BASH_ENV=str(self.clock),
                GITHUB_STEP_SUMMARY=str(self.summary),
                EXPECTED_LIMIT=str(LIMIT),
                FAKE_ELAPSED=str(elapsed),
                FAKE_STATUS=str(code),
                FAKE_STATS=str(stats),
            ),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, expected, result.stderr)
        self.assertEqual((self.report / "warm-status").read_text().strip(), str(code))
        raw = (self.report / "warm.json").read_text()
        summary = self.summary.read_text()
        for private in (str(self.root), "private-", "synthetic-backend", "autoninja"):
            self.assertNotIn(private, raw + summary)
        data = json.loads(raw)
        self.assertEqual(data["part"], "part-3")
        self.assertEqual(data["build_exit_code"], code)
        self.assertEqual((data["built"], data["selected"]), (count, 2))
        self.assertEqual(data["elapsed_seconds"], elapsed)
        self.assertTrue(summary.startswith("Earlier step\n"))
        self.assertIn(f"{count}/2 selected objects", summary)
        return data, summary

    def test_complete_counts_selected_files_and_all_cache_calls_separately(self):
        data, summary = self.warm(0, 2)
        self.assertEqual(data["status"], "complete")
        self.assertEqual(
            data["ccache"],
            {"direct_cache_hit": 18, "preprocessed_cache_hit": 0, "cache_miss": 3},
        )
        self.assertIn("18 direct hits · 0 preprocessed hits · 3 misses", summary)

    def test_partial_timeout_keeps_cache_even_without_optional_stats(self):
        data, summary = self.warm(124, 1, stats=1, elapsed=LIMIT)
        self.assertEqual(data["status"], "time_limit")
        self.assertEqual(list(data["ccache"].values()), [None, None, None])
        self.assertIn("time limit", summary)
        self.assertIn("n/a direct hits", summary)

    def test_inner_exit_124_before_deadline_is_a_failure(self):
        data, summary = self.warm(124, 1, elapsed=LIMIT - 1, expected=124)
        self.assertEqual(data["status"], "failed")
        self.assertIn("failed (exit 124)", summary)

    def test_empty_timeout_and_incomplete_success_still_fail(self):
        for code, count in ((124, 0), (0, 1)):
            data, _ = self.warm(code, count, expected=1, elapsed=LIMIT + 1)
            self.assertEqual(data["status"], "invalid_count")

    def test_hard_failure_keeps_exit_code_even_if_all_files_exist(self):
        for code in (1, 137):
            data, _ = self.warm(code, 2, expected=code, elapsed=LIMIT + 90)
            self.assertEqual(data["status"], "failed")

    def test_missing_and_invalid_optional_counters_are_unknown(self):
        path = self.report / "stats.tsv"
        self.assertEqual(list(cache_stats(path).values()), [None, None, None])
        path.write_bytes(
            b"direct_cache_hit\t-1\npreprocessed_cache_hit\t4\ncache_miss\t\xff\n"
        )
        self.assertEqual(list(cache_stats(path).values()), [None, 4, None])


if __name__ == "__main__":
    unittest.main()
