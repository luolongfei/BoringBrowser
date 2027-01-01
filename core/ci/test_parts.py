# SPDX-License-Identifier: GPL-3.0-only
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from parts import LIMIT, MB, MIN_BUILD_MB, PARTS, allocation, configure, seal, verify

GRAPH = "f" * 64


class CachePartsTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.base = Path(self.root.name).resolve() / "bb-parts"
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

    def test_read_old_objects_without_changing_current_revision(self):
        previous = "a" * 40
        with patch.dict(os.environ, GITHUB_SHA=previous):
            for name in PARTS:
                self.create(name)
        with patch.dict(os.environ, BB_CACHE_REVISION=previous, BB_LINK_RUN="777"):
            linked = configure(self.base, GRAPH, "link").split()
            self.assertEqual(len(linked), len(PARTS))
            self.assertTrue(all(url.endswith("|read-only") for url in linked))
            self.assertEqual(os.environ["GITHUB_SHA"], "source")
            with self.assertRaises(ValueError):
                configure(self.base, "7" * 64, "link")
            with (
                patch.dict(os.environ, CCACHE_COMPILERCHECK="other"),
                self.assertRaises(ValueError),
            ):
                configure(self.base, GRAPH, "link")
            (self.base / "part-7" / "data" / "bucket" / "value").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "verification failed"):
                configure(self.base, GRAPH, "link")
        with self.assertRaisesRegex(ValueError, "verification failed"):
            configure(self.base, GRAPH, "link")

    def test_reject_incomplete_link_parameters(self):
        for revision, run in [("a" * 40, ""), ("", "123"), ("../invalid", "222")]:
            with (
                self.subTest(revision=revision, run=run),
                patch.dict(os.environ, BB_CACHE_REVISION=revision, BB_LINK_RUN=run),
                self.assertRaisesRegex(ValueError, "replay metadata"),
            ):
                configure(self.base, GRAPH, "link")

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
        self.assertEqual(allocation(4_286_740_952, 0), 4713)
        ceiling = (LIMIT - MIN_BUILD_MB) * MB
        self.assertEqual(allocation(0, ceiling), MIN_BUILD_MB)
        with self.assertRaises(ValueError):
            allocation(0, ceiling + 1)
        for invalid in (-1, ceiling + 1):
            with self.assertRaises(ValueError):
                allocation(invalid, 1)

    def test_never_publish_an_oversize_part(self):
        self.create("common")
        configure(self.base, GRAPH, "part-0")
        data = self.base / "part-0" / "data" / "result"
        data.write_bytes(b"r" * (MB + 1))
        with self.assertRaises(ValueError):
            seal(self.base, GRAPH, "part-0", 1)
        self.assertFalse((self.base / "part-0" / "index.json").exists())
        self.assertTrue(data.is_file())

    def test_trim_by_mtime_then_path_with_exact_archive_budget(self):
        self.create("common")
        configure(self.base, GRAPH, "part-0")
        data = self.base / "part-0/data"
        (data / "CACHEDIR.TAG").write_bytes(b"cache")
        for name, mtime in [("z", 1), ("b", 2), ("a", 2), ("c", 3), ("d", 4)]:
            path = data / name
            path.write_bytes(name.encode() * 320_000)
            os.utime(path, (10 - mtime, mtime))
        with patch("parts.emit") as emit:
            seal(self.base, GRAPH, "part-0", 1)
        self.assertEqual(
            {p.name for p in data.iterdir()}, {"b", "c", "d", "CACHEDIR.TAG"}
        )
        emit.assert_any_call("trimmed_bytes", 2 * (320_000 + 1024))
        emit.assert_any_call("cache_bytes", 32768 + 4 * 1024 + 960_000 + 5)
        verify(self.base, GRAPH, "part-0")
        verify(self.base, GRAPH, "common")

    def test_reject_another_workers_data_before_any_eviction(self):
        self.create("common")
        common = self.base / "common"
        for name in ("old", "new"):
            (common / "data" / name).write_bytes(b"x" * 600_000)
        with patch.dict(os.environ, BB_PART="part-0"), self.assertRaises(ValueError):
            seal(self.base, GRAPH, "common", 1)
        (self.base / "part-0").symlink_to(common)
        with self.assertRaisesRegex(ValueError, "Unsafe cache path"):
            configure(self.base, GRAPH, "part-0")
        with self.assertRaises(ValueError):
            seal(self.base, GRAPH, "part-0", 1)
        self.assertTrue(
            all((common / "data" / name).exists() for name in ("old", "new"))
        )

    def test_import_pre_partition_cache_and_refresh_only_the_working_copy(self):
        # Frozen e07f4d1 index for one remote record, bucket/item = b"compiled".
        revision, graph = "a" * 40, "b" * 64
        old = self.base.parent / "bb-seed"
        report = self.base.parent / "chromium/report"
        for directory in (report, old / "chromium/report"):
            directory.mkdir(parents=True)
            (directory / "args.gn").write_text("is_debug=false\n")
            (directory / "objects.sha256").write_text(GRAPH)
        (old / "chromium/report/partition.sha256").write_text(graph)
        index = dict(
            part="common",
            graph=graph,
            revision=revision,
            compiler="string:clang",
            shards=8,
            files=1,
            bytes=34824,
            digest="a62c602993415a68e1ed18dfaca09f0cf9c9253eb6d4efaf7fcabca1c505b939",
        )
        for directory in (old / "bb-parts/common", self.base / "common"):
            directory.mkdir(parents=True)
            (directory / "index.json").write_text(
                json.dumps(index, sort_keys=True) + "\n"
            )
        data = self.base / "common/data"
        (data / "bucket").mkdir(parents=True)
        (data / "bucket/item").write_bytes(b"compiled")
        with patch.dict(
            os.environ, BB_SEED_REVISION=revision, BB_BUILD_ROOT=str(report.parent)
        ):
            location = configure(self.base, GRAPH, "common")
            self.assertEqual(location, data.as_uri() + "|update-mtime=true")
            with patch("parts.emit"):
                seal(self.base, GRAPH, "common", 8000)
            self.assertNotIn("update-mtime", configure(self.base, GRAPH, "part-1"))
        self.assertEqual(
            json.loads((old / "bb-parts/common/index.json").read_text()), index
        )


if __name__ == "__main__":
    unittest.main()
