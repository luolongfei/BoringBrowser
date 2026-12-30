# SPDX-License-Identifier: GPL-3.0-only
"""Only a verified common cache may cross partition boundaries."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from parts import configure, quota, seal, seed, seed_identity, verify

REPO = "example/project"
PREVIOUS = "a" * 40
CURRENT = "b" * 40
RUN = {
    "id": 123,
    "run_attempt": 1,
    "head_sha": PREVIOUS,
    "head_repository": {"full_name": REPO, "id": 42},
    "head_branch": "main",
    "event": "workflow_dispatch",
    "status": "completed",
    "path": ".github/workflows/chromium-parts.yml",
}
KEY = "bb-linux-v1-123-1-common"
REPORT = dict(
    name="chromium-report-common",
    expired=False,
    workflow_run=dict(
        id=123,
        head_branch="main",
        head_sha=PREVIOUS,
        repository_id=42,
        head_repository_id=42,
    ),
)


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

    def quota_with(self, keys, reports):
        caches = [
            {"ref": "refs/heads/main", "key": key, "size_in_bytes": 20} for key in keys
        ]
        caches.append({"ref": "refs/heads/dev", "key": KEY, "size_in_bytes": 20})
        responses = [
            {"active_caches_size_in_bytes": 40},
            [{"actions_caches": caches}],
            {**RUN, "run_attempt": 2},
            [{"artifacts": reports[:1]}, {"artifacts": reports[1:]}],
        ]
        with (
            patch.dict(
                os.environ,
                BB_SEED_RUN="123",
                GITHUB_RUN_ID="456",
                GITHUB_RUN_ATTEMPT="1",
            ),
            patch(
                "parts.subprocess.check_output", side_effect=map(json.dumps, responses)
            ) as api,
            patch("parts.subprocess.run") as run,
            patch("parts.emit") as emit,
        ):
            try:
                quota()
            except ValueError:
                self.assertTrue(all(c.args[0][0] == "git" for c in run.call_args_list))
                raise
            self.assertIn("runs/123/artifacts?", api.call_args.args[0][-1])
            self.assertEqual(
                run.call_args.args[0][:4], ["gh", "run", "download", "123"]
            )
            emit.assert_any_call("seed_revision", PREVIOUS)
            emit.assert_any_call("prefix", "bb-linux-v1-456-1")
            return emit

    def test_reuse_unique_common_after_downstream_retry(self):
        for attempt in (1, 2):
            with self.subTest(attempt=attempt):
                prefix = f"bb-linux-v1-123-{attempt}"
                emit = self.quota_with(
                    [prefix + "-common"], [{"name": "other"}, REPORT]
                )
                emit.assert_any_call("seed_prefix", prefix)

    def test_keys_must_identify_one_real_attempt_of_this_run(self):
        for keys in (
            [],
            ["bb-linux-v1-123-0-common", "bb-linux-v1-123-3-common"],
            ["bb-linux-v1-123-01-common", "bb-linux-v1-1234-1-common", KEY + "-other"],
            [KEY, KEY],
            [KEY, "bb-linux-v1-123-2-common"],
        ):
            with self.subTest(keys=keys), self.assertRaises(ValueError):
                self.quota_with(keys, [REPORT])

    def test_missing_duplicate_expired_or_foreign_report_stops_before_download(self):
        def changed(**fields):
            return dict(REPORT, workflow_run={**REPORT["workflow_run"], **fields})

        for reports in (
            [],
            [REPORT, REPORT],
            [dict(REPORT, expired=True)],
            [dict(REPORT, workflow_run=None)],
            [changed(id=124)],
            [changed(head_branch="dev")],
            [changed(head_sha=CURRENT)],
            [changed(head_repository_id=41)],
            [changed(head_repository_id=41, repository_id=41)],
        ):
            with self.subTest(reports=reports), self.assertRaises(ValueError):
                self.quota_with([KEY], reports)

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
