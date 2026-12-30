# SPDX-License-Identifier: GPL-3.0-only
"""Only a verified common cache may cross partition boundaries."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from parts import configure, seal, seed, seed_identity, verify

REPO = "example/project"
PREVIOUS = "a" * 40
CURRENT = "b" * 40
RUN = {
    "id": 123,
    "run_attempt": 1,
    "head_sha": PREVIOUS,
    "head_repository": {"full_name": REPO},
    "head_branch": "main",
    "event": "workflow_dispatch",
    "status": "completed",
    "path": ".github/workflows/chromium-parts.yml",
}


class SeedTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.path = Path(self.root.name)
        self.base = self.path / "bb-parts"
        env = patch.dict(
            os.environ,
            {
                "GITHUB_REPOSITORY": REPO,
                "GITHUB_SHA": CURRENT,
                "RUNNER_TEMP": str(self.path),
                "BB_BUILD_ROOT": str(self.path / "chromium"),
                "BB_SEED_REVISION": "",
                "CCACHE_COMPILERCHECK": "string:clang",
            },
        )
        env.start()
        self.addCleanup(env.stop)

    def test_allow_only_completed_matching_manual_runs(self):
        self.assertEqual(
            seed_identity(RUN, "123", REPO), (PREVIOUS, "bb-linux-v1-123-1")
        )
        for change in (
            {"head_branch": "test"},
            {"event": "pull_request"},
            {"id": 1234},
            {"head_repository": None},
            {"head_repository": {"full_name": "someone/fork"}},
            {"head_sha": "HEAD"},
            {"path": "other.yml"},
            {"status": "in_progress"},
            {"run_attempt": 0},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                seed_identity({**RUN, **change}, "123", REPO)
        for invalid in ("-1", "12 3", "0", "../123"):
            with self.assertRaises(ValueError):
                seed(invalid, set())

    def test_missing_key_or_different_build_stops_before_download(self):
        with (
            patch("parts.subprocess.check_output", return_value=json.dumps(RUN)),
            patch("parts.subprocess.run") as run,
        ):
            with self.assertRaisesRegex(ValueError, "unavailable"):
                seed("123", set())
            run.assert_not_called()
            run.side_effect = [None, subprocess.CalledProcessError(1, "git diff")]
            with self.assertRaises(subprocess.CalledProcessError):
                seed("123", {"bb-linux-v1-123-1-common"})
            self.assertEqual(
                run.call_args_list[0].args[0][:3],
                ["git", "merge-base", "--is-ancestor"],
            )
            self.assertIn("core/patches", run.call_args_list[1].args[0])
            self.assertEqual(run.call_count, 2)

    def prepare(self):
        graph = "a" * 64
        with patch.dict(os.environ, GITHUB_SHA=PREVIOUS), patch("parts.emit"):
            configure(self.base, graph, "common")
            (self.base / "common/data/key").write_bytes(b"object")
            seal(self.base, graph, "common", 100)
        report = self.path / "chromium/report"
        old = self.path / "bb-seed/chromium/report"
        for root in (report, old):
            root.mkdir(parents=True)
            (root / "args.gn").write_text("is_debug=false\n")
            (root / "objects.sha256").write_text("b" * 64 + "\n")
        (old / "partition.sha256").write_text(graph + "\n")
        manifest = self.path / "bb-seed/bb-parts/common/index.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_bytes((self.base / "common/index.json").read_bytes())
        os.environ["BB_SEED_REVISION"] = PREVIOUS

    def test_reseal_after_new_partition(self):
        self.prepare()
        graph = "c" * 64
        location = configure(self.base, graph, "common")
        self.assertNotIn("read-only", location)
        (self.base / "common/data/other").write_bytes(b"second")
        with patch("parts.emit"):
            seal(self.base, graph, "common", 100)
        self.assertIn("read-only", verify(self.base, graph, "common"))
        self.assertEqual(
            json.loads((self.base / "common/index.json").read_text())["revision"],
            CURRENT,
        )

    def test_disallow_modified_data_or_identity(self):
        self.prepare()
        for path in (
            "bb-parts/common/data/key",
            "bb-seed/bb-parts/common/index.json",
            "chromium/report/objects.sha256",
            "chromium/report/args.gn",
            "bb-seed/chromium/report/partition.sha256",
        ):
            target = self.path / path
            data = target.read_bytes()
            target.write_bytes(data + b"changed")
            with self.subTest(file=path), self.assertRaises(ValueError):
                configure(self.base, "d" * 64, "common")
            target.write_bytes(data)
        with (
            patch.dict(os.environ, CCACHE_COMPILERCHECK="string:different"),
            self.assertRaises(ValueError),
        ):
            configure(self.base, "d" * 64, "common")
