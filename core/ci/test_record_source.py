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


@unittest.skipUnless(shutil.which("sha256sum"), "Requires sha256sum")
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
        self.patch.write_text("patch")
        credits = self.root / "src/tools/licenses/licenses.py"
        credits.parent.mkdir(parents=True)
        credits.write_text(
            "import sys\nfrom pathlib import Path\nPath(sys.argv[-1]).write_text('notices')\n"
        )
        git = self.root / "git"
        git.write_text(
            '#!/bin/sh\nif [ "$1" = archive ]; then echo zip > "$5"; else echo rev; fi\n'
        )
        git.chmod(0o755)

    def record(self):
        subprocess.run(
            ["bash", SCRIPT],
            cwd=self.root,
            env={
                "BB_BUILD_ROOT": str(self.root),
                "PATH": f"{self.root}:{os.environ['PATH']}",
            },
            check=True,
            capture_output=True,
        )
        return (self.source / "revisions.txt").read_text().splitlines()

    def test_rolled_back_probe_is_not_an_applied_patch(self):
        (self.root / "report/experiment.sha256").write_text(
            "a" * 64 + "  out/BB/obj/resource_loader.o\n"
        )
        self.assertIn("ImageResponseLimit: not included", self.record())
        self.assertFalse((self.source / PATCH).exists())

    def test_applied_patch_matches_marker(self):
        digest = hashlib.sha256(self.patch.read_bytes()).hexdigest()
        self.marker.write_text(f"{digest}  {PATCH}\n")
        self.assertIn(
            "ImageResponseLimit: included, disabled by default", self.record()
        )
        self.assertEqual((self.source / PATCH).read_bytes(), self.patch.read_bytes())

    def test_wrong_patch_digest_stops_packaging(self):
        self.marker.write_text("0" * 64 + f"  {PATCH}\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self.record()
        self.assertFalse((self.source / "SHA256SUMS").exists())

    def test_marker_for_another_valid_file_stops_packaging(self):
        digest = hashlib.sha256((self.root / "src/LICENSE").read_bytes()).hexdigest()
        self.marker.write_text(f"{digest}  LICENSE.chromium\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self.record()
