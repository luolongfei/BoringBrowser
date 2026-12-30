# SPDX-License-Identifier: GPL-3.0-only
"""Compare full Chromium with and without desktop windows on isolated Linux Xvfb."""

import argparse
import asyncio
import ctypes as c
import json
import os
import platform
import tempfile
import time
from importlib.metadata import version
from pathlib import Path

from playwright.async_api import Error as PlaywrightError

from boringbrowser import Driver, Error, resources
from boringbrowser.window_layout import x11
from tools import xvfb_metrics
from tools.benchmark import PAGE, summary

VIEWPORT = [1280, 720]
PROC = Path("/proc")
# Anchor each refresh to the original clock. Measure overruns separately, so
# scheduling delays cannot silently reduce the work done by a busy browser.
START = """async seconds => {
    const start = performance.now();
    let onTime = 0, elapsed = 0;
    for (let i = 0; i < seconds * 10; i++) {
        const delay = start + 100 * i - performance.now();
        if (delay > 0) await new Promise(resolve => setTimeout(resolve, delay));
        render();
        elapsed = performance.now() - start;
        if (elapsed <= seconds * 1000) onTime++;
    }
    return [onTime, elapsed];
}"""


async def exercise(sessions, seconds):
    async with asyncio.timeout(seconds + 15):
        *results, _ = await asyncio.gather(
            *(s.page.evaluate(START, seconds) for s in sessions),
            asyncio.sleep(seconds),
        )
    return results


def check_desktop():
    if (
        os.environ.get("BB_TEST_DESKTOP") != "1"
        or not x11()
        or not os.environ["DISPLAY"].startswith(":")
    ):
        raise RuntimeError("Run under isolated Linux Xvfb with BB_TEST_DESKTOP=1")


class WindowAttributes(c.Structure):
    # XWindowAttributes from Xlib.h. Retain padding and the complete output size.
    _fields_ = [
        ("position", c.c_int * 2),
        ("width", c.c_int),
        ("height", c.c_int),
        ("border_and_depth", c.c_int * 2),
        ("visual", c.c_void_p),
        ("root", c.c_ulong),
        ("class_gravity_store", c.c_int * 4),
        ("backing", c.c_ulong * 2),
        ("save_under", c.c_int),
        ("colormap", c.c_ulong),
        ("map_installed", c.c_int),
        ("map_state", c.c_int),
        ("masks", c.c_long * 3),
        ("override_redirect", c.c_int),
        ("screen", c.c_void_p),
    ]


class MeasurementError(RuntimeError):
    """Only fixed failure codes from this tool may be printed."""


def reason(exc):
    return str(exc) if isinstance(exc, MeasurementError) else type(exc).__name__


def mapped_windows(roots, *, on_mapped=None):
    """Find viewable windows of our browser PIDs on Xvfb without a window manager."""
    check_desktop()
    x = c.CDLL("libX11.so.6")
    x.XOpenDisplay.restype = c.c_void_p
    x.XDefaultRootWindow.restype = x.XInternAtom.restype = c.c_ulong
    display = c.c_void_p(x.XOpenDisplay(None))
    if not display:
        raise MeasurementError("x11_unavailable")
    windows = c.POINTER(c.c_ulong)()
    try:
        root = c.c_ulong(x.XDefaultRootWindow(display))
        pid_atom = c.c_ulong(x.XInternAtom(display, b"_NET_WM_PID", 0))
        parent, returned, count = c.c_ulong(), c.c_ulong(), c.c_uint()
        if not x.XQueryTree(
            display,
            root,
            c.byref(returned),
            c.byref(parent),
            c.byref(windows),
            c.byref(count),
        ):
            raise MeasurementError("x11_query_failed")
        owners = set()
        for index in range(count.value):
            window = c.c_ulong(windows[index])
            attrs = WindowAttributes()
            if not x.XGetWindowAttributes(display, window, c.byref(attrs)):
                continue
            # IsViewable = 2. Ignore utility surfaces and hidden Chromium helpers.
            if attrs.map_state != 2 or attrs.width < 500 or attrs.height < 200:
                continue
            kind, fmt, items, remain = c.c_ulong(), c.c_int(), c.c_ulong(), c.c_ulong()
            value = c.POINTER(c.c_ulong)()
            try:
                status = x.XGetWindowProperty(
                    display,
                    window,
                    pid_atom,
                    c.c_long(0),
                    c.c_long(1),
                    0,
                    c.c_ulong(6),  # XA_CARDINAL
                    c.byref(kind),
                    c.byref(fmt),
                    c.byref(items),
                    c.byref(remain),
                    c.byref(value),
                )
                if (
                    status == 0
                    and fmt.value == 32
                    and items.value == 1
                    and value
                    and value[0] in roots
                ):
                    owners.add(value[0])
                    if on_mapped is not None:
                        on_mapped(x, display, window)
            finally:
                if value:
                    x.XFree(value)
        return owners
    finally:
        if windows:
            x.XFree(windows)
        x.XCloseDisplay(display)


async def verify(session, executable, headed):
    """A CDP window ID alone is insufficient: headless Chromium also returns one."""
    proc = PROC / str(session.pid)
    args = (proc / "cmdline").read_bytes().split(b"\0")
    flags = {arg.split(b"=", 1)[0] for arg in args}
    if (
        "headless" in executable.name.lower()
        or not (proc / "exe").samefile(executable)
        or (b"--headless" in flags) == headed
        or session.headed != headed
        or (session.page.viewport_size is None) != headed
        or (headed and b"--ozone-platform=headless" in args)
    ):
        raise MeasurementError("browser_mode_mismatch")
    cdp = await session.context.new_cdp_session(session.page)
    try:
        window = await cdp.send("Browser.getWindowForTarget")
        bounds = window["bounds"]
        if (
            bounds["windowState"] == "minimized"
            or min(bounds["width"], bounds["height"]) < 1
        ):
            raise MeasurementError("invalid_window_bounds")
        # windowSize describes the native frame, not its content area.
        size = await session.page.evaluate("() => [innerWidth, innerHeight]")
        if headed and size != VIEWPORT:
            await cdp.send(
                "Browser.setWindowBounds",
                {
                    "windowId": window["windowId"],
                    "bounds": {
                        "width": bounds["width"] + VIEWPORT[0] - size[0],
                        "height": bounds["height"] + VIEWPORT[1] - size[1],
                    },
                },
            )
            await session.page.wait_for_function(
                "([w,h]) => innerWidth===w && innerHeight===h",
                arg=VIEWPORT,
                polling=50,
                timeout=3000,
            )
        elif size != VIEWPORT:
            raise MeasurementError("viewport_mismatch")
    finally:
        await cdp.detach()


async def open_page(driver, executable, headed, active):
    profile = driver.configure(
        mode="temporary", size=VIEWPORT, startup={"windowSize": VIEWPORT}
    )
    started = time.perf_counter()
    async with asyncio.timeout(60):
        session = await driver.launch(
            profile, policy="fixed", headed=headed, full_browser=True
        )
        launched = time.perf_counter()
        await session.context.set_offline(True)
        await verify(session, executable, headed)
        if active:
            await session.page.set_content(PAGE, wait_until="load")
            await session.page.wait_for_selector(
                'main[data-ticks="1"] p:last-child', state="attached"
            )
        else:
            await session.page.goto("about:blank")
        return (
            session,
            (launched - started) * 1000,
            (time.perf_counter() - started) * 1000,
        )


async def check_page(session, active):
    if await session.page.evaluate("() => [innerWidth, innerHeight]") != VIEWPORT:
        raise MeasurementError("viewport_mismatch")
    if active:
        return await session.page.evaluate("() => ticks - 1")
    if session.page.url != "about:blank":
        raise MeasurementError("idle_page_missing")
    return 0


def trees(index, sessions, memory=False):
    """Read browser and controller counters at one instant; count each PSS once."""
    roots = {s.pid for s in sessions}
    browser, pss, missing, _ = resources._tree(index, roots, memory, PROC, None)
    if not browser or any((s.pid, s._pid_start) not in browser for s in sessions):
        raise MeasurementError("browser_process_changed")
    children = {
        parent: [pid for pid in pids if pid not in roots]
        for parent, pids in index[0].items()
    }
    driver, overhead, extra, _ = resources._tree(
        (children, *index[1:]), [os.getpid()], memory, PROC, None
    )
    if not driver:
        raise MeasurementError("driver_process_missing")
    total = round(pss + overhead, 2) if None not in (pss, overhead) else None
    return (browser, pss, missing), (driver | browser, total, missing + extra)


def record_resources(row, sessions, start, end):
    duration = end[2] - start[2]
    row["sample_seconds"] = round(duration, 3)
    for prefix, before, after in zip(
        ("", "driver_tree_"), trees(start, sessions), trees(end, sessions, True)
    ):
        ticks, pss, missing = after
        row[prefix + "processes"] = len(ticks)
        row[prefix + "pss_mib"] = pss
        row[prefix + "pss_unreadable"] = missing
        row[prefix + "cpu_percent"] = resources.cpu_percent(before[0], ticks, duration)
    row["metrics_complete"] = all(
        row[k] is not None
        for k in (
            "pss_mib",
            "cpu_percent",
            "driver_tree_pss_mib",
            "driver_tree_cpu_percent",
            "xvfb_pss_mib",
            "xvfb_cpu_percent",
        )
    )


async def measure(driver, row, count, seconds, headed, active):
    executable = Path(driver.executable or driver.pw.chromium.executable_path).resolve(
        strict=True
    )
    row["engine"] = "custom" if driver.executable else "playwright"
    row["binary"] = executable.name
    results = await asyncio.gather(
        *(open_page(driver, executable, headed, active) for _ in range(count)),
        return_exceptions=True,
    )
    ready = [r for r in results if isinstance(r, tuple)]
    row.update(
        ready=len(ready),
        failures=[reason(r) for r in results if isinstance(r, BaseException)],
        launch_ms=summary([r[1] for r in ready]),
        ready_ms=summary([r[2] for r in ready]),
    )
    if not ready:
        return
    sessions = [r[0] for r in ready]
    roots = [s.pid for s in sessions]
    if len(set(roots)) != len(roots):
        raise MeasurementError("shared_browser_process")
    row["chromium"] = sessions[0].browser.version
    row["headless_flag"] = not headed
    if len(ready) != count:
        return
    # Settle startup subprocesses before sampling. Never report a partial tree.
    await asyncio.sleep(1)
    mapped = mapped_windows(roots)
    row["windows"] = len(mapped)
    if mapped != (set(roots) if headed else set()):
        raise MeasurementError("x11_window_mismatch")
    row["viewport"] = VIEWPORT
    xvfb = xvfb_metrics.begin()
    start = resources._scan(PROC)
    if active:
        timing = await exercise(sessions, seconds)
        row.update(
            updates_ontime_min=min(n for n, _ in timing),
            updates_ontime_sum=sum(n for n, _ in timing),
            last_update_ms=round(max(elapsed for _, elapsed in timing), 2),
        )
    else:
        await asyncio.sleep(seconds)
    end = resources._scan(PROC)
    row.update(xvfb_metrics.finish(xvfb))
    checked = await asyncio.gather(
        *(check_page(s, active) for s in sessions), return_exceptions=True
    )
    target = seconds * 10 if active else 0
    updates = [r for r in checked if isinstance(r, int)]
    row["failures"].extend(reason(r) for r in checked if isinstance(r, BaseException))
    row["failures"].extend("missed_updates" for n in updates if n != target)
    row.update(
        updates_target=target,
        updates_sum=sum(updates),
        updates_min=min(updates, default=None),
        updates_max=max(updates, default=None),
        success=updates.count(target),
    )
    record_resources(row, sessions, start, end)


async def run(count, seconds, mode, workload):
    check_desktop()
    row = {
        "mode": mode,
        "workload": "local-200-rows-v1" if workload == "active" else "blank-idle",
        "os": platform.system(),
        "arch": platform.machine(),
        "cpus": os.cpu_count(),
        "target_seconds": seconds,
        "playwright": version("playwright"),
        "attempts": count,
        "success": 0,
        "failures": [],
        "metrics_complete": False,
    }
    try:
        with tempfile.TemporaryDirectory(prefix="bb-window-") as root:
            async with Driver(root) as driver, asyncio.timeout(90 + seconds):
                await measure(
                    driver, row, count, seconds, mode == "headed", workload == "active"
                )
    except (Error, OSError, RuntimeError, PlaywrightError) as exc:
        row["failures"].append(reason(exc))
        row["success"] = 0
    row["success_rate"] = row["success"] / count
    return row


async def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--counts", type=int, nargs="+", default=[1])
    parser.add_argument("--seconds", type=int, default=5)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument(
        "--mode", choices=["headed", "headless", "both"], default="headed"
    )
    parser.add_argument(
        "--workload", choices=["blank", "active", "both"], default="both"
    )
    args = parser.parse_args(argv)
    if min(args.seconds, args.rounds, *args.counts) < 1:
        parser.error("all parameters must be positive")
    modes = ["headed", "headless"] if args.mode == "both" else [args.mode]
    loads = ["blank", "active"] if args.workload == "both" else [args.workload]
    status = 0
    for repeat in range(1, args.rounds + 1):
        for count in args.counts:
            for workload in loads:
                for mode in modes:
                    row = await run(count, args.seconds, mode, workload)
                    print(
                        json.dumps({"round": repeat, **row}, allow_nan=False),
                        flush=True,
                    )
                    if row["failures"]:
                        if set(row["failures"]) != {"missed_updates"}:
                            return 1
                        status = 1
        modes.reverse()
    return status


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
