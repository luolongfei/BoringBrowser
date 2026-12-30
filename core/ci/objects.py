# SPDX-License-Identifier: GPL-3.0-only
"""Select cacheable targets in the transitive closure of a Siso build."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

INPUTS = "inputs implicit_inputs order_only_inputs validation_inputs".split()
OUTPUTS = "extra_outputs implicit_outputs".split()
# Only literal, generated object names can enter a Ninja phony target.
SAFE_OBJECT = re.compile(r"obj/[\w+.-]+(?:/[\w+.-]+)*\.o", re.ASCII)


def cached_objects(lines, root="chrome"):
    edges = {}
    candidates = set()
    for line in lines:
        data = json.loads(line)
        target = sys.intern(data["output"])
        # Intern paths but discard response files and command text after each edge.
        deps = tuple(sys.intern(p) for key in INPUTS for p in data.get(key, ()))
        edges[target] = deps
        for key in OUTPUTS:
            for other in data.get(key, ()):
                edges[sys.intern(other)] = (target,)
        if (
            SAFE_OBJECT.fullmatch(target)
            and not {".", ".."}.intersection(target.split("/"))
            and "ccache " in data.get("command", "")
        ):
            candidates.add(target)

    if root not in edges:
        raise ValueError("missing build target")
    pending = [root]
    visited = set()
    while pending:
        name = pending.pop()
        if name not in visited:
            visited.add(name)
            pending.extend(edges.get(name, ()))
    found = sorted(visited & candidates)
    if not found:
        raise ValueError("no cacheable objects in target")
    return found


def select(objects, part):
    if part == "sample":
        # The sample includes both C and C++ without building the entire browser.
        result = []
        for prefix in (
            "obj/skia/skia/",
            "obj/net/third_party/quiche/",
            "obj/third_party/zlib/",
        ):
            group = [p for p in objects if p.startswith(prefix)]
            result.extend(group[:24])
        if not result:
            raise ValueError("sample target paths changed")
        return sorted(result)
    n, total = map(int, part.split("/"))
    if not 0 <= n < total <= len(objects):
        raise ValueError("invalid partition")
    return objects[n::total]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("part")
    parser.add_argument("--out", type=Path, default=Path("out/BB"))
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    objects = cached_objects(sys.stdin)
    chosen = select(objects, args.part)
    args.report.mkdir(exist_ok=True, parents=True)
    fingerprint = hashlib.sha256("\n".join(objects).encode()).hexdigest()
    print(f"{len(objects)} eligible objects, {len(chosen)} selected, set {fingerprint}")
    (args.report / "objects.sha256").write_text(fingerprint + "\n")
    (args.report / "targets.txt").write_text("\n".join(chosen) + "\n")
    (args.out / "bb-shard.ninja").write_text(
        "include build.ninja\nbuild bb_objects: phony " + " ".join(chosen) + "\n"
    )


if __name__ == "__main__":
    main()
