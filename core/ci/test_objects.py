# SPDX-License-Identifier: GPL-3.0-only
import gzip
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from objects import cached_objects, demand, partition, select


def build(name, **kwargs):
    return json.dumps(dict(output=name, **kwargs))


def obj(name, **kwargs):
    return build(name, command="ccache clang++ -c test.cc", **kwargs)


class GraphTest(unittest.TestCase):
    def test_dependency_plan_preserves_aliases_cycles_and_selects_only_objects(self):
        edges = [
            build("chrome", inputs=["obj/a.o", "obj/b.o", "obj/c.o", "obj/unshared.o"]),
            obj("obj/a.o", implicit_inputs=["gen/api.h", "not-generated.h"]),
            obj("obj/b.o", validation_inputs=["gen/api.h"]),
            obj("obj/c.o", order_only_inputs=["obj/tool.o"]),
            obj("obj/unshared.o"),
            build("gen/api.h", inputs=["alias"]),
            obj("obj/tool.o", extra_outputs=["alias"], inputs=["back"]),
            build("back", inputs=["obj/tool.o"]),
            obj("obj/unreachable.o"),
        ]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "plan.json.gz"
            groups = partition(edges, plan=path)
            self.assertEqual(groups, partition(edges))
            with gzip.open(path, "rt") as f:
                content = f.read()
            for field in (
                "not-generated",
                "gen/api.h",
                "clang",
                "unreachable",
                "test.cc",
            ):
                self.assertNotIn(field, content)
            actual = json.loads(content)
            self.assertEqual(
                [actual["objects"][i] for i in actual["common"]], ["obj/tool.o"]
            )
            self.assertEqual(
                actual["stats"]["common_per_shard"], [1, 1, 1, 0, 0, 0, 0, 0]
            )
            self.assertEqual(actual["stats"]["common_by_fanout"][3], 1)

    def test_bit_masks_include_zero_fanout_and_deep_chains(self):
        graph = [[i + 1] for i in range(5000)] + [[], []]
        masks = demand(graph, {0: 1, 3200: 2})
        self.assertEqual(
            (masks[0], masks[4999], masks[5000], masks[5001]), (1, 3, 3, 0)
        )

    def test_dependencies_and_aliases(self):
        sample = [
            build(
                "chrome",
                inputs=["obj/x.o"],
                implicit_inputs=["dep"],
                order_only_inputs=["stamp"],
                validation_inputs=["checked"],
            ),
            obj("obj/x.o", inputs=["obj/../unsafe.o", "obj/x $foo.o"]),
            build("dep", inputs=["obj/y.o"]),
            obj("obj/y.o"),
            obj("obj/z.o", extra_outputs=["stamp"]),
            obj("obj/chk.o", implicit_outputs=["checked"]),
            obj("obj/../unsafe.o"),
            obj("obj/x $foo.o"),
            obj("obj/not_requested.o"),
        ]
        self.assertEqual(
            cached_objects(sample), ["obj/chk.o", "obj/x.o", "obj/y.o", "obj/z.o"]
        )

    def test_partitions(self):
        objects = [f"obj/skia/skia/row{n}.o" for n in range(133)]
        parts = [select(objects, f"{n}/6") for n in range(6)]
        self.assertCountEqual(sum(parts, []), objects)
        self.assertEqual(select(objects, "sample"), sorted(objects[:24]))
        for invalid in ("0/0", "3/3", "0/134", "-1/3"):
            with self.assertRaises(ValueError):
                select(objects, invalid)

    def test_shared_transitive_dependencies(self):
        graph = [
            build("chrome", inputs=["obj/a.o", "obj/b.o", "other", "tool"]),
            obj("obj/a.o", implicit_inputs=["generator"]),
            obj("obj/b.o", order_only_inputs=["generator"]),
            build("generator", validation_inputs=["alias"]),
            obj("obj/tool.o", extra_outputs=["alias"], inputs=["header"]),
            build("gen", implicit_outputs=["header"], inputs=["obj/base.o"]),
            obj("obj/base.o"),
            build("other", inputs=["obj/c.o", "obj/tool.o"]),
            obj("obj/c.o", implicit_outputs=["tool"]),
            obj("obj/unreachable.o", inputs=["obj/c.o"]),
        ]
        groups = partition(reversed(graph))
        self.assertEqual(groups.select("common"), ["obj/base.o", "obj/tool.o"])
        self.assertEqual(groups.select("leaf:0/2"), ["obj/a.o", "obj/c.o"])
        self.assertEqual(groups.select("leaf:1/2"), ["obj/b.o"])
        self.assertEqual(groups.select("leaf:0/1"), groups.leaves)
        self.assertEqual(groups.select("0/1"), groups.objects)
        self.assertCountEqual(groups.common + groups.leaves, groups.objects)
        for bad in ("leaf:sample", "leaf:0/4", "leaf:0/0", "leaf:2/2", "leaf:"):
            with self.assertRaises(ValueError):
                groups.select(bad)

    def test_cycles_require_distinct_objects(self):
        groups = partition(
            [
                build("chrome", inputs=["obj/x.o", "obj/y.o"]),
                obj("obj/x.o", validation_inputs=["alias"], extra_outputs=["alias"]),
                obj("obj/y.o", inputs=["obj/z.o"]),
                obj("obj/z.o", validation_inputs=["obj/y.o"]),
            ]
        )
        self.assertEqual(groups.common, ["obj/y.o", "obj/z.o"])
        self.assertEqual(groups.leaves, ["obj/x.o"])

    def test_deep_graph(self):
        def graph():
            yield build("chrome", inputs=["obj/0.o"])
            for i in range(2500):
                yield obj(f"obj/{i}.o", inputs=[f"obj/{i + 1}.o"])

        groups = partition(graph())
        self.assertEqual(groups.leaves, ["obj/0.o"])
        self.assertEqual(len(groups.common), 2499)

    def test_no_placeholder_targets(self):
        for graph in ([], [build("chrome")], [build("chrome", inputs=["obj/a.o"])]):
            with self.assertRaises(ValueError):
                cached_objects(graph)


class ReportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.report = self.directory / "report"
        self.a = "obj/skia/skia/a.o"
        self.b = "obj/skia/skia/b.o"

    def read(self, filename):
        return (self.report / filename).read_text()

    def invoke(self, part, *, shared=True, status=0):
        graph = [
            build("chrome", inputs=[self.b, self.a]),
            obj(self.a, inputs=[self.b] if shared else []),
            obj(self.b),
        ]
        result = subprocess.run(
            [
                sys.executable,
                Path(__file__).with_name("objects.py"),
                part,
                "--out",
                self.directory,
                "--report",
                self.report,
            ],
            input="\n".join(graph),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, status, result.stderr)
        selected = self.read("targets.txt").splitlines()
        self.assertEqual(
            json.loads(self.read("summary.json")),
            dict(
                total=2, common=int(shared), leaves=2 - shared, selected=len(selected)
            ),
        )
        manifest = (self.directory / "bb-shard.ninja").read_text()
        if selected:
            self.assertEqual(
                manifest,
                f"include build.ninja\nbuild bb_objects: phony {' '.join(selected)}\n",
            )
        else:
            self.assertNotIn("bb_objects", manifest)
        return selected

    def test_reports_and_digests(self):
        def digest(*lines):
            return hashlib.sha256("\n".join(lines).encode()).hexdigest() + "\n"

        complete = digest(self.a, self.b)
        layout = digest("common", self.b, "leaves", self.a)
        for part, expected in (
            ("0/1", [self.a, self.b]),
            ("sample", [self.a, self.b]),
            ("common", [self.b]),
            ("leaf:0/1", [self.a]),
        ):
            self.assertEqual(self.invoke(part), expected)
            self.assertEqual(self.read("objects.sha256"), complete)
            self.assertEqual(self.read("partition.sha256"), layout)
        self.assertEqual(self.invoke("leaf:0/1", shared=False), [self.a, self.b])
        self.assertEqual(self.read("objects.sha256"), complete)
        self.assertNotEqual(self.read("partition.sha256"), layout)

    def test_empty_common_invalidates_previous_target(self):
        self.invoke("common")
        self.assertEqual(self.invoke("common", shared=False, status=3), [])


if __name__ == "__main__":
    unittest.main()
