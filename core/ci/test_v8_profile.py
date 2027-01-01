# SPDX-License-Identifier: GPL-3.0-only
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import v8_profile


class V8ProfileTest(unittest.TestCase):
    def test_version_and_content_bound_to_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "tools/builtins-pgo/profiles/x64.profile"
            with (
                patch("subprocess.check_output", return_value="other"),
                self.assertRaises(ValueError),
            ):
                v8_profile.prepare(root)
            self.assertFalse(target.exists())

            def fetch(args, check):
                self.assertTrue(check)
                self.assertEqual(args[-1], v8_profile.URL)
                Path(args[-2]).write_bytes(b"test")

            with (
                patch("subprocess.check_output", return_value=v8_profile.REVISION),
                patch("subprocess.run", side_effect=fetch),
            ):
                with patch.object(
                    v8_profile, "SHA256", hashlib.sha256(b"test").hexdigest()
                ):
                    v8_profile.prepare(root)
                self.assertEqual(target.read_bytes(), b"test")
                target.write_bytes(b"keep")
                with self.assertRaisesRegex(ValueError, "checksum"):
                    v8_profile.prepare(root)
                self.assertEqual(target.read_bytes(), b"keep")
