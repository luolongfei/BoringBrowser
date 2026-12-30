# SPDX-License-Identifier: GPL-3.0-only
"""On-demand measurements of one verified Linux browser process tree."""

import asyncio
import os
import sys
import time
from collections import defaultdict
from pathlib import Path

from .settings import check


def proc_stat(path):
    # /proc/<pid>/stat field 2 (comm) can contain spaces and parentheses.
    fields = (path / "stat").read_bytes().rsplit(b") ", 1)[1].split()
    if fields[0] in (b"Z", b"X", b"x"):
        raise ProcessLookupError("Process has exited")
    return int(fields[1]), int(fields[19]), int(fields[11]) + int(fields[12])


def snapshot(roots, memory=False, proc=Path("/proc"), *, expected=None):
    """Aggregate the browser roots and descendants, never partial PSS."""
    if sys.platform != "linux" or not roots:
        return None, None, None, time.perf_counter()
    children = defaultdict(list)
    stats = {}
    for path in proc.glob("[0-9]*"):
        try:
            parent, birth, ticks = proc_stat(path)
        except (OSError, IndexError, ValueError):
            continue
        if not path.name.isdecimal():
            continue
        pid = int(path.name)
        children[parent].append(pid)
        stats[pid] = (birth, ticks)
    if not set(roots) <= stats.keys():
        return None, None, None, time.perf_counter()
    if expected is not None and stats[expected[0]][0] != expected[1]:
        return None, None, None, time.perf_counter()
    sampled_at = time.perf_counter()
    pending = list(roots)
    samples = {}
    missing = 0
    pss = 0
    while pending:
        pid = pending.pop()
        birth, ticks = stats[pid]
        if (pid, birth) in samples:
            continue
        pending.extend(children[pid])
        samples[pid, birth] = ticks
        if memory:
            path = proc / str(pid)
            try:
                lines = (path / "smaps_rollup").read_bytes().splitlines()
                kb = int(
                    next(line for line in lines if line.startswith(b"Pss:")).split()[1]
                )
                if proc_stat(path)[1] != birth:
                    raise ValueError("pid changed")
                pss += kb
            except (OSError, ValueError, IndexError, StopIteration):
                missing += 1
    # The browser can exit while its descendants' memory is being read.
    if expected is not None and process_start(expected[0], proc) != expected[1]:
        return None, None, None, time.perf_counter()
    return (
        samples,
        round(pss / 1024, 2) if memory and not missing else None,
        missing,
        sampled_at,
    )


def cpu_percent(before, after, duration):
    if not before or not after or before.keys() != after.keys() or duration <= 0:
        return None
    ticks = sum(after.values()) - sum(before.values())
    if ticks < 0:
        return None
    return round(ticks * 100 / os.sysconf("SC_CLK_TCK") / duration, 2)


def process_start(pid, proc=Path("/proc")):
    # Capture the launch identity once. Never treat a reused PID as a browser.
    if sys.platform == "linux" and type(pid) is int and pid > 0:
        try:
            return proc_stat(proc / str(pid))[1]
        except (OSError, ValueError, IndexError):
            pass
    return None


async def sample(pid, birth, closed):
    check(birth is not None, "resources_unavailable", 422)
    identity = (pid, birth)
    before, _, _, started = await asyncio.to_thread(snapshot, [pid])
    check(before and identity in before, "resources_unavailable", 422)
    try:
        await asyncio.wait_for(closed.wait(), 0.5)
    except TimeoutError:
        pass
    check(not closed.is_set(), "not_running", 409)
    after, pss, _, ended = await asyncio.to_thread(
        snapshot, [pid], memory=True, expected=identity
    )
    check(after and identity in after, "resources_unavailable", 422)
    duration = ended - started
    return dict(
        processes=len(after),
        pssMiB=pss,
        cpuPercent=cpu_percent(before, after, duration),
        sampleMs=round(duration * 1000),
    )
