# SPDX-License-Identifier: GPL-3.0-only
"""Shipping checks use synthetic assets and never contact a registry."""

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

import release

REPO = "example/browser"
HEAD = "c" * 40
ARCHIVE = "chromium-linux-amd64-159.0.8154.112.tar.xz"
TAG = "v0.3.14"


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp)
        self.record = {
            "tag_name": TAG,
            "draft": False,
            "prerelease": True,
            "assets": [{"name": ARCHIVE}, {"name": release.SOURCE}],
        }

    def test_version_agreement(self):
        (self.root / "pyproject.toml").write_text('[project]\nversion = "0.3.14"')
        lock = self.root / "uv.lock"
        lock.write_text('[[package]]\nname = "boringbrowser"\nversion = "0.3.14"')
        for directory in ["frontend", "sdk/node"]:
            path = self.root / directory
            path.mkdir(parents=True)
            data = {"version": "0.3.14"}
            (path / "package.json").write_text(json.dumps(data))
            (path / "package-lock.json").write_text(
                json.dumps(dict(data, packages={"": data}))
            )
        self.assertEqual(release.version(self.root), "0.3.14")
        (path / "package.json").write_text('{"version":"0.3.13"}')
        with self.assertRaisesRegex(ValueError, "sdk/node"):
            release.version(self.root)
        lock.write_text("")
        with self.assertRaisesRegex(ValueError, "uv.lock"):
            release.version(self.root)

    @patch("release.version", return_value="0.3.14")
    @patch("release.subprocess.run")
    def test_wrong_tag_or_existing_release(self, run, version):
        with patch.dict(os.environ, GITHUB_REF="refs/tags/v0.3.13"):
            with self.assertRaisesRegex(ValueError, "v0.3.14"):
                release.plan(REPO)
            run.assert_not_called()
        with patch.dict(os.environ, GITHUB_REF="refs/tags/" + TAG):
            with patch("release.api", return_value=[self.record]):
                with self.assertRaisesRegex(ValueError, "exists"):
                    release.plan(REPO)

    @patch("release.api", return_value={"workflow_runs": []})
    @patch("release.subprocess.check_output", return_value=HEAD)
    @patch("release.compatible", return_value=True)
    def test_prefer_matching_published_preview(self, matches, git, api):
        self.assertEqual(release.choose(REPO, [self.record]), TAG)
        api.assert_not_called()
        matches.return_value = False
        self.assertEqual(release.choose(REPO, [self.record]), "build")
        matches.return_value = True
        for change in (dict(draft=True), dict(assets=[]), dict(tag_name="v0.3.14-dev")):
            self.assertEqual(
                release.choose(REPO, [dict(self.record, **change)]), "build"
            )

    @patch("release.parts.trusted_revision")
    @patch("release.subprocess.run")
    def test_patch_change_requires_build_and_git_errors_stop(self, run, trusted):
        run.side_effect = subprocess.CalledProcessError(1, "git")
        self.assertFalse(release.compatible(HEAD))
        trusted.assert_called_once_with(HEAD)
        self.assertIn(release.PATCH, run.call_args.args[0])
        run.side_effect = subprocess.CalledProcessError(128, "git")
        with self.assertRaises(subprocess.CalledProcessError):
            release.compatible(HEAD)

    @patch("release.compatible", return_value=True)
    @patch("release.api")
    @patch("release.fetch_run")
    def test_first_release_checks_original_build_and_expiry(self, fetch, api, matches):
        run = dict(
            id=42,
            head_repository=dict(full_name=REPO),
            head_sha=HEAD,
            head_branch="main",
            conclusion="success",
            event="workflow_dispatch",
            path=".github/workflows/chromium-verify.yml",
        )
        artifacts = [
            dict(name=n, expired=False) for n in (release.PORTABLE, release.TESTS)
        ]

        def report(repo, number, name, dest):
            path = dest / "candidate-report"
            path.mkdir()
            (path / "engine.json").write_text('{"image_limit_marker":true}')
            (path / "origin.txt").write_text(f"build_revision={'d' * 40}\n")

        fetch.side_effect = report
        api.side_effect = lambda url: (
            {"artifacts": artifacts}
            if url.endswith("/artifacts")
            else {"workflow_runs": [run]}
        )
        self.assertEqual(release.choose(REPO, []), "42")
        matches.assert_called_with("d" * 40, packaged=False)
        matches.side_effect = [True, False]
        self.assertEqual(release.choose(REPO, []), "build")
        matches.side_effect = None
        artifacts[0]["expired"] = True
        self.assertEqual(release.choose(REPO, []), "build")
        artifacts[0]["expired"] = False
        run["head_repository"]["full_name"] = "other/fork"
        self.assertEqual(release.choose(REPO, []), "build")
        self.assertEqual(fetch.call_count, 2)

    @patch("release.subprocess.run")
    @patch("release.api")
    def test_published_download_checks_digests_and_member_names(self, api, run):
        data = io.BytesIO()
        with ZipFile(data, "w") as z:
            z.writestr("source/file", b"source")
            z.writestr("source/../other", b"no")
            z.writestr("candidate-report/tests.log", b"previous results")
        files = [b"browser", data.getvalue()]
        for i, item in enumerate(self.record["assets"]):
            item.update(id=i, digest="sha256:" + hashlib.sha256(files[i]).hexdigest())
        api.return_value = self.record

        def send(command, check, stdout):
            stdout.write(files[int(command[-1].split("/")[-1])])

        run.side_effect = send
        release.fetch_release(REPO, TAG, self.root)
        self.assertEqual((self.root / "source/file").read_bytes(), b"source")
        self.assertFalse((self.root / "other").exists())
        self.assertFalse((self.root / "candidate-report").exists())
        files[0] = b"changed"
        (self.root / "second").mkdir()
        with self.assertRaisesRegex(ValueError, "digest"):
            release.fetch_release(REPO, TAG, self.root / "second")

    def test_archive_must_match_test_report_before_extraction(self):
        path = self.root / ARCHIVE
        path.write_bytes(b"browser")
        (self.root / "SHA256SUMS").write_text(f"{release.digest(path)}  ./{ARCHIVE}\n")
        (self.root / "candidate.txt").write_text("archive=old\n")
        with self.assertRaisesRegex(ValueError, "tested"):
            release.checked_archive(self.root)
        path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "checksum"):
            release.checked_archive(self.root)

    def test_release_allowlist_and_source_revision(self):
        app = self.root / "app"
        out = self.root / "out"
        app.mkdir()
        out.mkdir()
        for name in (ARCHIVE, release.SOURCE):
            (out / name).write_bytes(b"test")
        with ZipFile(app / "BoringBrowser-source.zip", "w") as z:
            z.comment = HEAD.encode()
        for name in (
            "boringbrowser-0.3.14-cp312-cp312-linux_x86_64.whl",
            "boringbrowser-sdk-0.3.14.tgz",
            "LICENSE",
            "constraints.txt",
        ):
            (app / name).write_text(name)
        (app / "SHA256SUMS").write_text(
            "".join(f"{release.digest(p)}  {p.name}\n" for p in app.iterdir())
        )
        (app / "unexpected.deb").write_text("private")
        with self.assertRaisesRegex(ValueError, "commit"):
            release.assemble(app, out, "0.3.14", "d" * 40)
        release.assemble(app, out, "0.3.14", HEAD)
        self.assertFalse((out / "unexpected.deb").exists())
        self.assertEqual(len((out / "SHA256SUMS").read_text().splitlines()), 7)
        (app / "constraints.txt").write_text("tampered")
        with self.assertRaisesRegex(ValueError, "manifest"):
            release.assemble(app, out, "0.3.14", HEAD)
