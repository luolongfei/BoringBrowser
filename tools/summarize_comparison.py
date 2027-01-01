# SPDX-License-Identifier: GPL-3.0-only
"""Summarize complete offline comparison batches, excluding preflight runs."""

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import median

FIELDS = (
    "total_pss_mib",
    "pss_mib",
    "anon_mib",
    "group_cpu_percent",
    "ready_ms",
    "controller_ms",
    "cold_ready_ms",
    "startup_cpu_ms",
    "processes",
    "tab_batch_ms",
    "tab_cpu_ms",
    "tab_median_ms",
    "close_ms",
)


def summarize(rows, candidate, pgo_reference=False):
    configs = {("bb", False), ("chrome", False), ("cloak", False), ("camoucat", False)}
    configs |= (
        {("candidate", False), ("candidate", True)}
        if candidate
        else {("bb", True), ("chrome", True)}
    )
    if pgo_reference:
        configs.add(("pgo", False))
    expected = {
        (engine, flag, mode, n)
        for engine, flag in configs
        for mode in ("desktop", "headless")
        for n in (1, 4)
    }
    groups = defaultdict(list)
    for r in rows:
        if r["trial"] == 0:
            continue
        key = (r["engine"], r["on_demand"], r["mode"], r["attempts"])
        groups[key].append(r)
    if groups.keys() != expected:
        raise ValueError("Missing or unexpected comparison groups")
    for (engine, flag, mode, n), batch in sorted(groups.items()):
        versions = {r.get("version") for r in batch}
        if (
            sorted(r["trial"] for r in batch) != [1, 2, 3, 4, 5]
            or len(versions) != 1
            or None in versions
            or (
                engine in {"bb", "candidate", "chrome", "pgo"}
                and versions != {"159.0.8154.112"}
            )
            or any(
                r["success"] != n or r["seconds"] != 4 or r["tab_cycles"] != 4 * n
                for r in batch
            )
        ):
            raise ValueError(
                f"Incomplete or mismatched trials for {engine} / {flag} / {mode} / {n}"
            )
        result = dict(
            engine=engine,
            version=versions.pop(),
            on_demand=flag,
            mode=mode,
            instances=n,
            samples=len(batch),
            success=sum(r["success"] for r in batch),
            attempts=n * len(batch),
            completed_cycles=sum(r["tab_cycles"] for r in batch),
            min_ontime=min(r["ontime_min"] for r in batch),
        )
        for key in FIELDS:
            values = [r[key] for r in batch]
            if not all(
                type(v) in (float, int) and math.isfinite(v) and v >= 0 for v in values
            ):
                raise ValueError(f"Missing or invalid {key}")
            result[key] = median(values)
            if key in {
                "total_pss_mib",
                "group_cpu_percent",
                "ready_ms",
                "tab_batch_ms",
            }:
                result[f"{key}_min"] = min(values)
                result[f"{key}_max"] = max(values)
        yield result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--candidate", action="store_true")
    parser.add_argument("--pgo-reference", action="store_true")
    args = parser.parse_args()
    with args.samples.open() as f:
        results = list(
            summarize(map(json.loads, f), args.candidate, args.pgo_reference)
        )
    with args.output.open("x", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=results[0])
        writer.writeheader()
        writer.writerows(results)
    print(
        f"{len(results)} groups, {sum(r['success'] for r in results)} sessions, "
        f"{sum(r['completed_cycles'] for r in results)} completed tab cycles"
    )


if __name__ == "__main__":
    main()
