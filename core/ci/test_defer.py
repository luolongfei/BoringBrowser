# SPDX-License-Identifier: GPL-3.0-only
import gzip
import hashlib
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from objects import bounded_partition, partition
from test_objects import build, obj

GRAPH = [
    build("chrome", inputs=["obj/top.o", "obj/single.o"]),
    obj("obj/top.o", inputs=["obj/heavy.o"]),
    obj("obj/heavy.o", validation_inputs=["obj/a.o", "obj/single.o"]),
    obj("obj/a.o", implicit_inputs=["gen/header", "obj/base.o", "source.h"]),
    build("gen", implicit_outputs=["gen/header"], order_only_inputs=["tool"]),
    obj("obj/tool.o", extra_outputs=["tool"], inputs=["obj/base.o"]),
    obj("obj/base.o"),
    obj("obj/single.o"),
    obj("obj/unreachable.o", inputs=["obj/a.o"]),
]


class DeferTest(unittest.TestCase):
    def test_limit_counts_distinct_transitive_objects_only(self):
        groups = partition(GRAPH, defer_above=2)
        self.assertEqual(groups.common, ["obj/base.o", "obj/tool.o"])
        self.assertEqual(groups.leaves, ["obj/a.o", "obj/single.o"])
        self.assertEqual(groups.deferred, ["obj/heavy.o", "obj/top.o"])
        self.assertEqual(groups, partition(reversed(GRAPH), defer_above=2))
        self.assertEqual(groups.objects, partition(GRAPH).objects)
        self.assertEqual(partition(GRAPH), partition(GRAPH, defer_above=5))
        with self.assertRaises(ValueError):
            partition(GRAPH, defer_above=-1)

    def test_cycles_exclude_self_and_count_peers(self):
        # A and B form a cycle through a generated file. C has a self-cycle
        # through an alias, reached from the outside through that alias.
        graph = [[4], [0, 5], [5], [1], [1], [2]]
        names = list("abcd")
        groups = bounded_partition(names, graph, 2)
        self.assertEqual(groups.common, list("abc"))
        self.assertEqual(groups.deferred, ["d"])
        self.assertEqual(bounded_partition(names, graph, 1).deferred, list("abd"))
        self.assertEqual(bounded_partition(names, graph, 0).leaves, ["c"])

    def test_deep_non_object_chain(self):
        graph = [[2], [1]] + [[i + 1] for i in range(2, 5000)] + [[1]]
        self.assertEqual(bounded_partition(["a", "b"], graph, 1).common, ["b"])
        self.assertEqual(bounded_partition(["a", "b"], graph, 0).deferred, ["a"])

    def test_against_per_object_reachability(self):
        randomizer = random.Random(0)
        for _ in range(100):
            size = randomizer.randint(1, 20)
            count = randomizer.randint(1, size)
            names = list(range(count))
            graph = [
                randomizer.choices(range(size), k=randomizer.randrange(4))
                for _ in range(size)
            ]
            reachable = []
            for root in names:
                seen = {root}
                pending = [root]
                while pending:
                    for child in graph[pending.pop()]:
                        if child not in seen:
                            seen.add(child)
                            pending.append(child)
                reachable.append(seen.intersection(names) - {root})
            for limit in range(count + 1):
                warm = {i for i in names if len(reachable[i]) <= limit}
                shared = set().union(*(reachable[i] for i in warm))
                result = bounded_partition(names, graph, limit)
                self.assertEqual(result.common, sorted(shared))
                self.assertEqual(result.leaves, sorted(warm - shared))
                self.assertEqual(result.deferred, sorted(set(names) - warm))

    def test_reports_keep_full_graph_and_share_one_partition(self):
        def digest(lines):
            return hashlib.sha256("\n".join(lines).encode()).hexdigest() + "\n"

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            command = [
                sys.executable,
                Path(__file__).with_name("objects.py"),
                "--report",
                directory,
                "--out",
                directory,
            ]

            def invoke(part, *args, status=0):
                result = subprocess.run(
                    [*command, part, *args],
                    check=False,
                    input="\n".join(GRAPH),
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(result.returncode, status, result.stderr)

            groups = partition(GRAPH, defer_above=2)
            layout = digest(
                [
                    "common",
                    *groups.common,
                    "leaves",
                    *groups.leaves,
                    "deferred",
                    *groups.deferred,
                ]
            )
            for part, expected in (
                ("common", groups.common),
                ("leaf:0/2", ["obj/a.o"]),
                ("leaf:1/2", ["obj/single.o"]),
                ("0/1", groups.objects),
            ):
                invoke(part, "--defer-above", "2", "--plan")
                self.assertEqual(
                    (directory / "targets.txt").read_text().splitlines(), expected
                )
                self.assertEqual(
                    (directory / "objects.sha256").read_text(), digest(groups.objects)
                )
                self.assertEqual((directory / "partition.sha256").read_text(), layout)
                self.assertEqual(
                    json.loads((directory / "summary.json").read_text()),
                    {
                        "total": 6,
                        "common": 2,
                        "leaves": 2,
                        "deferred": 2,
                        "selected": len(expected),
                    },
                )
            with gzip.open(directory / "plan.json.gz", "rt") as f:
                plan = json.load(f)
            self.assertEqual(plan["defer_above"], 2)
            self.assertEqual(
                [plan["objects"][i] for i in plan["deferred"]], groups.deferred
            )
            self.assertEqual(plan["stats"]["common_per_shard"], [2] + [0] * 7)
            self.assertEqual(
                bounded_partition(plan["objects"], plan["deps"], 2), groups
            )
            invoke("common", "--defer-above", "0", status=3)
            self.assertNotIn("bb_objects", (directory / "bb-shard.ninja").read_text())
            self.assertEqual((directory / "targets.txt").read_text(), "")
            invoke("0/1", "--defer-above", "-1", status=2)


if __name__ == "__main__":
    unittest.main()
