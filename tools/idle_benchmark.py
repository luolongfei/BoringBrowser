# SPDX-License-Identifier: GPL-3.0-only
"""Measure the driver tree across controller release and offline relaunch."""

import argparse
import asyncio
import json
import math
import os
import platform
import tempfile
import time
from importlib.metadata import version

from boringbrowser import Driver
from tools.benchmark import PAGE, snapshot, summary
from tools.soak import wait_for_exit


def sample(row, stage):
    processes, pss, missing, _ = snapshot([os.getpid()], memory=True)
    row[stage] = dict(
        processes=len(processes) if processes else None,
        pss_mib=pss,
        pss_unreadable=missing,
    )
    return set(processes or ())


async def load(driver, row, stage):
    started = time.perf_counter()
    async with asyncio.timeout(60):
        async with await driver.launch(policy="fixed") as session:
            await session.context.set_offline(True)
            await session.page.set_content(PAGE, wait_until="load")
            await session.page.wait_for_selector(
                'main[data-ticks="1"] p:last-child', state="attached"
            )
            ready = time.perf_counter()
            sample(row, stage)
            row[stage]["ready_ms"] = round((ready - started) * 1000, 2)
            return session.browser.version


async def cycle(result, row, idle_seconds):
    started = time.perf_counter()
    # os.times includes CPU for children reaped before the final sample.
    cpu = sum(os.times()[:4])
    with tempfile.TemporaryDirectory(prefix="bb-idle-") as root:
        async with Driver(root, idle_seconds=idle_seconds) as driver:
            result["engine"] = "custom" if driver.executable else "playwright"
            initial = sample(row, "baseline")
            result["chromium"] = await load(driver, row, "running")
            closed = time.perf_counter()
            observed = sample(row, "closed") - initial
            if driver.pw is None or driver.running:
                raise RuntimeError("expected only the idle controller")
            async with asyncio.timeout(idle_seconds + 10):
                while driver.pw is not None or driver._transition is not None:
                    await asyncio.sleep(0.02)
                if observed and await wait_for_exit(observed) != 0:
                    raise ChildProcessError("controller still running")
            row["idle_wait_ms"] = round((time.perf_counter() - closed) * 1000, 2)
            sample(row, "idle")
            before, after = row["closed"]["pss_mib"], row["idle"]["pss_mib"]
            row["released_mib"] = (
                round(before - after, 2) if None not in (before, after) else None
            )
            await load(driver, row, "restarted")
    row["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 2)
    row["cpu_ms"] = round((sum(os.times()[:4]) - cpu) * 1000, 2)


async def run(rounds=3, idle_seconds=1.0):
    if rounds < 1 or not math.isfinite(idle_seconds) or idle_seconds <= 0:
        raise ValueError("positive finite parameters required")
    result = dict(
        workload="local-200-rows-v1",
        scope="python-driver-and-descendants",
        os=platform.system(),
        arch=platform.machine(),
        playwright=version("playwright"),
        idle_seconds=idle_seconds,
        rounds=rounds,
        success=0,
        samples=[],
        failure=None,
    )
    released = []
    for index in range(1, rounds + 1):
        row = {"round": index}
        result["samples"].append(row)
        try:
            await cycle(result, row, idle_seconds)
        except Exception as error:
            result["failure"] = type(error).__name__
            break
        result["success"] += 1
        if row["released_mib"] is not None:
            released.append(row["released_mib"])
    result["released_mib"] = summary(released)
    result["ok"] = result["success"] == rounds
    return result


async def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--idle-seconds", type=float, default=1.0)
    args = parser.parse_args(argv)
    result = await run(**vars(args))
    print(json.dumps(result, allow_nan=False, separators=(",", ":")), flush=True)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
