# SPDX-License-Identifier: GPL-3.0-only
"""Cycle independent browsers, then check reuse of a single resident page.

Each phase runs the same offline workload. PSS and CPU cover browser trees only.
Cleanup checks use observed (pid, start time) pairs and never signal processes.
"""

import argparse
import asyncio
import json
import os
import platform
import tempfile
import time
from collections import Counter
from importlib.metadata import version
from pathlib import Path

from boringbrowser import Driver
from tools.benchmark import PAGE, proc_stat, snapshot, summary


class ResidentPageChanged(RuntimeError):
    pass


class WorkloadStalled(RuntimeError):
    pass


def cpu_percent(before, after, duration):
    if not before or not after or before.keys() != after.keys() or duration <= 0:
        return None
    ticks = sum(after.values()) - sum(before.values())
    if ticks < 0:
        return None
    return round(ticks * 100 / os.sysconf("SC_CLK_TCK") / duration, 2)


def remaining_processes(observed, proc=Path("/proc")):
    if not observed:
        return None
    remaining = 0
    for pid, birth in observed:
        try:
            remaining += proc_stat(proc / str(pid))[1] == birth
        except (FileNotFoundError, ProcessLookupError):
            continue
        except (OSError, ValueError, IndexError):
            return None
    return remaining


async def wait_for_exit(observed, grace=5):
    deadline = time.monotonic() + grace
    while (remaining := remaining_processes(observed)) and time.monotonic() < deadline:
        await asyncio.sleep(0.1)
    return remaining


async def measure(sessions, seconds, observed):
    """Take paired CPU samples at one-second intervals. Preserve missed readings."""
    roots = [s.pid for s in sessions]
    samples = []
    before, _, _, start = snapshot(roots)
    observed.update(before or {})
    previous = start
    for index in range(1, seconds + 1):
        await asyncio.sleep(max(0, start + index - time.perf_counter()))
        after, pss, missing, now = snapshot(roots, memory=True)
        observed.update(after or {})
        samples.append(
            dict(
                elapsed=round(now - start, 3),
                processes=len(after) if after else None,
                pss_mib=pss,
                pss_unreadable=missing,
                cpu_percent=cpu_percent(before, after, now - previous),
            )
        )
        before, previous = after, now
    return samples


async def begin(session, previous_ticks):
    async with asyncio.timeout(20):
        if previous_ticks is None:
            await session.context.set_offline(True)
            await session.page.set_content(PAGE, wait_until="load")
        elif await session.page.evaluate("() => ticks") != previous_ticks:
            raise ResidentPageChanged
        # Closing the extra context must leave only the original page and context.
        extra = await session.new_context()
        try:
            await extra.set_offline(True)
            await extra.new_page()
        finally:
            await extra.close()
        await session.page.evaluate("() => {window.timer = setInterval(render,100)}")
        return session


async def check(session, previous_ticks):
    async with asyncio.timeout(10):
        ticks = await session.page.evaluate(
            "() => {clearInterval(window.timer); return ticks}"
        )
        if ticks <= (previous_ticks or 1):
            raise WorkloadStalled
        if session.mode == "resident":
            await session.finish()
        return ticks


async def run(count, rounds, seconds):
    if min(count, rounds, seconds) < 1:
        raise ValueError("positive arguments required")
    failures = Counter()
    launch_times, close_times = [], []
    result = dict(
        workload="local-200-rows-v1",
        os=platform.system(),
        arch=platform.machine(),
        cpus=os.cpu_count(),
        playwright=version("playwright"),
        chromium=None,
        count=count,
        rounds=rounds,
        seconds=seconds,
        attempts=0,
        success=0,
        resident_reuses=0,
        failures=failures,
        temporary=[],
        resident=[],
    )

    async def launch(driver, env):
        start = time.perf_counter()
        async with asyncio.timeout(60):
            session = await driver.launch(env, policy="fixed")
        launch_times.append((time.perf_counter() - start) * 1000)
        result["chromium"] = session.browser.version
        return session

    async def close(session):
        start = time.perf_counter()
        async with asyncio.timeout(45):
            await session.stop()
        close_times.append((time.perf_counter() - start) * 1000)

    async def successful(calls):
        completed = await asyncio.gather(*calls, return_exceptions=True)
        values = []
        for item in completed:
            if isinstance(item, BaseException):
                failures[type(item).__name__] += 1
            else:
                values.append(item)
        return values

    async def phase(driver, mode):
        resident = mode == "resident"
        width = 1 if resident else count
        env = driver.configure(mode=mode) if resident else None
        sessions, previous_ticks, observed = [], None, set()
        identity = None
        for index in range(1, rounds + 1):
            result["attempts"] += width
            row = {"round": index, "attempts": width, "success": 0, "samples": []}
            result[mode].append(row)
            if not sessions:
                offset = len(launch_times)
                sessions = await successful(launch(driver, env) for _ in range(width))
                row["launch_ms"] = summary(launch_times[offset:])
                if resident and sessions:
                    first = sessions[0]
                    identity = (first.id, first.pid, first.page)
            if len({s.pid for s in sessions}) != len(sessions):
                failures["SharedBrowserProcess"] += 1
            if sessions:
                active = await successful(begin(s, previous_ticks) for s in sessions)
                extras = sum(
                    max(len(s.contexts) - 1, len(s.browser.contexts) - 1, 0)
                    for s in sessions
                )
                row["extra_contexts"] = extras
                if extras:
                    failures["UnreleasedContext"] += extras
                row["samples"] = await measure(
                    sessions, seconds if active else 0, observed
                )
                if active:
                    ticks = await successful(check(s, previous_ticks) for s in active)
                    row["success"] = len(ticks)
                    result["success"] += len(ticks)
                    if resident and ticks:
                        current = sessions[0]
                        if (
                            driver.running.get(env) is not current
                            or current.closed.is_set()
                            or (current.id, current.pid, current.page) != identity
                        ):
                            failures["ResidentNotRetained"] += 1
                        elif previous_ticks is not None:
                            result["resident_reuses"] += 1
                        previous_ticks = ticks[0]
            if not resident or index == rounds or failures:
                offset = len(close_times)
                await successful(close(s) for s in sessions)
                row["close_ms"] = summary(close_times[offset:])
                left = await wait_for_exit(observed)
                row["leftovers"] = {
                    "processes": left,
                    "instances": len(driver.running),
                    "temporary_dirs": len(list(driver.store.root.glob("bb-*"))),
                }
                if any(row["leftovers"].values()):
                    failures["CleanupIncomplete"] += 1
                observed.clear()
                sessions = []
            if failures:
                return

    try:
        with tempfile.TemporaryDirectory(prefix="bb-soak-") as root:
            async with Driver(root) as driver:
                result["engine"] = "custom" if driver.executable else "playwright"
                await phase(driver, "temporary")
                if not failures:
                    await phase(driver, "resident")
    except Exception as error:
        failures[type(error).__name__] += 1
    result["launch_ms"] = summary(launch_times)
    result["close_ms"] = summary(close_times)
    result["launches"] = len(launch_times)
    result["closes"] = len(close_times)
    result["ok"] = not failures and result["success"] == (count + 1) * rounds
    return result


async def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--seconds", type=int, default=1)
    args = parser.parse_args(argv)
    if min(vars(args).values()) < 1:
        parser.error("all parameters must be positive")
    result = await run(**vars(args))
    print(json.dumps(result, allow_nan=False, separators=(",", ":")), flush=True)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
