# SPDX-License-Identifier: GPL-3.0-only
"""Measure preloading on loopback only. Every sample owns a fresh profile."""

import argparse
import asyncio
import json
import os
import platform
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Driver
from boringbrowser.settings import private_dir
from tools.benchmark import snapshot

PREFERENCES = {"default": None, "standard": 0, "disabled": 2}
INDEX = b"""<!doctype html><link rel=icon href="data:,">
<script type=speculationrules>
{"prefetch":[{"source":"list","urls":["/candidate"],"eagerness":"immediate"}]}
</script>
<a href="/candidate">candidate</a><a href="/other">other</a>"""
DEST = b"""<!doctype html><link rel=icon href="data:,">
<form method=post action="/sent"><button>submit</button></form>""".ljust(65536)


@asynccontextmanager
async def local_site(delay_ms):
    events = []

    async def serve(req):
        if req.path == "/":
            data = INDEX
        elif req.path == "/sent" and req.method == "POST":
            data = b"<link rel=icon href='data:,'><p>received</p>"
        elif req.path in ("/candidate", "/other"):
            data = DEST
        else:
            raise web.HTTPNotFound()
        predicted = "prefetch" in req.headers.get("Sec-Purpose", "").lower()
        events.append((req.path, predicted, len(data)))
        if data is DEST:
            await asyncio.sleep(delay_ms / 1000)
        return web.Response(body=data, content_type="text/html")

    app = web.Application()
    app.router.add_get("/{page:.*}", serve)
    app.router.add_post("/sent", serve)
    async with TestServer(app, host="127.0.0.1") as server:
        yield server, events


async def sample(driver, row, site, events, hold_ms):
    env = driver.configure(mode="persistent", policy="fixed")
    profile = private_dir(private_dir(driver.store.root / "profiles") / env)
    option = PREFERENCES[row["setting"]]
    if option is not None:
        (private_dir(profile / "Default") / "Preferences").write_text(
            json.dumps({"net": {"network_prediction_options": option}})
        )
    async with await driver.launch(env, full_browser=True) as session:
        page = session.page
        page.set_default_timeout(8000)
        row["chromium"] = session.browser.version
        start = time.perf_counter()
        await page.goto(str(site.make_url("/")))
        row["ready_ms"] = round((time.perf_counter() - start) * 1000, 2)
        before, _, _, t0 = snapshot([session.pid])
        await asyncio.sleep(hold_ms / 1000)
        after, pss, missing, t1 = snapshot([session.pid], memory=True)
        row.update(pss_mib=pss, pss_unreadable=missing, cpu_percent=None)
        if before and after and before.keys() == after.keys():
            ticks = sum(after.values()) - sum(before.values())
            row["cpu_percent"] = round(
                100 * ticks / os.sysconf("SC_CLK_TCK") / (t1 - t0), 2
            )
        row["early_requests"] = sum(path == "/candidate" for path, _, _ in events)
        if row["action"] != "leave":
            start = time.perf_counter()
            await page.get_by_text(row["action"], exact=True).click()
            await page.wait_for_url(str(site.make_url("/" + row["action"])))
            await page.locator("form").wait_for()
            row["navigation_ms"] = round((time.perf_counter() - start) * 1000, 2)
            await page.get_by_text("submit", exact=True).click()
            await page.get_by_text("received", exact=True).wait_for()
    row.update(
        requests=len(events),
        body_bytes=sum(size for _, _, size in events),
        prefetch_count=sum(predicted for _, predicted, _ in events),
        candidate_requests=sum(path == "/candidate" for path, _, _ in events),
    )


async def run(rounds, hold_ms, delay_ms):
    if rounds < 1 or not 0 <= delay_ms < hold_ms:
        raise ValueError("require rounds >= 1 and 0 <= delay-ms < hold-ms")
    settings = list(PREFERENCES)
    for turn in range(rounds):
        for action in ("leave", "candidate", "other"):
            for setting in settings:
                row = dict(
                    os=platform.system(),
                    arch=platform.machine(),
                    round=turn + 1,
                    action=action,
                    setting=setting,
                    hold_ms=hold_ms,
                    delay_ms=delay_ms,
                    success=False,
                )
                try:
                    with tempfile.TemporaryDirectory(prefix="bb-preload-") as root:
                        async with (
                            local_site(delay_ms) as (site, visits),
                            Driver(Path(root)) as driver,
                        ):
                            await sample(driver, row, site, visits, hold_ms)
                except Exception as error:
                    row["error"] = type(error).__name__
                    print(json.dumps(row), flush=True)
                    return 1
                row["success"] = True
                print(json.dumps(row), flush=True)
        settings.append(settings.pop(0))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--hold-ms", type=int, default=1000)
    parser.add_argument("--delay-ms", type=int, default=80)
    raise SystemExit(asyncio.run(run(**vars(parser.parse_args()))))
