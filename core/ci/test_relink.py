# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the CLI with synthetic paginated GitHub responses and old reports."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import relink
from parts import PARTS, SHARDS

REPO = "example/project"
SHA = "a" * 40
GRAPH = "b" * 64
PREFIX = "bb-linux-v1-321-1"


class RelinkTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / "output"
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "GITHUB_REPOSITORY": REPO,
                    "GITHUB_REF": "refs/heads/main",
                    "GITHUB_OUTPUT": str(self.output),
                    "BB_LINK_RUN": "321",
                    "RUNNER_TEMP": str(self.root),
                    "BB_BUILD_ROOT": str(self.root / "chromium"),
                    "BB_PREFIX": PREFIX,
                    "BB_CACHE_REVISION": SHA,
                    "BB_GRAPH": GRAPH,
                },
            )
        )
        self.run_info = dict(
            id=321,
            run_attempt=2,
            head_sha=SHA,
            head_repository={"full_name": REPO},
            head_branch="main",
            event="workflow_dispatch",
            status="completed",
            path=".github/workflows/chromium-parts.yml",
        )
        self.keys = [dict(key=f"{PREFIX}-{p}", ref="refs/heads/main") for p in PARTS]
        self.reports = [
            dict(
                name=f"chromium-report-{p}",
                expired=False,
                workflow_run=dict(
                    id=321,
                    head_sha=SHA,
                    head_branch="main",
                    repository_id=42,
                    head_repository_id=42,
                ),
            )
            for p in PARTS
        ]
        self.inputs = {
            "partition.sha256": GRAPH + "\n",
            "objects.sha256": "c" * 64 + "\n",
            "args.gn": "is_debug=false\n",
            "revisions.env": "pinned\n",
        }
        self.index = {
            p: json.dumps(
                dict(part=p, graph=GRAPH, revision=SHA, shards=SHARDS, digest="d" * 64)
            )
            for p in PARTS
        }
        self.write_inputs(self.root)
        for part in PARTS:
            self.write_index(self.root, part)
        self.downloads = []
        self.enterContext(patch("subprocess.check_output", side_effect=self.api))
        self.enterContext(patch("subprocess.run", side_effect=self.command))

    def write_inputs(self, root):
        dest = root / "chromium/report"
        dest.mkdir(parents=True)
        for name, value in self.inputs.items():
            (dest / name).write_text(value)

    def write_index(self, root, part):
        dest = root / "bb-parts" / part
        dest.mkdir(parents=True)
        (dest / "index.json").write_text(self.index[part])

    def api(self, args):
        self.assertEqual(args[:2], ["gh", "api"])
        url = args[-1]
        self.assertTrue(url.startswith(f"repos/{REPO}/actions/"))
        if url.endswith("runs/321"):
            return json.dumps(self.run_info)
        self.assertEqual(args[2:4], ["--paginate", "--slurp"])
        if "/caches?" in url:
            field, data = "actions_caches", self.keys
        else:
            self.assertIn("/runs/321/artifacts?", url)
            field, data = "artifacts", self.reports
        return json.dumps([{field: data[:3]}, {field: data[3:]}])

    def command(self, args, check):
        self.assertTrue(check)
        if args[0] == "git":
            self.assertIn(SHA, args)
            self.assertIn("HEAD", args)
            return
        self.assertEqual(
            args[:7], ["gh", "run", "download", "321", "--repo", REPO, "--dir"]
        )
        dest = Path(args[7])
        names = args[9::2]
        self.assertEqual(args[8::2], ["--name"] * len(names))
        self.downloads.append((dest, names))
        for name in names:
            folder = dest if len(names) == 1 else dest / name
            self.write_inputs(folder)
            self.write_index(folder, name.removeprefix("chromium-report-"))

    def cli(self, command):
        with patch.object(sys, "argv", ["relink.py", command]):
            relink.main()

    def test_original_attempt_plan_and_restore(self):
        self.reports.append({"name": "chromium-report-link", "expired": True})
        self.cli("plan")
        self.cli("verify")
        self.assertEqual(
            self.output.read_text(), f"prefix={PREFIX}\ngraph={GRAPH}\nrevision={SHA}\n"
        )
        self.assertEqual(self.downloads[0][1], ["chromium-report-common"])
        self.assertEqual(self.downloads[1][1], [f"chromium-report-{p}" for p in PARTS])
        self.assertFalse(any(path.exists() for path, _ in self.downloads))

    def test_benchmark_objects_cannot_cross_branches(self):
        branch = relink.BENCH
        ref = f"refs/heads/{branch}"
        with patch.dict(os.environ, GITHUB_REF=ref), self.assertRaises(ValueError):
            self.cli("plan")
        self.run_info["head_branch"] = branch
        for item in self.keys:
            item["ref"] = ref
        for report in self.reports:
            report["workflow_run"]["head_branch"] = branch
        for dest in ("refs/heads/main", "refs/tags/v0.3.14"):
            with patch.dict(os.environ, GITHUB_REF=dest), self.assertRaises(ValueError):
                self.cli("plan")
        with patch.dict(os.environ, GITHUB_REF=ref):
            self.cli("plan")
            self.cli("verify")
            self.reports[3]["workflow_run"]["head_branch"] = "main"
            with self.assertRaises(ValueError):
                self.cli("verify")

    def test_invalid_run_or_changed_inputs_do_not_download(self):
        for source in ("", "0", "-3", "01", "../321", "321\nkey=bad"):
            with (
                patch.dict(os.environ, BB_LINK_RUN=source),
                self.assertRaises(ValueError),
            ):
                self.cli("plan")
        for change in (
            {"event": "push"},
            {"status": "in_progress"},
            {"head_repository": None},
        ):
            with patch.dict(self.run_info, change), self.assertRaises(ValueError):
                self.cli("plan")
        with (
            patch(
                "subprocess.run", side_effect=subprocess.CalledProcessError(1, "git")
            ),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            self.cli("plan")
        self.assertFalse(self.downloads)
        self.assertFalse(self.output.exists())

    def test_refuse_missing_or_ambiguous_sets(self):
        other = [
            dict(row, key=row["key"].replace(PREFIX, "bb-linux-v1-321-2"))
            for row in self.keys
        ]
        for keys in (
            self.keys[:-1],
            self.keys + other,
            self.keys[:-1] + other[-1:],
            self.keys + self.keys[:1],
            self.keys[:-1] + [dict(self.keys[-1], ref="refs/heads/test")],
        ):
            with patch.object(self, "keys", keys), self.assertRaises(ValueError):
                self.cli("plan")
        for reports in (
            self.reports[:-1],
            self.reports + self.reports[:1],
            self.reports[:-1] + [dict(self.reports[-1], expired=True)],
            self.reports[:-1] + [dict(self.reports[-1], workflow_run={"id": 123})],
        ):
            with patch.object(self, "reports", reports), self.assertRaises(ValueError):
                self.cli("plan")
        self.assertFalse(self.downloads)

    def test_reject_injected_graph_and_mismatched_index(self):
        with (
            patch.dict(self.inputs, {"partition.sha256": GRAPH + "\nextra=bad"}),
            self.assertRaises(ValueError),
        ):
            self.cli("plan")
        with (
            patch.dict(self.index, common=self.index["part-1"]),
            self.assertRaises(ValueError),
        ):
            self.cli("plan")
        self.assertFalse(self.output.exists())

    def test_verify_rechecks_each_report_and_planned_identity(self):
        for name in ("BB_CACHE_REVISION", "BB_PREFIX", "BB_GRAPH"):
            with (
                patch.dict(os.environ, {name: "changed"}),
                self.assertRaises(ValueError),
            ):
                self.cli("verify")
        for name in self.inputs:
            with (
                patch.dict(self.inputs, {name: "changed"}),
                self.assertRaises(ValueError),
            ):
                self.cli("verify")
        with (
            patch.dict(self.index, {"part-7": self.index["part-7"] + " "}),
            self.assertRaisesRegex(ValueError, "Restored index"),
        ):
            self.cli("verify")
        self.assertFalse(self.output.exists())
        self.assertFalse(any(path.exists() for path, _ in self.downloads))


if __name__ == "__main__":
    unittest.main()
