# SPDX-License-Identifier: GPL-3.0-only
"""Summarize the full Chromium CI matrix without gating the benchmark job."""

import argparse
import json
from itertools import product
from pathlib import Path

WINDOWS = dict(
    round=range(1, 5),
    attempts=(1, 4, 8),
    mode=("headed", "headless"),
    workload=("blank-idle", "local-200-rows-v1"),
)
TABS = dict(round=range(1, 4), tabs=(1, 5, 10))


def samples(path, axes):
    remaining = set(product(*axes.values()))
    expected = len(remaining)
    rows, skipped = [], 0
    try:
        with path.open("rb") as source:
            for line in source:
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    # A duplicate cannot stand in for a missing matrix entry.
                    remaining.remove(tuple(row[k] for k in axes))
                except (KeyError, TypeError, ValueError, RecursionError):
                    skipped += 1
                    continue
                rows.append(row)
    except OSError:
        return rows, expected, " (unreadable file)"
    return rows, expected, f" ({skipped} ignored)" if skipped else ""


def on_time(row):
    if row.get("target_seconds") != 5 or row.get("updates_target") != 50:
        return False
    if "tabs" in row:
        return (
            row.get("success") == 1
            and row.get("updates_at_deadline") == row.get("updates") == 50
            and row.get("background_updates") == 0
        )
    target = 50 * row["attempts"]
    return (
        row.get("success") == row["attempts"]
        and row.get("updates_ontime_min") == 50
        and row.get("updates_ontime_sum") == row.get("updates_sum") == target
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("windows", type=Path)
    parser.add_argument("tabs", type=Path)
    args = parser.parse_args(argv)
    print("### Full Chromium benchmark\n")
    print(
        "| Scenario | Groups | Ready | Start failed | Complete metrics | On time (active) |"
    )
    print("| --- | ---: | ---: | ---: | ---: | ---: |")
    for name, path, axes in (
        ("Browsers", args.windows, WINDOWS),
        ("Tab stages", args.tabs, TABS),
    ):
        rows, expected, note = samples(path, axes)
        ready = failed = 0
        for row in rows:
            if axes is TABS:
                # Only the first stage opens a browser. Xvfb can fail before launch.
                if row["tabs"] == 1:
                    ready += "first_ready_ms" in row
                    failed += row.get("failure_stage") == "launch"
            else:
                count = row.get("ready")
                if type(count) is int and 0 <= count <= row["attempts"]:
                    ready += count
                    failed += row["attempts"] - count
        complete = sum(r.get("metrics_complete") is True for r in rows)
        timely = sum(on_time(r) for r in rows if r.get("workload") != "blank-idle")
        active = expected if axes is TABS else expected // 2
        print(
            f"| {name} | {len(rows)}/{expected}{note} | {ready} | {failed} | "
            f"{complete}/{expected} | {timely}/{active} |"
        )
    print("\nLaunches count reported attempts only. Each tab round opens one browser.")
    print("On time means every active page finished 50 updates within five seconds.")


if __name__ == "__main__":
    main()
