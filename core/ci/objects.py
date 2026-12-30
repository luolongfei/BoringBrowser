# SPDX-License-Identifier: GPL-3.0-only
"""Select cacheable targets in the transitive closure of a Siso build."""

import argparse
import gzip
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


def topology(edges, found, reachable):
    """Keep only generated dependency edges in the selected build.

    Object IDs come first, in partition order. The remaining nodes are
    anonymous: no command lines, environment or source paths leave the runner.
    """
    nodes = found + sorted((edges.keys() & reachable) - set(found))
    index = {name: i for i, name in enumerate(nodes)}
    return [[index[d] for d in edges[node] if d in index] for node in nodes]


def demand(dependencies, seeds):
    """Propagate a bit per consumer shard, even through cycles and aliases."""
    consumers = [0] * len(dependencies)
    pending = []
    for i, mask in seeds.items():
        consumers[i] = mask
        pending.append(i)
    while pending:
        i = pending.pop()
        for dep in dependencies[i]:
            union = consumers[dep] | consumers[i]
            if union != consumers[dep]:
                consumers[dep] = union
                pending.append(dep)
    return consumers


def write_plan(path, groups, dependencies, count=8):
    ids = {name: i for i, name in enumerate(groups.objects)}
    mask = demand(
        dependencies, {ids[x]: 1 << (i % count) for i, x in enumerate(groups.leaves)}
    )
    needed = [mask[ids[x]] for x in groups.common]
    stats = {
        "shards": count,
        "common_by_fanout": [
            sum(x.bit_count() == n for x in needed) for n in range(count + 1)
        ],
        "common_per_shard": [
            sum(bool(x & (1 << i)) for x in needed) for i in range(count)
        ],
    }
    print(json.dumps(stats))
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=4) as out:
        json.dump(
            dict(
                version=1,
                objects=groups.objects,
                common=[ids[x] for x in groups.common],
                deps=dependencies,
                stats=stats,
            ),
            out,
            separators=(",", ":"),
        )
    return stats


def partition(lines, root="chrome", *, plan=None):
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
    if plan is not None:
        deps = topology(edges, found, visited)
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
    result = Partition(found, common, leaves)
    if plan is not None:
        write_plan(plan, result, deps)
    return result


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
    parser.add_argument(
        "--plan",
        action="store_true",
        help="Record the anonymous dependency graph and shard demand",
    )
    args = parser.parse_args()
    args.report.mkdir(exist_ok=True, parents=True)
    groups = partition(
        sys.stdin, plan=args.report / "plan.json.gz" if args.plan else None
    )
    chosen = groups.select(args.part)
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
