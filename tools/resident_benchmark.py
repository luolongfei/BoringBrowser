# SPDX-License-Identifier: GPL-3.0-only
"""Reuse independent residents with disposable offline contexts.

Active CPU covers the refresh loop, including JPEGs and pacing. PSS is sampled
both before child contexts close and after their routes have been released.
Browser trees exclude the shared Node controller. Its node_cpu_ms is cumulative
from launch. The top-level cpu_ms includes Python and reaped subprocesses.
"""

import argparse
import asyncio
import json
import math
import os
import platform
import tempfile
import time
from contextlib import AsyncExitStack
from importlib.metadata import version
from pathlib import Path

from boringbrowser import Driver
from boringbrowser.resources import cpu_percent, proc_stat, snapshot
from tools.benchmark import PAGE, summary
from tools.controller_benchmark import (
    JPEG_INTERVAL,
    SWITCH,
    controller_pss,
    node_version,
)
from tools.soak import wait_for_exit

# This creates a real loopback listener. No page requests an upstream connection.
PROXY = {"server": "socks5://127.0.0.1:1", "username": "test", "password": "test"}


class CheckFailed(Exception):
    """Only constant invariant names may be printed, never browser exceptions."""


def validate(count, cycles, iterations, interval):
    if (
        not 1 <= count <= 4
        or not 1 <= cycles <= 1000
        or not 1 <= iterations <= 10000
        or not math.isfinite(interval)
        or not 0 <= interval <= 60
        or cycles * iterations * interval > 21600
    ):
        raise ValueError(
            "count 1–4, cycles 1–1000, iterations 1–10000, interval 0–60 seconds, "
            "at most six hours of scheduled intervals"
        )


def controller_ticks(node):
    if node is not None:
        pid, birth = node
        try:
            parent, start, ticks = proc_stat(Path("/proc") / str(pid))
            if (parent, start) == (os.getpid(), birth):
                return {node: ticks}
        except (OSError, IndexError, ValueError):
            pass
    return None


def read(sessions, node, observed, *, memory=True):
    # Read both CPU counters before walking potentially large smaps files.
    controller = controller_ticks(node)
    tree, pss, missing, now = snapshot([s.pid for s in sessions], memory=memory)
    if tree and not all((s.pid, s._pid_start) in tree for s in sessions):
        tree = pss = missing = None
    observed.update(tree or {})
    return (tree, controller, now), dict(
        processes=len(tree) if tree else None,
        pss_mib=pss,
        pss_unreadable=missing,
        node_pss_mib=controller_pss(node) if controller and memory else None,
        node_cpu_ms=(
            round(controller[node] * 1000 / os.sysconf("SC_CLK_TCK"), 2)
            if controller
            else None
        ),
    )


async def exercise(page, iterations, interval):
    spans = []
    for tick in range(1, iterations + 1):
        start = time.perf_counter()
        rows = await page.evaluate(
            "() => {render(); return Array.from(root.children, el => el.textContent)}"
        )
        spans.append((time.perf_counter() - start) * 1000)
        if rows != [f"Row {i} | {(i + tick) % 100}" for i in range(200)]:
            raise CheckFailed("UnexpectedDOM")
        if tick % JPEG_INTERVAL == 0 or tick == iterations:
            jpeg = await page.screenshot(type="jpeg", quality=50)
            if not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
                raise CheckFailed("InvalidJPEG")
        await asyncio.sleep(max(0, interval - (time.perf_counter() - start)))
    return spans


async def launch(driver, index):
    env = driver.configure(mode="resident", policy="fixed")
    session = await driver.launch(env, ignore_urls=True)
    await session.context.set_offline(True)
    page = session.page
    await page.set_content(f"<main>resident {index}</main>")
    return session, (session.id, session.pid, page, await page.content())


async def verify(driver, owners, listeners):
    # Context close schedules route release on the driver.
    await asyncio.gather(*driver.tasks)
    if len(driver.running) != len(owners):
        raise CheckFailed("ResidentChanged")
    for session, identity in owners:
        await session.finish()
        if (
            driver.running.get(session.env) is not session
            or session.closed.is_set()
            or (session.id, session.pid, session.page, await session.page.content())
            != identity
        ):
            raise CheckFailed("ResidentChanged")
        if (
            session.contexts != {"default": session.context}
            or session.browser.contexts != [session.context]
            or session.context.pages != [session.page]
        ):
            raise CheckFailed("UnreleasedContext")
        if session.routes:
            raise CheckFailed("UnreleasedRoute")
    if any(listener.is_serving() for listener in listeners):
        raise CheckFailed("UnreleasedListener")


async def cycle(driver, owners, node, observed, iterations, interval):
    started = time.perf_counter()
    sessions = [s for s, _ in owners]
    pages, listeners = [], []
    async with AsyncExitStack() as stack:
        for session in sessions:
            await session.checkpoint()
            child = await session.new_context(proxy=PROXY)
            stack.push_async_callback(child.close)
            await child.set_offline(True)
            if len(session.routes) != 1:
                raise CheckFailed("MissingListener")
            (route,) = session.routes.values()
            if not route.server.is_serving():
                raise CheckFailed("MissingListener")
            listeners.append(route.server)
            page = await child.new_page()
            await page.set_content(PAGE, wait_until="load")
            pages.append(page)

        (tree, controller, start), _ = read(sessions, node, observed, memory=False)
        results = await asyncio.gather(
            *(exercise(page, iterations, interval) for page in pages),
            return_exceptions=True,
        )
        for spans in results:
            if isinstance(spans, BaseException):
                raise spans
        (after, current, end), active = read(sessions, node, observed)
        active.update(
            sample_seconds=round(end - start, 4),
            cpu_percent=cpu_percent(tree, after, end - start),
            node_cpu_percent=cpu_percent(controller, current, end - start),
        )
    await verify(driver, owners, listeners)
    _, retained = read(sessions, node, observed)
    return dict(
        elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
        roundtrip_ms=summary([ms for spans in results for ms in spans]),
        active=active,
        retained=retained,
    )


async def run(count=1, cycles=3, iterations=60, interval=0.05):
    validate(count, cycles, iterations, interval)
    result = dict(
        workload="resident-offline-200-rows-jpeg-v1",
        os=platform.system(),
        arch=platform.machine(),
        cpus=os.cpu_count(),
        playwright=version("playwright"),
        node=node_version(),
        mode="compact" if os.environ.get(SWITCH) == "1" else "default",
        count=count,
        cycles=cycles,
        iterations=iterations,
        interval=interval,
        attempts=0,
        success=0,
        samples=[],
        failures=[],
    )
    observed = set()
    started = time.perf_counter()
    cpu = sum(os.times()[:4])
    driver = None
    stage = "launch"
    try:
        with tempfile.TemporaryDirectory(prefix="bb-resident-") as root:
            before = snapshot([os.getpid()])[0]
            driver = Driver(root, external_cdp=True)
            async with (
                asyncio.timeout(120 + cycles * (60 + iterations * (interval + 0.1))),
                driver,
            ):
                runtime = snapshot([os.getpid()])[0]
                added = set(runtime or ()) - set(before or ())
                node = added.pop() if before and len(added) == 1 else None
                if node:
                    observed.add(node)
                async with asyncio.timeout(60):
                    owners = [await launch(driver, i) for i in range(count)]
                sessions = [s for s, _ in owners]
                if len({s.pid for s in sessions}) != count:
                    raise CheckFailed("SharedBrowserProcess")
                result.update(
                    engine="custom" if driver.executable else "playwright",
                    chromium=sessions[0].browser.version,
                    ready_ms=round((time.perf_counter() - started) * 1000, 2),
                )
                _, result["baseline"] = read(sessions, node, observed)
                for index in range(1, cycles + 1):
                    stage = f"cycle_{index}"
                    result["attempts"] += count
                    async with asyncio.timeout(60 + iterations * (interval + 0.1)):
                        row = await cycle(
                            driver, owners, node, observed, iterations, interval
                        )
                    result["samples"].append({"cycle": index, **row})
                    result["success"] += count
                stage = "cleanup"
                async with asyncio.timeout(45):
                    for session in sessions:
                        await session.stop()
                    if driver.running:
                        raise CheckFailed("UnreleasedResident")
    except Exception as error:
        reason = str(error) if isinstance(error, CheckFailed) else type(error).__name__
        result["failures"].append({"stage": stage, "reason": reason})

    left = dict(
        instances=len(driver.running) if driver else None,
        processes=await wait_for_exit(observed),
    )
    if any(left.values()):
        result["failures"].append({"stage": "cleanup", "reason": "CleanupIncomplete"})
    success = result["success"]
    result.update(
        leftovers=left,
        elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
        cpu_ms=round((sum(os.times()[:4]) - cpu) * 1000, 2),
        success_rate=success / (count * cycles),
        refreshes=success * iterations,
        screenshots=success * math.ceil(iterations / JPEG_INTERVAL),
        ok=not result["failures"] and success == count * cycles,
    )
    result["metrics_complete"] = (
        result["ok"]
        and left["processes"] is not None
        and None not in result["baseline"].values()
        and all(
            None not in sample[stage].values()
            for sample in result["samples"]
            for stage in ("active", "retained")
        )
    )
    return result


async def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--cycles", type=int, default=3)
    parser.add_argument("--iterations", type=int, default=60)
    parser.add_argument(
        "--interval", type=float, default=0.05, help="seconds per refresh"
    )
    args = parser.parse_args(argv)
    try:
        result = await run(**vars(args))
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, allow_nan=False, separators=(",", ":")), flush=True)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
