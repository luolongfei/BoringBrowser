# SPDX-License-Identifier: GPL-3.0-only
"""Report selected object files separately from ccache calls for all dependencies."""

import json
import os
import sys
from pathlib import Path

from parts import PARTS


def cache_stats(path):
    stats = dict.fromkeys(("direct_cache_hit", "preprocessed_cache_hit", "cache_miss"))
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return stats
    for line in lines:
        key, _, value = line.partition("\t")
        if key in stats and value.isascii() and value.isdecimal() and len(value) <= 20:
            stats[key] = int(value)
    return stats


def report(directory, elapsed, limit):
    part = os.getenv("BB_PART")
    if part not in PARTS:
        raise SystemExit("Invalid warm-up partition")
    code = int((directory / "warm-status").read_text())
    targets = (directory / "targets.txt").read_text().splitlines()
    built = sum((Path("out/BB") / target).is_file() for target in targets)
    # GNU timeout also passes through 124 when the child exits early.
    if code not in (0, 124) or (code == 124 and elapsed < limit):
        status = "failed"
    elif not built or (code == 0 and built != len(targets)):
        status = "invalid_count"
    else:
        status = "time_limit" if code == 124 else "complete"
    stats = cache_stats(directory / "stats.tsv")
    data = {
        "part": part,
        "status": status,
        "build_exit_code": code,
        "elapsed_seconds": elapsed,
        "built": built,
        "selected": len(targets),
        "ccache": stats,
    }
    (directory / "warm.json").write_text(json.dumps(data) + "\n")
    minutes, seconds = divmod(elapsed, 60)
    label = {
        "time_limit": "time limit reached",
        "invalid_count": "unexpected object count",
        "failed": f"failed (exit {code})",
    }.get(status, status)
    direct, preprocessed, misses = (
        n if n is not None else "n/a" for n in stats.values()
    )
    print(
        f"**{part}** · {label} · "
        f"{built}/{len(targets)} selected objects · {minutes}m {seconds:02d}s  \n"
        f"ccache (including dependencies) · {direct} direct hits · "
        f"{preprocessed} preprocessed hits · {misses} misses\n"
    )
    if status == "invalid_count":
        raise SystemExit("Unexpected object count")
    if status == "failed":
        raise SystemExit(code)


if __name__ == "__main__":
    try:
        report(Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]))
    except (OSError, ValueError):
        raise SystemExit("Could not read or write the warm-up report") from None
