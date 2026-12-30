# SPDX-License-Identifier: GPL-3.0-only
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from parts import LIMIT, MB, PARTS, allocation, configure, seal, verify

GRAPH = "f" * 64


class CachePartsTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.base = Path(self.root.name).resolve()
        env = patch.dict(
            os.environ, {"GITHUB_SHA": "source", "CCACHE_COMPILERCHECK": "string:clang"}
        )
        env.start()
        self.addCleanup(env.stop)

    def create(self, name):
        paths = configure(self.base, GRAPH, name)
        data = self.base / name / "data"
        (data / "bucket").mkdir()
        (data / "bucket" / "value").write_bytes(name.encode())
        with patch("parts.emit") as emit:
            seal(self.base, GRAPH, name, 8000 if name == "common" else 900)
        if name == "common":
            emit.assert_any_call("leaf_mb", 999)
        return paths

    def test_partitioned_writers_and_read_only_link(self):
        for i, name in enumerate(PARTS):
            urls = self.create(name).split()
            if i:
                self.assertEqual(
                    urls[0], (self.base / "common" / "data").as_uri() + "|read-only"
                )
            self.assertEqual(urls[-1], (self.base / name / "data").as_uri())
        linked = configure(self.base, GRAPH, "link").split()
        self.assertEqual(len(set(linked)), 9)
        self.assertTrue(all(url.endswith("|read-only") for url in linked))

    def test_reject_missing_and_corrupt_cache(self):
        self.create("common")
        with self.assertRaises(FileNotFoundError):
            configure(self.base, GRAPH, "link")
        (self.base / "common" / "data" / "bucket" / "value").write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "verification failed"):
            configure(self.base, GRAPH, "part-1")

    def test_prevent_cross_build_reuse(self):
        self.create("common")
        with self.assertRaises(ValueError):
            verify(self.base, "1" * 64, "common")
        for key in ("GITHUB_SHA", "CCACHE_COMPILERCHECK"):
            with (
                patch.dict(os.environ, {key: "different"}),
                self.assertRaises(ValueError),
            ):
                verify(self.base, GRAPH, "common")

    def test_reject_empty_caches_symlinks_and_unsafe_names(self):
        with self.assertRaises(ValueError):
            configure(self.base, GRAPH, "../outside")
        configure(self.base, GRAPH, "common")
        with self.assertRaises(ValueError):
            seal(self.base, GRAPH, "common", 8000)
        (self.base / "common" / "data" / "pointer").symlink_to(self.base)
        with self.assertRaises(ValueError):
            seal(self.base, GRAPH, "common", 8000)

    def test_budget(self):
        self.assertEqual(allocation(1, 100 * MB), LIMIT - 100)
        self.assertEqual(allocation(120 * MB + 1, 100 * MB), LIMIT - 121)
        for invalid in (-1, 2501 * MB):
            with self.assertRaises(ValueError):
                allocation(invalid, 1)

    def test_never_publish_an_oversize_part(self):
        self.create("common")
        configure(self.base, GRAPH, "part-0")
        data = self.base / "part-0" / "data" / "result"
        data.write_bytes(b"r" * (MB + 1))
        with patch("parts.subprocess.run") as run, self.assertRaises(ValueError):
            seal(self.base, GRAPH, "part-0", 1)
        run.assert_called_once()
        self.assertFalse((self.base / "part-0" / "index.json").exists())


if __name__ == "__main__":
    unittest.main()
