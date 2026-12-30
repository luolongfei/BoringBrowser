# SPDX-License-Identifier: GPL-3.0-only
"""Check source packaging after a rolled-back probe or a patched link."""

import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("record_source.sh").resolve()
PATCH = "0002-image-response-limit.patch"
STOCK = "top\nbefore\nstock\nafter\nend\n"
PATCHED = STOCK.replace("stock", "limited")


@unittest.skipUnless(
    shutil.which("sha256sum") and shutil.which("git"), "Requires sha256sum and Git"
)
class RecordSourceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "packages/source"
        self.marker = self.root / "report/image-limit-applied.sha256"
        for name in ("LICENSE", "core/revisions.env", "src/LICENSE", "report/args.gn"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture")
        self.patch = self.root / "core/experiments" / PATCH
        self.patch.parent.mkdir()
        self.patch.write_text(
            "--- a/fixture.cc\n+++ b/fixture.cc\n@@ -2,3 +2,3 @@\n"
            " before\n-stock\n+limited\n after\n"
        )
        self.target = self.root / "src/fixture.cc"
        self.target.write_text(STOCK)
        credits = self.root / "src/tools/licenses/licenses.py"
        credits.parent.mkdir(parents=True)
        credits.write_text(
            "import sys\nfrom pathlib import Path\nPath(sys.argv[-1]).write_text('notices')\n"
        )
        git = self.root / "git"
        # Run real, read-only apply checks on the miniature source tree.
        git.write_text(
            '#!/bin/sh\nif [ "$3" = apply ]; then exec "$REAL_GIT" "$@"; fi\n'
            'repo=project\nif [ "$1" = -C ]; then repo=${2##*/}; shift 2; fi\n'
            'if [ "$1" = archive ]; then echo zip > "$5"\n'
            'elif [ "$repo" = "$BAD_REPO" ]; then exit 1\n'
            "else echo rev; fi\n"
        )
        git.chmod(0o755)

    def record(self, bad_repo=""):
        subprocess.run(
            ["bash", SCRIPT],
            cwd=self.root,
            env={
                "BB_BUILD_ROOT": str(self.root),
                "PATH": f"{self.root}:{os.environ['PATH']}",
                "REAL_GIT": shutil.which("git"),
                "BAD_REPO": bad_repo,
            },
            check=True,
            capture_output=True,
        )
        return (self.source / "revisions.txt").read_text().splitlines()

    def test_unreadable_revision_stops_packaging(self):
        for repo in ("project", "src", "depot_tools"):
            with self.subTest(repo=repo):
                with self.assertRaises(subprocess.CalledProcessError):
                    self.record(bad_repo=repo)
                self.assertFalse(self.source.exists())

    def test_rolled_back_probe_is_not_an_applied_patch(self):
        (self.root / "report/experiment.sha256").write_text(
            "a" * 64 + "  out/BB/obj/resource_loader.o\n"
        )
        self.assertIn("ImageResponseLimit: not included", self.record())
        self.assertFalse((self.source / PATCH).exists())

    def mark(self):
        digest = hashlib.sha256(self.patch.read_bytes()).hexdigest()
        self.marker.write_text(f"{digest}  {PATCH}\n")

    def test_applied_patch_matches_marker(self):
        self.target.write_text(PATCHED)
        self.mark()
        self.assertIn(
            "ImageResponseLimit: included, disabled by default", self.record()
        )
        self.assertEqual((self.source / PATCH).read_bytes(), self.patch.read_bytes())
        self.assertEqual(self.target.read_text(), PATCHED)

    def test_inconsistent_or_ambiguous_source_cannot_be_advertised(self):
        for source, marked in (
            (STOCK, True),
            (PATCHED, False),
            ("partial\n", False),
            ("partial\n", True),
            (STOCK + PATCHED, False),
            (STOCK + PATCHED, True),
        ):
            with self.subTest(source=source, marked=marked):
                self.target.write_text(source)
                self.marker.unlink(missing_ok=True)
                if marked:
                    self.mark()
                with self.assertRaises(subprocess.CalledProcessError):
                    self.record()
                self.assertFalse(self.source.exists())
                self.assertEqual(self.target.read_text(), source)

    def test_wrong_patch_digest_stops_packaging(self):
        self.target.write_text(PATCHED)
        self.marker.write_text("0" * 64 + f"  {PATCH}\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self.record()
        self.assertFalse(self.source.exists())

    def test_marker_for_another_valid_file_stops_packaging(self):
        self.target.write_text(PATCHED)
        digest = hashlib.sha256((self.root / "src/LICENSE").read_bytes()).hexdigest()
        self.marker.write_text(f"{digest}  LICENSE.chromium\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self.record()
        self.assertFalse(self.source.exists())

    def test_cannot_mix_previous_source_bundle_with_new_metadata(self):
        self.source.mkdir(parents=True)
        previous = self.source / PATCH
        previous.write_text("previous build")
        with self.assertRaises(subprocess.CalledProcessError):
            self.record()
        self.assertEqual(previous.read_text(), "previous build")
        self.assertFalse((self.source / "revisions.txt").exists())
