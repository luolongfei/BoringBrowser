# SPDX-License-Identifier: GPL-3.0-only
"""Measure concurrent independent Chromium instances on a synthetic local page."""

import argparse
import asyncio
import json
import math
import os
import platform
import statistics
import tempfile
import time
from importlib.metadata import version

from boringbrowser import Driver
from boringbrowser.resources import cpu_percent, snapshot

PAGE = """<!doctype html>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'">
<title>BB local workload</title><main></main><script>
const root=document.querySelector('main');
for(let i=0;i<200;i++) root.appendChild(document.createElement('p'));
let ticks=0;
function render() {
  for(let i=0;i<200;i++) root.children[i].textContent='Row '+i+' | '+((i+ticks)%100);
  root.dataset.ticks=String(++ticks);
}
render();
</script>"""


def summary(values):
    if not values:
        return None
    ordered = sorted(values)
    return {
        "median": round(statistics.median(values), 2),
        "p95": round(ordered[math.ceil(0.95 * len(values)) - 1], 2),
    }


async def run(count, seconds):
    async def start():
        began = time.perf_counter()
        async with asyncio.timeout(60):
            s = await driver.launch(policy="fixed")
            launched = time.perf_counter()
            await s.context.set_offline(True)
            await s.page.set_content(PAGE, wait_until="load")
            await s.page.wait_for_selector(
                'main[data-ticks="1"] p:last-child', state="attached"
            )
            return s, (launched - began) * 1000, (time.perf_counter() - began) * 1000

    async def exercise(s, action):
        async with asyncio.timeout(10):
            if action == "start":
                await s.page.evaluate("() => {window.timer = setInterval(render,100)}")
            else:
                ticks = await s.page.evaluate(
                    "() => {clearInterval(window.timer); return ticks}"
                )
                if ticks < 2:
                    raise RuntimeError("page did not advance")

    with tempfile.TemporaryDirectory(prefix="bb-bench-") as root:
        async with Driver(root) as driver:
            results = await asyncio.gather(
                *(start() for _ in range(count)), return_exceptions=True
            )
            failures = [
                type(r).__name__ for r in results if isinstance(r, BaseException)
            ]
            ready = [r for r in results if isinstance(r, tuple)]
            sessions = [r[0] for r in ready]
            roots = [s.pid for s in sessions]
            loaded = await asyncio.gather(
                *(exercise(s, "start") for s in sessions), return_exceptions=True
            )
            before, _, _, t0 = snapshot(roots)
            if ready:
                await asyncio.sleep(seconds)
            after, pss, missing, t1 = snapshot(roots, memory=True)
            duration = t1 - t0
            checked = await asyncio.gather(
                *(exercise(s, "stop") for s in sessions), return_exceptions=True
            )
            for a, b in zip(loaded, checked):
                exc = a or b
                if exc:
                    failures.append(type(exc).__name__)
            cpu = cpu_percent(before, after, duration)
            return dict(
                workload="local-200-rows-v1",
                os=platform.system(),
                arch=platform.machine(),
                cpus=os.cpu_count(),
                playwright=version("playwright"),
                chromium=sessions[0].browser.version if sessions else None,
                engine="custom" if driver.executable else "playwright",
                attempts=count,
                ready=len(ready),
                success=count - len(failures),
                failures=failures,
                success_rate=(count - len(failures)) / count,
                error_rate=len(failures) / count,
                launch_ms=summary([r[1] for r in ready]),
                ready_ms=summary([r[2] for r in ready]),
                sample_seconds=round(duration, 3),
                processes=len(after) if after else None,
                pss_mib=pss,
                pss_unreadable=missing,
                cpu_percent=cpu,
            )


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--counts", type=int, nargs="+", default=[1])
    parser.add_argument("--seconds", type=int, default=5)
    parser.add_argument("--rounds", type=int, default=1)
    args = parser.parse_args()
    if min(args.seconds, args.rounds, *args.counts) < 1:
        parser.error("all parameters must be positive")
    for repeat in range(1, args.rounds + 1):
        for count in args.counts:
            result = await run(count, args.seconds)
            print(json.dumps({"round": repeat, **result}), flush=True)
            if result["failures"]:
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
