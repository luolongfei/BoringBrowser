# SPDX-License-Identifier: GPL-3.0-only
"""One isolated, offline Linux sample with a fixed amount of DOM work."""

import argparse
import asyncio
import json
import os
import platform
import tempfile
import time
from contextlib import AsyncExitStack
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace

from playwright.async_api import async_playwright

from boringbrowser import Driver, resources
from boringbrowser.desktop import browser_options
from tools import headed_benchmark as metrics
from tools import xvfb_metrics

# Do not use blank pages as test cases. Exercise the same page with all engines.
PAGE = (
    """<!doctype html><meta charset="utf-8"><title>Browser test</title><main></main>"""
)
# Evaluate in one execution world. No dependency on data-URL privileges,
# cross-world globals or a particular window's refresh scheduler.
RENDER = """const root=document.querySelector("main");
function render() {
    const ticks=Number(root.dataset.ticks || 0);
    for(let i=0;i<200;i++) root.children[i].textContent='Row '+i+' | '+((i+ticks)%100);
    root.dataset.ticks=String(ticks+1);
}"""
PREP = (
    "() => {"
    + RENDER
    + """
for(let i=0;i<200;i++) root.appendChild(document.createElement("p"));
render();
}"""
)
START = metrics.START.replace("const start =", RENDER + "const start =", 1)
WIDTH, HEIGHT = metrics.VIEWPORT
CGROUP = Path("/sys/fs/cgroup")


def group_cpu():
    fields = (CGROUP / "cpu.stat").read_text().split()
    return int(fields[fields.index("usage_usec") + 1])


def group_anon():
    fields = (CGROUP / "memory.stat").read_text().split()
    return round(int(fields[fields.index("anon") + 1]) / 1048576, 2)


def browser_roots(count):
    # Just one controller, launching one independent process per context.
    children, stats, _ = resources._scan(metrics.PROC)
    (controller,) = children[os.getpid()]
    pids = children[controller]
    if len(pids) != count:
        raise metrics.MeasurementError("wrong_process_count")
    return [SimpleNamespace(pid=p, _pid_start=stats[p][0]) for p in pids]


async def run(args, row):
    headed = args.mode == "desktop"
    native = args.engine in {"bb", "chrome"}
    os.environ["BB_COMPACT_CONTROLLER"] = (
        "1" if args.mode in {"compact", "software"} else "0"
    )
    async with AsyncExitStack() as stack:
        root = stack.enter_context(tempfile.TemporaryDirectory())
        if native:
            driver = await stack.enter_async_context(Driver(root, executable=args.path))
        else:
            pw = await stack.enter_async_context(async_playwright())

        async def open_one(i):
            if native:
                profile = driver.configure(
                    mode="temporary",
                    size=metrics.VIEWPORT,
                    startup={"windowSize": metrics.VIEWPORT},
                    browsing={"disableGpu": args.mode == "software"},
                )
                session = await driver.launch(
                    profile, policy="fixed", headed=headed, full_browser=True
                )
                p = session.page
                if headed:
                    await p.set_viewport_size({"width": WIDTH, "height": HEIGHT})
                ctx = session.context
            else:
                firefox = args.engine == "camoucat"
                engine = pw.firefox if firefox else pw.chromium
                opts = {}
                if not firefox:
                    opts = browser_options(args.path, ())
                    opts["chromium_sandbox"] = True
                    opts["args"].extend(
                        [
                            "--remote-debugging-port=0",
                            "--remote-debugging-address=127.0.0.1",
                        ]
                    )
                ctx = await engine.launch_persistent_context(
                    str(Path(root) / str(i)),
                    executable_path=args.path,
                    headless=not headed,
                    viewport={"width": WIDTH, "height": HEIGHT},
                    timeout=55000,
                    **opts,
                )
                stack.push_async_callback(ctx.close)
                p = ctx.pages[0] if ctx.pages else await ctx.new_page()
            row["version"] = ctx.browser.version
            await p.set_content(PAGE, wait_until="domcontentloaded", timeout=15000)
            await p.evaluate(PREP)
            if not await p.evaluate(
                """() => document.querySelector('main[data-ticks="1"]')?.childElementCount===200"""
            ):
                raise metrics.MeasurementError("initial_render_mismatch")
            if await p.evaluate("() => [innerWidth,innerHeight]") != metrics.VIEWPORT:
                raise metrics.MeasurementError("viewport_mismatch")
            return p

        row["stage"] = "launch"
        started = time.perf_counter()
        cpu = group_cpu()
        async with asyncio.TaskGroup() as group:
            jobs = [group.create_task(open_one(i)) for i in range(args.count)]
        pages = [task.result() for task in jobs]
        row["ready_ms"] = round((time.perf_counter() - started) * 1000, 2)
        row["startup_cpu_ms"] = round((group_cpu() - cpu) / 1000, 2)
        row["stage"] = "settle"
        await asyncio.sleep(1.5)
        roots = browser_roots(args.count)
        (procs, idle, _), (_, total, _) = metrics.trees(
            resources._scan(metrics.PROC), roots, True
        )
        row.update(
            loaded_pss_mib=idle,
            loaded_tree_pss_mib=total,
            loaded_processes=len(procs),
            loaded_anon_mib=group_anon(),
        )
        row["stage"] = "render"
        xvfb = xvfb_metrics.begin() if headed else None
        before = resources._scan(metrics.PROC)
        cpu = group_cpu()
        results = await asyncio.gather(
            *(p.evaluate(START, args.seconds) for p in pages),
            asyncio.sleep(args.seconds),
        )
        cpu = group_cpu() - cpu
        after = resources._scan(metrics.PROC)
        row.update(xvfb_metrics.finish(xvfb))
        metrics.record_resources(row, roots, before, after)
        row.update(
            anon_mib=group_anon(),
            group_cpu_percent=round(cpu / 10000 / (after[2] - before[2]), 2),
            ontime_min=min(r[0] for r in results[:-1]),
        )
        row["stage"] = "verify"
        counts = await asyncio.gather(
            *(
                p.evaluate(
                    "() => [Number(document.querySelector('main').dataset.ticks)-1,document.querySelectorAll('main p').length]"
                )
                for p in pages
            )
        )
        if counts != [[10 * args.seconds, 200]] * args.count:
            raise metrics.MeasurementError("work_mismatch")
        row["stage"] = "close"
    row["stage"] = "done"
    row["success"] = args.count


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("engine", choices=["bb", "chrome", "cloak", "camoucat"])
    ap.add_argument("path")
    ap.add_argument("mode", choices=["desktop", "headless", "compact", "software"])
    ap.add_argument("count", type=int, choices=[1, 4])
    ap.add_argument("trial", type=int)
    ap.add_argument("--seconds", type=int, default=4)
    args = ap.parse_args()
    if (
        os.getuid() == 0
        or (args.mode not in {"headless", "desktop"} and args.engine != "bb")
        or args.seconds < 1
    ):
        ap.error("run as an unprivileged user with a supported configuration")
    row = dict(
        engine=args.engine,
        mode=args.mode,
        attempts=args.count,
        trial=args.trial,
        success=0,
        seconds=args.seconds,
        arch=platform.machine(),
        playwright=version("playwright"),
        stage="init",
    )
    try:
        asyncio.run(run(args, row))
    except Exception as error:
        while isinstance(error, BaseExceptionGroup):
            error = error.exceptions[0]
        row["error"] = metrics.reason(error)
        row["operation"] = (
            str(error).split(":")[0]
            if str(error).startswith(("Page.", "BrowserType.", "BrowserContext."))
            else None
        )
    print(json.dumps(row), flush=True)
    return int(row["success"] != args.count)


if __name__ == "__main__":
    raise SystemExit(main())
