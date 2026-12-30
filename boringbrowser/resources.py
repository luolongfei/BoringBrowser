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
    return _tree(_scan(proc), roots, memory, proc, expected)


def _scan(proc):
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
    return children, stats, time.perf_counter()


def _tree(index, roots, memory, proc, expected):
    children, stats, sampled_at = index
    if not set(roots) <= stats.keys():
        return None, None, None, time.perf_counter()
    if expected is not None and (
        expected[0] not in roots or stats[expected[0]][0] != expected[1]
    ):
        return None, None, None, time.perf_counter()
    pending = list(roots)
    samples = {}
    missing = 0
    pss = 0
    while pending:
        pid = pending.pop()
        birth, ticks = stats[pid]
        if (pid, birth) in samples:
            continue
        pending.extend(children.get(pid, ()))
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


class Sampler:
    """Share only in-flight stat reads within one driver and sampling phase."""

    def __init__(self, proc=Path("/proc")):
        self.proc = proc
        self._pending = {}

    async def capture(self, pid, *, expected=None):
        check(sys.platform == "linux", "resources_unavailable", 422)
        memory = expected is not None
        task = self._pending.get(memory)
        if task is None or task.done():
            task = asyncio.create_task(asyncio.to_thread(_scan, self.proc))
            self._pending[memory] = task

            def discard(done):
                if self._pending.get(memory) is done:
                    del self._pending[memory]
                if not done.cancelled():
                    done.exception()

            task.add_done_callback(discard)
        index = await asyncio.shield(task)
        # Only this tree's counters leave the probe. Read smaps off the event loop.
        if memory:
            return await asyncio.to_thread(
                _tree, index, [pid], True, self.proc, expected
            )
        return _tree(index, [pid], False, self.proc, None)


async def sample(pid, birth, closed, sampler=None):
    check(birth is not None, "resources_unavailable", 422)
    sampler = sampler or Sampler()
    identity = (pid, birth)
    before, _, _, started = await sampler.capture(pid)
    check(before and identity in before, "resources_unavailable", 422)
    try:
        await asyncio.wait_for(closed.wait(), 0.5)
    except TimeoutError:
        pass
    check(not closed.is_set(), "not_running", 409)
    after, pss, _, ended = await sampler.capture(pid, expected=identity)
    check(after and identity in after, "resources_unavailable", 422)
    duration = ended - started
    return dict(
        processes=len(after),
        pssMiB=pss,
        cpuPercent=cpu_percent(before, after, duration),
        sampleMs=round(duration * 1000),
    )
