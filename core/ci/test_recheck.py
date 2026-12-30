# SPDX-License-Identifier: GPL-3.0-only
"""Recheck a synthetic candidate from a completed run with no network or build."""

import hashlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import recheck

REPO = "owner/project"
SHA = "a" * 40
PINS = "CHROMIUM_REV=" + "b" * 40 + "\nDEPOT_TOOLS_REV=" + "c" * 40 + "\n"
API = f"repos/{REPO}/actions"


class RecheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.outputs = self.root / "output"
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "BB_CANDIDATE_RUN": "51",
                    "GITHUB_RUN_ID": "99",
                    "GITHUB_REF": "refs/heads/main",
                    "GITHUB_REPOSITORY": REPO,
                    "GITHUB_SHA": "d" * 40,
                    "RUNNER_TEMP": tmp.name,
                    "GITHUB_OUTPUT": str(self.outputs),
                },
            )
        )
        self.run_info = dict(
            id=51,
            status="completed",
            conclusion="failure",
            path=recheck.PARTS,
            event="workflow_dispatch",
            repository=dict(id=77, full_name=REPO),
            head_repository=dict(id=77, full_name=REPO),
            head_branch="main",
            head_sha=SHA,
        )
        self.record = dict(
            id=123,
            name=recheck.NAME,
            expired=False,
            expires_at="2999-01-01T00:00:00Z",
            workflow_run=dict(
                id=51,
                repository_id=77,
                head_repository_id=77,
                head_sha=SHA,
                head_branch="main",
            ),
        )
        self.records = [self.record]
        self.downloads = 0
        self.enterContext(patch("subprocess.check_output", side_effect=self.respond))
        self.enterContext(patch("subprocess.run", side_effect=self.run_cmd))
        self.fixture()

    def fixture(
        self,
        *,
        native=True,
        note=None,
        revision=SHA,
        source_sha=SHA,
        patch_data=b"patch",
        extra=None,
    ):
        content, data = io.BytesIO(), io.BytesIO()
        with ZipFile(content, "w") as source:
            source.comment = source_sha.encode()
            source.writestr("BoringBrowser/README.md", "fixture")
        mode = note or ("included, disabled by default" if native else "not included")
        with ZipFile(data, "w") as archive:
            archive.writestr("source/", "")
            archive.writestr("source/revisions.env", PINS)
            archive.writestr(
                "source/revisions.txt",
                f"BoringBrowser {revision}\nChromium {'b' * 40}\ndepot_tools {'c' * 40}\nImageResponseLimit: {mode}\n",
            )
            archive.writestr("source/BoringBrowser-source.zip", content.getvalue())
            if native:
                archive.writestr("source/" + recheck.PATCH, patch_data)
            if extra:
                archive.writestr(extra, "bad")
            archive.writestr("test.deb", b"fake payload")
        self.data = data.getvalue()
        self.record["digest"] = "sha256:" + hashlib.sha256(self.data).hexdigest()

    def respond(self, args):
        if args[:2] == ["git", "show"]:
            self.assertIn(
                args[2],
                (
                    f"{SHA}:core/revisions.env",
                    f"{SHA}:core/experiments/{recheck.PATCH}",
                ),
            )
            return PINS.encode() if args[2].endswith(".env") else b"patch"
        if args == ["gh", "api", API + "/runs/51"]:
            return json.dumps(self.run_info)
        self.assertEqual(
            args,
            [
                "gh",
                "api",
                "--paginate",
                "--slurp",
                API + "/runs/51/artifacts?per_page=100",
            ],
        )
        return json.dumps(
            [{"artifacts": [{"name": "other"}]}, {"artifacts": self.records}]
        )

    def run_cmd(self, args, check, stdout=None):
        self.assertTrue(check)
        if args[0] == "git":
            self.assertEqual(args, ["git", "merge-base", "--is-ancestor", SHA, "HEAD"])
        else:
            self.assertEqual(args, ["gh", "api", API + "/artifacts/123/zip"])
            self.downloads += 1
            stdout.write(self.data)

    def test_prior_experiment_cannot_be_skipped(self):
        recheck.main()
        self.assertEqual(self.downloads, 1)
        self.assertEqual(
            self.outputs.read_text(), f"revision={SHA}\nimage_limit=true\n"
        )
        info = (self.root / "candidate-report/origin.txt").read_text()
        self.assertIn("build_run=51\nbuild_revision=" + SHA, info)
        self.assertIn("verify_run=99\nverify_revision=" + "d" * 40, info)
        self.assertIn(self.record["digest"], info)

    def test_stock_candidate(self):
        self.run_info["path"] = recheck.BUILD
        self.fixture(native=False)
        recheck.main()
        self.assertIn("image_limit=false\n", self.outputs.read_text())

    def test_wrong_origin_or_ambiguous_artifact_never_downloaded(self):
        for obj, bad in [
            (
                os.environ,
                dict(BB_CANDIDATE_RUN="../51", GITHUB_REF="refs/heads/feature"),
            ),
            (
                self.run_info,
                dict(
                    status="in_progress",
                    path=".github/workflows/ci.yml",
                    event="push",
                    head_branch="branch",
                    head_repository=dict(id=77, full_name="other/project"),
                ),
            ),
            (
                self.record,
                dict(expired=True, expires_at="2000-01-01T00:00:00Z", digest="invalid"),
            ),
            (
                self.record["workflow_run"],
                dict(
                    id=4,
                    head_sha="e" * 40,
                    head_repository_id=23,
                    head_branch="feature",
                ),
            ),
        ]:
            for key, value in bad.items():
                with (
                    self.subTest(key=key),
                    patch.dict(obj, {key: value}),
                    self.assertRaises(ValueError),
                ):
                    recheck.main()
        for self.records in ([], [self.record, self.record]):
            with self.assertRaises(ValueError):
                recheck.main()
        self.assertEqual(self.downloads, 0)

    def test_unrelated_commit_never_downloaded(self):
        with (
            patch(
                "subprocess.run", side_effect=subprocess.CalledProcessError(1, "git")
            ),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            recheck.main()
        self.assertFalse((self.root / "packages").exists())

    def test_digest_and_layout_checked_before_extraction(self):
        self.data += b"extra"
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            recheck.main()
        self.fixture(extra="../escaped")
        with self.assertRaisesRegex(ValueError, "Unsafe candidate"):
            recheck.main()
        self.assertFalse((self.root / "escaped").exists())
        self.assertFalse((self.root / "packages").exists())

    def test_invalid_revision_or_experiment(self):
        for params in [
            dict(revision="0" * 40),
            dict(source_sha="0" * 40),
            dict(note="not included"),
            dict(patch_data=b"changed"),
        ]:
            self.fixture(**params)
            with self.subTest(params=params), self.assertRaises(ValueError):
                recheck.main()
            (self.root / "packages").rename(self.root / str(self.downloads))
        self.assertFalse(self.outputs.exists())
