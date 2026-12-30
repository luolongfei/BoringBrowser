# SPDX-License-Identifier: GPL-3.0-only
"""Compare private Playwright controller heaps on an offline Chromium workload."""

import argparse
import asyncio
import json
import os
import platform
import re
import subprocess
import tempfile
import time
from importlib.metadata import version
from pathlib import Path

from boringbrowser import Driver
from boringbrowser.controller import compute_driver_executable
from boringbrowser.resources import proc_stat, snapshot
from tools.benchmark import PAGE

REFRESHES = 180
JPEG_INTERVAL = 60
SWITCH = "BB_COMPACT_CONTROLLER"


def node_version():
    try:
        result = subprocess.run(
            [compute_driver_executable()[0], "--version"],
            capture_output=True,
            check=True,
            timeout=5,
        ).stdout.strip()
        if re.fullmatch(rb"v\d+\.\d+\.\d+", result):
            return result.decode()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def controller_pss(identity, proc=Path("/proc")):
    # A subtree rooted at Node would count Chromium too.
    pid, birth = identity
    path = proc / str(pid)
    try:
        lines = (path / "smaps_rollup").read_bytes().splitlines()
        kb = int(next(line for line in lines if line.startswith(b"Pss:")).split()[1])
        if proc_stat(path)[:2] == (os.getpid(), birth):
            return round(kb / 1024, 2)
    except (OSError, ValueError, IndexError, StopIteration):
        pass
    return None


async def open_page(driver):
    session = await driver.launch(policy="fixed")
    await session.context.set_offline(True)
    await session.page.set_content(PAGE, wait_until="load")
    return session


async def exercise(page):
    for tick in range(1, REFRESHES + 1):
        rows = await page.evaluate(
            "() => {render(); return Array.from(root.children, el => el.textContent)}"
        )
        if rows != [f"Row {i} | {(i + tick) % 100}" for i in range(200)]:
            raise ValueError("unexpected DOM")
        if tick % JPEG_INTERVAL == 0:
            jpeg = await page.screenshot(type="jpeg", quality=50)
            if not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
                raise ValueError("invalid screenshot")


async def measure(driver, row, started, before):
    # The private controller starts when entering Driver, before any browsers.
    children = set(snapshot([os.getpid()])[0] or ()) - set(before or ())
    results = await asyncio.gather(
        *(open_page(driver) for _ in range(row["attempts"])), return_exceptions=True
    )
    sessions = [s for s in results if not isinstance(s, BaseException)]
    row["failures"] = [
        type(s).__name__ for s in results if isinstance(s, BaseException)
    ]
    if not sessions:
        return
    ready = time.perf_counter()
    row["ready_ms"] = round((ready - started) * 1000, 2)
    row["chromium"] = sessions[0].browser.version
    checked = await asyncio.gather(
        *(exercise(s.page) for s in sessions), return_exceptions=True
    )
    row["work_ms"] = round((time.perf_counter() - ready) * 1000, 2)
    row["failures"].extend(type(exc).__name__ for exc in checked if exc is not None)
    tree, pss, missing, _ = snapshot([os.getpid()], memory=True)
    row.update(
        processes=len(tree) if tree else None,
        pss_mib=pss,
        pss_unreadable=missing,
    )
    if before and len(children) == 1 and tree:
        (identity,) = children
        if identity in tree:
            row["node_pss_mib"] = controller_pss(identity)
            row["node_cpu_ms"] = round(
                tree[identity] * 1000 / os.sysconf("SC_CLK_TCK"), 2
            )
    row["success"] = row["attempts"] - len(row["failures"])


async def run(count, compact):
    row = dict(
        mode="compact" if compact else "default",
        attempts=count,
        success=0,
        failures=[],
        chromium=None,
        ready_ms=None,
        work_ms=None,
        processes=None,
        pss_mib=None,
        pss_unreadable=None,
        node_pss_mib=None,
        node_cpu_ms=None,
    )
    before = snapshot([os.getpid()])[0]
    old = os.environ.get(SWITCH)
    started = time.perf_counter()
    cpu = sum(os.times()[:4])
    try:
        os.environ[SWITCH] = "1" if compact else "0"
        with tempfile.TemporaryDirectory(prefix="bb-controller-bench-") as root:
            async with asyncio.timeout(90), Driver(root, external_cdp=True) as driver:
                await measure(driver, row, started, before)
    except Exception as error:
        row["failures"].append(type(error).__name__)
        row["success"] = 0
    finally:
        if old is None:
            os.environ.pop(SWITCH, None)
        else:
            os.environ[SWITCH] = old
    row["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 2)
    row["cpu_ms"] = round((sum(os.times()[:4]) - cpu) * 1000, 2)
    row["success_rate"] = row["success"] / count
    return row


async def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--count", type=int, default=1)
    args = parser.parse_args(argv)
    if min(args.rounds, args.count) < 1:
        parser.error("all parameters must be positive")
    metadata = dict(
        workload="offline-200-rows-jpeg-v1",
        refreshes=REFRESHES,
        screenshots=REFRESHES // JPEG_INTERVAL,
        rounds=args.rounds,
        os=platform.system(),
        arch=platform.machine(),
        cpus=os.cpu_count(),
        python=platform.python_version(),
        playwright=version("playwright"),
        node=node_version(),
        engine="custom" if os.environ.get("BB_CHROME") else "playwright",
    )
    for index in range(1, args.rounds + 1):
        for compact in (False, True) if index % 2 else (True, False):
            result = await run(args.count, compact)
            print(json.dumps({**metadata, "round": index, **result}), flush=True)
            if result["failures"]:
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
