# SPDX-License-Identifier: GPL-3.0-only
"""Compare image policies on loopback. Body writes need not reach the client."""

import argparse
import asyncio
import json
import os
import platform
from contextlib import AsyncExitStack

from aiohttp import web
from aiohttp.test_utils import TestServer
from playwright.async_api import async_playwright

from boringbrowser.image_features import merge_image_feature
from boringbrowser.resource_limits import enable_resource_limits
from tools.benchmark import snapshot

if __package__:
    from .smoke_image_limit import svg
else:
    from smoke_image_limit import svg

LOAD = """async ([group, count]) => {
    const start = performance.now();
    const results = await Promise.all(Array.from({length: count}, (_, i) =>
        new Promise((resolve, reject) => {
            const img = new Image();
            img.onload = () => img.naturalWidth === 1 ? resolve(1) : reject(Error('invalid SVG'));
            img.onerror = () => resolve(0);
            img.src = '/' + group + '/' + i;
        })));
    return [results.reduce((a, b) => a + b), performance.now() - start];
}"""


class Batch:
    def __init__(self, count, size):
        self.count, self.body = count, svg(size)
        self.requests = []
        self.written = self.active = 0
        self.idle = asyncio.Event()
        self.idle.set()

    async def serve(self, request):
        self.active += 1
        self.idle.clear()
        response = web.StreamResponse(headers={"Cache-Control": "no-store"})
        response.content_length = len(self.body)
        response.content_type = "image/svg+xml"
        try:
            await response.prepare(request)
            self.requests.append(int(request.match_info["index"]))
            for offset in range(0, len(self.body), 4096):
                if offset:
                    await asyncio.sleep(0.005)
                chunk = self.body[offset : offset + 4096]
                await response.write(chunk)
                self.written += len(chunk)
        except ConnectionError:
            pass  # Expected after rejecting an oversized response.
        finally:
            self.active -= 1
            if not self.active:
                self.idle.set()
        return response


async def index(_):
    return web.Response(
        text="<!doctype html><link rel=icon href=data:,>",
        content_type="text/html",
        headers={"Content-Security-Policy": "default-src 'none'; img-src 'self' data:"},
    )


async def measure(page, pid, group, batch, mode, turn):
    before, _, _, _ = snapshot([pid])
    try:
        async with asyncio.timeout(15):
            loaded, elapsed = await page.evaluate(LOAD, [group, batch.count])
            await batch.idle.wait()
    except TimeoutError as error:
        raise RuntimeError(
            f"{mode} {group} round {turn} stalled after {len(batch.requests)} requests"
        ) from error
    after, pss, missing, _ = snapshot([pid], memory=True)
    # Short intervals are tick-quantized. Report CPU time for the browser tree
    # only when every sampled process survived the interval.
    cpu_ms = None
    if before and after and before.keys() == after.keys():
        ticks = sum(after.values()) - sum(before.values())
        cpu_ms = round(1000 * ticks / os.sysconf("SC_CLK_TCK"), 2)
    expected = 0 if group == "large" and mode != "default" else batch.count
    ok = (
        loaded == expected
        and sorted(batch.requests) == list(range(batch.count))
        and (not expected or batch.written == batch.count * len(batch.body))
    )
    row = dict(
        workload="local-images-v1",
        os=platform.system(),
        arch=platform.machine(),
        chromium=page.context.browser.version,
        round=turn,
        mode=mode,
        limit_bytes=0 if mode == "default" else 1024,
        group=group,
        image_bytes=len(batch.body),
        requests=len(batch.requests),
        loaded=loaded,
        rejected=batch.count - loaded,
        load_ms=round(elapsed, 2),
        server_body_bytes_written=batch.written,
        cpu_ms=cpu_ms,
        pss_mib=pss,
        pss_unreadable=missing,
        success=ok,
    )
    print(json.dumps(row), flush=True)
    if not ok:
        raise RuntimeError(
            f"{mode} {group} round {turn} loaded {loaded}/{len(batch.requests)}, "
            f"expected {expected}/{batch.count}"
        )


async def sample(engine, executable, mode, turn):
    options = {
        "args": [
            "--no-proxy-server",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
        ]
    }
    if mode == "native":
        merge_image_feature(options, 1024)
    app = web.Application()
    app.router.add_get("/", index)
    batches = {"small": Batch(32, 512), "large": Batch(8, 128 * 1024)}
    for group, batch in batches.items():
        app.router.add_get("/" + group + "/{index}", batch.serve)
    async with TestServer(app) as site, AsyncExitStack() as stack:
        browser = await engine.launch(
            executable_path=executable, chromium_sandbox=True, **options
        )
        stack.push_async_callback(browser.close)
        expected = os.environ.get("BB_EXPECTED_VERSION")
        if expected and browser.version != expected:
            raise RuntimeError(f"Expected Chromium {expected}, got {browser.version}")
        if mode == "cdp":
            stack.push_async_callback(await enable_resource_limits(browser, 1))
        page = await browser.new_page()
        await page.goto(str(site.make_url("/")))
        session = await browser.new_browser_cdp_session()
        info = await session.send("SystemInfo.getProcessInfo")
        await session.detach()
        pid = next(p["id"] for p in info["processInfo"] if p["type"] == "browser")
        for group, batch in batches.items():
            await measure(page, pid, group, batch, mode, turn)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--executable", help="stock Chromium")
    group.add_argument("--patched", help="Chromium built with ImageResponseLimit")
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("rounds must be positive")
    modes = ["default", "cdp"] + (["native"] if args.patched else [])
    async with async_playwright() as pw:
        for turn in range(1, args.rounds + 1):
            for mode in modes:
                await sample(pw.chromium, args.patched or args.executable, mode, turn)
            modes.append(modes.pop(0))


if __name__ == "__main__":
    asyncio.run(main())
