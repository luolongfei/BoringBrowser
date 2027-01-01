# SPDX-License-Identifier: GPL-3.0-only
"""Measure fixed DOM work and form/tab cycles in one offline Linux container."""

import argparse
import asyncio
import json
import os
import platform
import statistics
import tempfile
import time
from contextlib import AsyncExitStack
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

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
NATIVE = {"bb", "candidate", "chrome", "pgo"}
CHILD = "data:text/html;charset=utf-8," + quote(
    '<!DOCTYPE html><title>Details</title><input id="filter"><main></main>'
)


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


def role_costs(roots, before, after):
    """Attribute stable Chromium processes only. Never export command lines."""
    start, end = (metrics.trees(t, roots)[0][0] for t in (before, after))
    if start.keys() != end.keys():
        return None
    groups = {}
    for pid, birth in end:
        path = metrics.PROC / str(pid)
        try:
            args = (path / "cmdline").read_bytes().replace(b"\0", b" ").split()
            role = "other"
            if pid in {p.pid for p in roots}:
                role = "browser"
            for kind in ["renderer", "gpu-process", "utility", "zygote"]:
                if f"--type={kind}".encode() in args:
                    role = kind
            lines = (path / "smaps_rollup").read_text().splitlines()
            if resources.proc_stat(path)[1] != birth:
                return None
            memory = {
                line.split(":")[0]: int(line.split()[1])
                for line in lines
                if line.startswith(("Pss:", "Pss_Anon:", "Pss_File:"))
            }
            entry = groups.setdefault(
                role, dict(count=0, pss_kib=0, anon_kib=0, file_kib=0, cpu_ticks=0)
            )
            entry["count"] += 1
            entry["pss_kib"] += memory["Pss"]
            entry["file_kib"] += memory["Pss_File"]
            entry["anon_kib"] += memory["Pss_Anon"]
            entry["cpu_ticks"] += end[pid, birth] - start[pid, birth]
        except (KeyError, OSError, IndexError, ValueError):
            return None
    for entry in groups.values():
        entry["cpu_percent"] = round(
            100
            * entry.pop("cpu_ticks")
            / os.sysconf("SC_CLK_TCK")
            / (after[2] - before[2]),
            2,
        )
    return groups


async def check_isolation(page, on_demand):
    """Check an out-of-process iframe on two reserved, locally fulfilled sites."""

    async def respond(route):
        body = (
            '<iframe src="http://child.test/"></iframe>'
            if route.request.url == "http://parent.test/"
            else "<p>child</p>"
        )
        await route.fulfill(content_type="text/html", body=body)

    cdp = await page.context.browser.new_browser_cdp_session()
    try:
        args = (await cdp.send("Browser.getBrowserCommandLine"))["arguments"]
        flags = {a.split("=", 1)[0] for a in args}
        disabled = [s for s in args if s.startswith("--disable-features=")]
        if (
            "--enable-automation" not in flags
            or flags
            & {
                "--no-sandbox",
                "--single-process",
                "--ignore-certificate-errors",
                "--disable-site-isolation-trials",
            }
            or len(disabled) != 1
            or (
                "SpareRendererForSitePerProcess"
                in disabled[0].split("=", 1)[1].split(",")
            )
            != on_demand
        ):
            raise metrics.MeasurementError("unsafe_or_wrong_switches")
        await page.route("http://*.test/**", respond)
        await page.goto("http://parent.test/", timeout=10000)
        if await page.evaluate("navigator.webdriver") is not True:
            raise metrics.MeasurementError("automation_marker_missing")
        targets = (await cdp.send("Target.getTargets"))["targetInfos"]
        if not any(
            t["type"] == "iframe" and t["url"] == "http://child.test/" for t in targets
        ):
            raise metrics.MeasurementError("isolated_frame_missing")
    finally:
        await cdp.detach()


async def form_cycles(page, cycles):
    """Keep a draft in one tab while opening and closing a second one."""
    await page.evaluate("""() => {
        const input = document.createElement('input');
        input.id = 'draft';
        document.body.prepend(input);
    }""")
    await page.fill("#draft", "keep this draft")
    timings = []
    for index in range(cycles):
        started = time.perf_counter()
        child = await page.context.new_page()
        try:
            await child.goto(CHILD, wait_until="domcontentloaded", timeout=10000)
            await child.fill("#filter", str(index))
            await child.evaluate(PREP)
            if (
                await child.input_value("#filter") != str(index)
                or await child.locator("main p").count() != 200
            ):
                raise metrics.MeasurementError("details_mismatch")
        finally:
            await child.close()
        if (
            page.context.pages != [page]
            or await page.input_value("#draft") != "keep this draft"
        ):
            raise metrics.MeasurementError("form_or_target_lost")
        timings.append((time.perf_counter() - started) * 1000)
    return timings


def total_pss(row):
    driver = row["driver_tree_pss_mib"]
    display = row["xvfb_pss_mib"] if row["mode"] == "desktop" else 0
    return None if None in (driver, display) else round(driver + display, 2)


async def run(args, row):
    headed = args.mode == "desktop"
    native = args.engine in NATIVE
    os.environ["BB_ON_DEMAND_RENDERER"] = "1" if args.on_demand else "0"
    async with AsyncExitStack() as stack:
        root = stack.enter_context(tempfile.TemporaryDirectory())
        begin = time.perf_counter()
        if native:
            driver = await stack.enter_async_context(Driver(root, executable=args.path))
        else:
            pw = await stack.enter_async_context(async_playwright())
        row["controller_ms"] = round((time.perf_counter() - begin) * 1000, 2)

        async def open_one(i):
            if native:
                profile = driver.configure(
                    mode="temporary",
                    size=metrics.VIEWPORT,
                    startup={"windowSize": metrics.VIEWPORT},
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
            row["stage"] = "navigate"
            await p.goto(
                "data:text/html;charset=utf-8," + quote(PAGE),
                wait_until="commit",
                timeout=15000,
            )
            await p.wait_for_load_state("domcontentloaded", timeout=15000)
            row["stage"] = "prime"
            await p.evaluate(PREP)
            row["stage"] = "dimensions"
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
        row["cold_ready_ms"] = round((time.perf_counter() - begin) * 1000, 2)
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
        if not headed:
            row["metrics_complete"] = all(
                row[key] is not None
                for key in (
                    "pss_mib",
                    "driver_tree_pss_mib",
                    "cpu_percent",
                    "driver_tree_cpu_percent",
                )
            )
        row.update(
            total_pss_mib=total_pss(row),
            anon_mib=group_anon(),
            group_cpu_percent=round(cpu / 10000 / (after[2] - before[2]), 2),
            ontime_min=min(r[0] for r in results[:-1]),
        )
        if args.engine != "camoucat":
            row["roles"] = role_costs(roots, before, after)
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
        row["stage"] = "tabs"
        started = time.perf_counter()
        cpu = group_cpu()
        batches = await asyncio.gather(*(form_cycles(p, args.cycles) for p in pages))
        elapsed = time.perf_counter() - started
        tab_cpu = group_cpu() - cpu
        durations = [t for batch in batches for t in batch]
        row.update(
            tab_cycles=len(durations),
            tab_batch_ms=round(1000 * elapsed, 2),
            tab_cpu_ms=round(tab_cpu / 1000, 2),
            tab_median_ms=round(statistics.median(durations), 2),
            tab_max_ms=round(max(durations), 2),
        )
        if not args.trial and native:
            row["stage"] = "isolation"
            await check_isolation(pages[0], args.on_demand)
            row["isolated_frame"] = True
        row["stage"] = "close"
        closing = time.perf_counter()
    row["close_ms"] = round((time.perf_counter() - closing) * 1000, 2)
    row["stage"] = "done"
    row["success"] = args.count


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("engine", choices=sorted(NATIVE | {"cloak", "camoucat"}))
    ap.add_argument("path")
    ap.add_argument("mode", choices=["desktop", "headless"])
    ap.add_argument("count", type=int, choices=[1, 4])
    ap.add_argument("trial", type=int)
    ap.add_argument("--seconds", type=int, default=4)
    ap.add_argument("--cycles", type=int, choices=range(1, 9), default=4)
    ap.add_argument("--on-demand", action="store_true")
    args = ap.parse_args()
    if (
        os.getuid() == 0
        or (args.on_demand and args.engine not in NATIVE)
        or args.seconds < 1
    ):
        ap.error("run as an unprivileged user with a supported configuration")
    row = dict(
        engine=args.engine,
        on_demand=args.on_demand,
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
        for token in [
            "TypeError",
            "ReferenceError",
            "SyntaxError",
            "is null",
            "Execution context was destroyed",
            "Protocol error",
            "Target closed",
            "not supported",
            "not a function",
        ]:
            if token in str(error):
                row["reason"] = token
                break
        row["operation"] = (
            str(error).split(":")[0]
            if str(error).startswith(("Page.", "BrowserType.", "BrowserContext."))
            else None
        )
    print(json.dumps(row), flush=True)
    return int(row["success"] != args.count)


if __name__ == "__main__":
    raise SystemExit(main())
