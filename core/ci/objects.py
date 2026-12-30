# SPDX-License-Identifier: GPL-3.0-only
"""Select cacheable targets in the transitive closure of a Siso build."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import NamedTuple

INPUTS = "inputs implicit_inputs order_only_inputs validation_inputs".split()
OUTPUTS = "extra_outputs implicit_outputs".split()
# Only literal, generated object names can enter a Ninja phony target.
SAFE_OBJECT = re.compile(r"obj/[\w+.-]+(?:/[\w+.-]+)*\.o", re.ASCII)


class Partition(NamedTuple):
    objects: list[str]
    common: list[str]
    leaves: list[str]

    def select(self, part):
        if part == "common":
            return self.common
        if part.startswith("leaf:"):
            return numbered(self.leaves, part.removeprefix("leaf:"))
        return select(self.objects, part)


def partition(lines, root="chrome"):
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
    del visited, candidates

    # Start at objects, never at unrelated siblings under the build root.
    # Each node has one originating object, then None if a second reaches it.
    # A self-cycle keeps its first owner. Each edge is visited at most twice.
    owners = {name: name for name in found}
    pending = found.copy()
    while pending:
        name = pending.pop()
        origin = owners[name]
        for dep in edges[name]:
            if dep not in edges:
                continue
            if dep not in owners:
                owners[dep] = origin
            elif owners[dep] is not None and owners[dep] != origin:
                owners[dep] = None
            else:
                continue
            pending.append(dep)
    common = [name for name in found if owners[name] is None]
    leaves = [name for name in found if owners[name] is not None]
    return Partition(found, common, leaves)


def cached_objects(lines, root="chrome"):
    return partition(lines, root).objects


def numbered(objects, part):
    n, total = map(int, part.split("/"))
    if not 0 <= n < total <= len(objects):
        raise ValueError("invalid partition")
    return objects[n::total]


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
    return numbered(objects, part)


def fingerprint(names):
    return hashlib.sha256("\n".join(names).encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("part", help="sample, N/M, common or leaf:N/M (zero-based)")
    parser.add_argument("--out", type=Path, default=Path("out/BB"))
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    groups = partition(sys.stdin)
    chosen = groups.select(args.part)
    args.report.mkdir(exist_ok=True, parents=True)
    summary = dict(
        total=len(groups.objects),
        common=len(groups.common),
        leaves=len(groups.leaves),
        selected=len(chosen),
    )
    digest = fingerprint(groups.objects)
    print(
        f"{len(groups.objects)} eligible objects, {len(chosen)} selected, set {digest}"
    )
    (args.report / "summary.json").write_text(json.dumps(summary) + "\n")
    (args.report / "objects.sha256").write_text(digest + "\n")
    layout = fingerprint(["common", *groups.common, "leaves", *groups.leaves])
    (args.report / "partition.sha256").write_text(layout + "\n")
    (args.report / "targets.txt").write_text("".join(name + "\n" for name in chosen))
    manifest = args.out / "bb-shard.ninja"
    if not chosen:
        manifest.write_text("# No common objects. No build target.\n")
        print("No common objects", file=sys.stderr)
        return 3
    manifest.write_text(
        "include build.ninja\nbuild bb_objects: phony " + " ".join(chosen) + "\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
