# SPDX-License-Identifier: GPL-3.0-only
"""Build a subset of the final target first so cache health is visible mid-run."""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from objects import SAFE_OBJECT, fingerprint, select
from warm_report import cache_stats


def sample(root, jobs):
    report = root / "report"
    names = (report / "targets.txt").read_text().splitlines()
    if fingerprint(names) != (report / "objects.sha256").read_text().strip():
        raise ValueError("Expected the verified full object list")
    targets = select(names, "sample")
    if not all(SAFE_OBJECT.fullmatch(item) for item in targets):
        raise ValueError("Invalid object path")
    # Same output directory, manifest, cache and flags as the following chrome build.
    # Totals for that build must include the sample.
    started = time.monotonic()
    subprocess.run(
        ["autoninja", "-C", "out/BB", "-j", str(jobs), *targets],
        cwd=root / "src",
        check=True,
    )
    elapsed = time.monotonic() - started
    stats = report / "link-sample.tsv"
    with stats.open("wb") as output:
        subprocess.run(["ccache", "--print-stats"], stdout=output, check=True)
    result = dict(
        selected=len(targets),
        elapsed_seconds=round(elapsed, 2),
        available_bytes=shutil.disk_usage(root).free,
        ccache=cache_stats(stats),
    )
    payload = json.dumps(result)
    (report / "link-sample.json").write_text(payload + "\n")
    print(payload, flush=True)


if __name__ == "__main__":
    sample(Path(os.environ["BB_BUILD_ROOT"]), int(os.getenv("BB_JOBS", "4")))
