# SPDX-License-Identifier: GPL-3.0-only
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from link_sample import sample
from objects import fingerprint


class SampleTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.report = self.root / "report"
        self.report.mkdir()
        self.names = self.report / "targets.txt"
        self.digest = self.report / "objects.sha256"
        self.example = "obj/skia/skia/sample.o"
        self.write([self.example, "obj/other/remaining.o"])

    def write(self, names):
        self.names.write_text("\n".join(names) + "\n")
        self.digest.write_text(fingerprint(names) + "\n")

    def test_reuse_final_build_without_resetting_counters(self):
        def run(cmd, **kwargs):
            self.assertTrue(kwargs["check"])
            if cmd[0] == "autoninja":
                self.assertEqual(
                    cmd, ["autoninja", "-C", "out/BB", "-j", "4", self.example]
                )
                self.assertEqual(kwargs["cwd"], self.root / "src")
            else:
                self.assertEqual(cmd, ["ccache", "--print-stats"])
                kwargs["stdout"].write(b"direct_cache_hit\t7\ncache_miss\t1\n")

        full = self.names.read_bytes()
        with patch("link_sample.subprocess.run", side_effect=run) as execute:
            sample(self.root, 4)
        self.assertEqual(execute.call_count, 2)
        self.assertEqual(self.names.read_bytes(), full)
        result = json.loads((self.report / "link-sample.json").read_bytes())
        self.assertEqual(result["selected"], 1)
        self.assertEqual(result["ccache"]["direct_cache_hit"], 7)
        self.assertEqual(result["ccache"]["cache_miss"], 1)
        self.assertIsNone(result["ccache"]["preprocessed_cache_hit"])
        self.assertGreater(result["available_bytes"], 0)

    def test_wrong_graph_or_target_is_never_built(self):
        with patch("link_sample.subprocess.run") as run:
            self.names.write_text(self.example + "\n")
            with self.assertRaises(ValueError):
                sample(self.root, 4)
            self.write(["obj/skia/skia/a.o -j 99"])
            with self.assertRaises(ValueError):
                sample(self.root, 4)
            run.assert_not_called()

    def test_build_failure_propagates(self):
        with (
            patch(
                "link_sample.subprocess.run",
                side_effect=subprocess.CalledProcessError(1, "autoninja"),
            ),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            sample(self.root, 4)
        self.assertFalse((self.report / "link-sample.json").exists())
