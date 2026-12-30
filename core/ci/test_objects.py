# SPDX-License-Identifier: GPL-3.0-only
import json
import unittest

from objects import cached_objects, select


def build(name, **kwargs):
    return json.dumps(dict(output=name, **kwargs))


def obj(name, **kwargs):
    return build(name, command="ccache clang++ -c test.cc", **kwargs)


class GraphTest(unittest.TestCase):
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

    def test_no_placeholder_targets(self):
        for graph in ([], [build("chrome")], [build("chrome", inputs=["obj/a.o"])]):
            with self.assertRaises(ValueError):
                cached_objects(graph)


if __name__ == "__main__":
    unittest.main()
