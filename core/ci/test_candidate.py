# SPDX-License-Identifier: GPL-3.0-only
import hashlib
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from candidate import browser, check_archive


def elf(kind=3, machine=62, entry=0x405000):
    return struct.pack("<16sHHIQ32x", b"\x7fELF\x02\x01\x01", kind, machine, 1, entry)


class CandidateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_executable_not_wrapper_or_symlink(self):
        wrapper = self.root / "chromium-browser"
        wrapper.write_text("#!/bin/sh")
        wrapper.chmod(0o755)
        binary = self.root / "opt/chromium.org/chromium/chrome"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(elf())
        binary.chmod(0o755)
        (self.root / "chromium").symlink_to(binary)
        self.assertEqual(browser(self.root), "opt/chromium.org/chromium/chrome")
        binary.chmod(0o644)
        with self.assertRaises(ValueError):
            browser(self.root)

    def test_incomplete_wrong_architecture_and_non_executables(self):
        binary = self.root / "chrome"
        for data in (elf()[:20], elf(machine=183), elf(kind=1), elf(entry=0)):
            binary.write_bytes(data)
            binary.chmod(0o755)
            with self.subTest(data=data), self.assertRaises(ValueError):
                browser(self.root)
        binary.write_bytes(elf(kind=2))
        self.assertEqual(browser(self.root), "chrome")

    def test_wrong_package_stops_before_inspection(self):
        (self.root / "unrelated-stable_159.0.8154.112-1_amd64.deb").touch()
        with self.assertRaisesRegex(ValueError, "Unexpected stable Debian package"):
            check_archive(self.root)

    def test_exact_manifest_and_metadata(self):
        p = self.root / "chromium-browser-stable_159.0.8154.112-1_amd64.deb"
        p.write_bytes(b"fixture")
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        (self.root / "SHA256SUMS").write_text(f"{digest}  ./{p.name}\n")
        with patch(
            "candidate.subprocess.check_output",
            side_effect=["chromium-browser-stable", "amd64", "159.0.8154.112-1"],
        ):
            self.assertEqual(check_archive(self.root), (p, "159.0.8154.112", digest))
        with (
            patch("candidate.subprocess.check_output", return_value="other"),
            self.assertRaises(ValueError),
        ):
            check_archive(self.root)
        p.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "checksum"):
            check_archive(self.root)
