# SPDX-License-Identifier: GPL-3.0-only
"""The Linux optimizer must fail closed before a bad profile reaches Clang."""

import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]


class ProfileTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        build = self.root / "chrome/build"
        build.mkdir(parents=True)
        self.pin = build / "linux.pgo.txt"
        self.pin.write_text("chrome-linux-12345-abc.profdata\n")
        self.result = build / "pgo_profiles" / self.pin.read_text().strip()
        body = (
            (CORE / "build.sh")
            .read_text()
            .split("profile() {", 1)[1]
            .split("\n}", 1)[0]
        )
        self.script = (
            """set -euo pipefail
curl() {
  while [[ "$1" != --output ]]; do shift; done
  printf %s "$PAYLOAD" > "$2"
}
profile() {"""
            + body
            + "\n}\n"
            + 'profile "$1"'
        )

    def invoke(self, action, payload="example"):
        return subprocess.run(
            ["bash", "-c", self.script, "test", action],
            env=dict(
                os.environ,
                LINUX_PGO_SHA256=hashlib.sha256(b"example").hexdigest(),
                PAYLOAD=payload,
            ),
            cwd=self.root,
            capture_output=True,
        ).returncode

    def test_exact_contents_on_fetch_and_reuse(self):
        self.assertNotEqual(self.invoke("fetch", "corrupt"), 0)
        self.assertFalse(self.result.exists())
        self.assertEqual(self.invoke("fetch"), 0)
        self.assertEqual(self.invoke("check"), 0)
        self.result.write_bytes(b"changed")
        self.assertNotEqual(self.invoke("check"), 0)

    def test_reject_an_unexpected_name(self):
        self.pin.write_text("../other.profdata")
        self.assertNotEqual(self.invoke("fetch"), 0)
