# SPDX-License-Identifier: GPL-3.0-only
"""Catch incomplete experiment patches before the partitioned build fetches Chromium."""

import re
import shlex
import subprocess
import unittest
from pathlib import Path

from recheck import PATCH

CORE = Path(__file__).resolve().parents[1]
EXPERIMENTS = CORE / "experiments"


def probes():
    # Read the existing "probe PATCH TARGET [REPORT]" calls without running Bash.
    script = (CORE / "verify_patch.sh").read_text().replace("\\\n", "")
    for args in re.findall(r"^[ \t]*probe[ \t]+(.+)$", script, re.MULTILINE):
        patch, target, *_ = shlex.split(args, comments=True)
        yield patch, target


class PatchInventoryTest(unittest.TestCase):
    def test_registered_patches(self):
        entries = list(probes())
        names = [name for name, _ in entries]
        self.assertIn(PATCH, names, f"packaging requires {PATCH}")
        self.assertCountEqual(
            names,
            [
                path.relative_to(EXPERIMENTS).as_posix()
                for path in EXPERIMENTS.rglob("*.patch")
                if not path.is_symlink() and path.is_file()
            ],
        )
        for name, target in entries:
            with self.subTest(patch=name):
                # --numstat parses the diff without applying it or reading the target.
                result = subprocess.run(
                    ["git", "apply", "--numstat", "-z", "--", EXPERIMENTS / name],
                    cwd=CORE.parent,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertRegex(result.stdout, rf"\A\d+\t\d+\t{re.escape(target)}\0\Z")
                self.assertFalse(
                    result.stdout.startswith("0\t0\t"), "empty source change"
                )
