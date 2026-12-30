# SPDX-License-Identifier: GPL-3.0-only
"""One fresh, isolated, headed Chromium per round, with one updating foreground tab."""

import argparse
import asyncio
import ctypes as c
import json
import platform
import re
import tempfile
import time
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace

from boringbrowser import Driver, resources
from tools import headed_benchmark as bench
from tools import xvfb_metrics


def active_tab(pid):
    """Read a synthetic tab number only on a verified mapped benchmark window."""
    matches = []

    def read(x, display, window):
        kind, fmt, count, rest = c.c_ulong(), c.c_int(), c.c_ulong(), c.c_ulong()
        value = c.c_void_p()
        try:
            name = c.c_ulong(x.XInternAtom(display, b"_NET_WM_NAME", 1))
            if not name:
                raise bench.MeasurementError("missing_tab_marker")
            status = x.XGetWindowProperty(
                display,
                window,
                name,
                c.c_long(0),
                c.c_long(16),
                0,
                c.c_ulong(0),
                c.byref(kind),
                c.byref(fmt),
                c.byref(count),
                c.byref(rest),
                c.byref(value),
            )
            if status == 0 and value and fmt.value == 8 and 0 < count.value <= 64:
                marker = re.match(
                    rb"BB-TAB-([1-9][0-9]*)-END(?: |$)", c.string_at(value, count.value)
                )
                if marker:
                    matches.append(int(marker[1]))
                    return
            raise bench.MeasurementError("invalid_tab_marker")
        finally:
            if value:
                x.XFree(value)

    if bench.mapped_windows([pid], on_mapped=read) != {pid} or len(matches) != 1:
        raise bench.MeasurementError("unexpected_window_count")
    return matches[0]


async def add_tabs(session, pages, count):
    while len(pages) < count:
        if pages:
            page = await session.context.new_page()
            await page.set_content(bench.PAGE, wait_until="load")
        else:
            page = session.page
        await page.evaluate(
            "marker => {document.title = marker}", f"BB-TAB-{len(pages) + 1}-END"
        )
        pages.append(page)


async def tab_state(page):
    cdp = await page.context.new_cdp_session(page)
    try:
        info = await cdp.send("Browser.getWindowForTarget")
    finally:
        await cdp.detach()
    if info["bounds"]["windowState"] == "minimized" or page.url != "about:blank":
        raise bench.MeasurementError("unexpected_tab")
    state = await page.evaluate("""() => {
        const root = document.querySelector('main');
        return {size:[innerWidth,innerHeight], visible:!document.hidden,
                rows:root.childElementCount, ticks:Number(root.dataset.ticks)};
    }""")
    return info["windowId"], state


async def verify_tabs(session, pages, row, active=-1):
    if session.context.pages != pages:
        raise bench.MeasurementError("unexpected_page_count")
    readings = await asyncio.gather(*(tab_state(page) for page in pages))
    states = [item[1] for item in readings]
    foreground = active_tab(session.pid)
    row.update(
        windows=len({item[0] for item in readings}),
        pages=len(states),
        visible_tabs=1,
        x11_active_tab=foreground,
        # Playwright may emulate focus even on background tabs.
        document_visible_tabs=sum(state["visible"] for state in states),
    )
    if row["windows"] != 1 or foreground != range(1, len(pages) + 1)[active]:
        raise bench.MeasurementError("foreground_tab_mismatch")
    if any(state["size"] != bench.VIEWPORT or state["rows"] != 200 for state in states):
        raise bench.MeasurementError("unexpected_content")
    return readings[0][0], [state["ticks"] for state in states]


def begin_sample():
    return xvfb_metrics.begin(), resources._scan(bench.PROC)


def end_sample(token, session, row):
    xvfb, start = token
    end = resources._scan(bench.PROC)
    row.update(xvfb_metrics.finish(xvfb))
    bench.record_resources(row, [session], start, end)


async def measure(session, pages, row, seconds):
    await pages[-1].bring_to_front()
    await asyncio.sleep(1)
    window_id, before = await verify_tabs(session, pages, row)
    if before[-1] != 1:
        raise bench.MeasurementError("foreground_not_fresh")
    token = begin_sample()
    (progress,) = await bench.exercise([SimpleNamespace(page=pages[-1])], seconds)
    end_sample(token, session, row)
    after_window, after = await verify_tabs(session, pages, row)
    changes = [b - a for a, b in zip(before, after)]
    row.update(
        updates_target=seconds * 10,
        updates=changes[-1],
        updates_at_deadline=progress[0],
        last_update_ms=round(progress[1], 2),
        background_updates=sum(changes[:-1]),
    )
    if window_id != after_window or any(changes[:-1]) or changes[-1] != seconds * 10:
        raise bench.MeasurementError("tab_workload_mismatch")
    return window_id


async def run_round(index, counts, seconds):
    common = dict(
        round=index,
        mode="headed",
        workload="local-200-rows-one-active-tab-v1",
        os=platform.system(),
        arch=platform.machine(),
        playwright=version("playwright"),
        target_seconds=seconds,
        rows_per_page=200,
        attempts=1,
        metrics_complete=False,
    )
    row = dict(common, tabs=counts[0])
    stage = "xvfb"
    try:
        bench.check_desktop()
        if not xvfb_metrics.begin():
            raise bench.MeasurementError("isolated_xvfb_required")
        stage = "launch"
        with tempfile.TemporaryDirectory(prefix="bb-tabs-") as root:
            async with Driver(root, max_instances=1) as driver:
                executable = Path(
                    driver.executable or driver.pw.chromium.executable_path
                ).resolve(strict=True)
                session, launch, ready = await bench.open_page(
                    driver, executable, True, True
                )
                common.update(
                    chromium=session.browser.version,
                    binary=executable.name,
                    headless_flag=False,
                    viewport=bench.VIEWPORT,
                )
                pages = []
                original_window = None
                stage = "measure"
                for count in counts:
                    row = dict(common, tabs=count)
                    if count == 1:
                        row.update(
                            launch_ms=round(launch, 2), first_ready_ms=round(ready, 2)
                        )
                    async with asyncio.timeout(90 + seconds):
                        started = time.perf_counter()
                        await add_tabs(session, pages, count)
                        row["expand_ms"] = round(
                            (time.perf_counter() - started) * 1000, 2
                        )
                        window_id = await measure(session, pages, row, seconds)
                        if original_window is not None and original_window != window_id:
                            raise bench.MeasurementError("window_replaced")
                        original_window = window_id
                    row.update(success=1, success_rate=1, failures=[])
                    # Hold the last row until cleanup so a failed shutdown
                    # cannot produce two conflicting records for one sample.
                    if count != counts[-1]:
                        print(json.dumps(row, allow_nan=False), flush=True)
                stage = "cleanup"
    except Exception as error:
        row.update(
            success=0,
            success_rate=0,
            failures=[bench.reason(error)],
            failure_stage=stage,
        )
    print(json.dumps(row, allow_nan=False), flush=True)
    return 1 if row["failures"] else 0


async def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--counts", type=int, nargs="+", default=[1, 5, 10])
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--seconds", type=int, default=5)
    args = parser.parse_args(argv)
    if (
        min(args.rounds, args.seconds) < 1
        or args.counts[0] != 1
        or sorted(set(args.counts)) != args.counts
    ):
        parser.error(
            "positive lengths and strictly increasing tab counts starting at 1 required"
        )
    for index in range(1, args.rounds + 1):
        if await run_round(index, args.counts, args.seconds):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
