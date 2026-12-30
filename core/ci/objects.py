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

INPUTS = ["inputs", "implicit_inputs", "order_only_inputs", "validation_inputs"]
OUTPUTS = ["extra_outputs", "implicit_outputs"]
# Only literal, generated object names can enter a Ninja phony target.
SAFE_OBJECT = re.compile(r"obj/[\w+.-]+(?:/[\w+.-]+)*\.o", re.ASCII)


class Partition(NamedTuple):
    objects: list[str]
    common: list[str]
    leaves: list[str]

    @property
    def deferred(self):
        warm = set(self.common)
        warm.update(self.leaves)
        return [name for name in self.objects if name not in warm]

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


def write_plan(path, groups, dependencies, count=8, *, defer_above=None):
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
    plan = {
        "version": 1,
        "objects": groups.objects,
        "common": [ids[x] for x in groups.common],
        "deps": dependencies,
        "stats": stats,
    }
    if defer_above is not None:
        plan["defer_above"] = defer_above
        plan["deferred"] = [ids[x] for x in groups.deferred]
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=4) as out:
        json.dump(plan, out, separators=(",", ":"))
    return stats


def components(dependencies, count):
    """Tarjan's algorithm, dependencies first. Only start at cacheable objects."""
    # Zero means unseen, positive means on the stack, -1 means complete.
    rank = [0] * len(dependencies)
    low = rank.copy()
    active = []
    serial = 0
    for start in range(count):
        if rank[start]:
            continue
        frames = [(start, iter(dependencies[start]))]
        while frames:
            node, inputs = frames[-1]
            if not rank[node]:
                serial += 1
                rank[node] = low[node] = serial
                active.append(node)
            for dep in inputs:
                if not rank[dep]:
                    frames.append((dep, iter(dependencies[dep])))
                    break
                if 0 < rank[dep] < low[node]:
                    low[node] = rank[dep]
            else:
                frames.pop()
                if frames:
                    parent = frames[-1][0]
                    low[parent] = min(low[parent], low[node])
                if low[node] == rank[node]:
                    group = []
                    while True:
                        member = active.pop()
                        rank[member] = -1
                        group.append(member)
                        if member == node:
                            break
                    yield group


def bounded_partition(objects, dependencies, limit):
    """Defer costly roots to the full build, never remove their dependencies."""
    if limit < 0:
        raise ValueError("negative dependency limit")
    count = len(objects)
    masks = [None] * len(dependencies)
    unique = {}
    deferred = bytearray(count)
    common = 0
    for group in components(dependencies, count):
        members = [i for i in group if i < count]
        bits = 0
        for node in group:
            for dep in dependencies[node]:
                mask = masks[dep]
                if mask is None:  # Internal edge of this component.
                    continue
                if mask == -1:
                    bits = -1
                    break
                bits |= mask
                if dep < count:
                    bits |= 1 << dep
            if bits == -1:
                break
        # Each object reaches the same external objects and all its peers.
        # A consumer of an over-limit component must also exceed the limit.
        if bits == -1 or bits.bit_count() + max(0, len(members) - 1) > limit:
            bits = -1
            for i in members:
                deferred[i] = 1
        else:
            if members:
                common |= bits
            # Share identical masks across translation units. A singleton's
            # own bit is added by its consumer, avoiding a large mask per leaf.
            if len(group) > 1:
                for i in members:
                    bits |= 1 << i
                if len(members) > 1:
                    common |= bits
            bits = unique.setdefault(bits, bits)
        for node in group:
            masks[node] = bits

    # Test one byte per candidate instead of shifting a graph-sized mask.
    shared_bits = common.to_bytes((count + 7) // 8, "little")
    shared, leaves = [], []
    for i, name in enumerate(objects):
        if not deferred[i]:
            is_shared = shared_bits[i // 8] & (1 << (i % 8))
            (shared if is_shared else leaves).append(name)
    return Partition(objects, shared, leaves)


def partition(lines, root="chrome", *, plan=None, defer_above=None):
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
    if plan is not None or defer_above is not None:
        deps = topology(edges, found, visited)
    del visited, candidates
    if defer_above is None:
        result = original_partition(found, edges)
    else:
        del edges
        result = bounded_partition(found, deps, defer_above)
    if plan is not None:
        write_plan(plan, result, deps, defer_above=defer_above)
    return result


def original_partition(found, edges):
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
    parser.add_argument(
        "--defer-above",
        type=int,
        help="Leave objects with more than N distinct transitive object dependencies for the full build",
        metavar="N",
    )
    parser.add_argument(
        "--plan",
        action="store_true",
        help="Record the anonymous dependency graph and shard demand",
    )
    args = parser.parse_args()
    if args.defer_above is not None and args.defer_above < 0:
        parser.error("--defer-above must be nonnegative")
    args.report.mkdir(exist_ok=True, parents=True)
    groups = partition(
        sys.stdin,
        plan=args.report / "plan.json.gz" if args.plan else None,
        defer_above=args.defer_above,
    )
    chosen = groups.select(args.part)
    summary = {
        "total": len(groups.objects),
        "common": len(groups.common),
        "leaves": len(groups.leaves),
        "selected": len(chosen),
    }
    names = ["common", *groups.common, "leaves", *groups.leaves]
    if args.defer_above is not None:
        deferred = groups.deferred
        summary["deferred"] = len(deferred)
        names.extend(["deferred", *deferred])
    digest = fingerprint(groups.objects)
    print(
        f"{len(groups.objects)} eligible objects, {len(chosen)} selected, set {digest}"
    )
    (args.report / "summary.json").write_text(json.dumps(summary) + "\n")
    (args.report / "objects.sha256").write_text(digest + "\n")
    layout = fingerprint(names)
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
