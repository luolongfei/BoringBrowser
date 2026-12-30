# SPDX-License-Identifier: GPL-3.0-only
"""Image response limits use only synthetic headers and a loopback origin."""

import asyncio
import gzip
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from playwright.async_api import Error as PlaywrightError

from boringbrowser import Driver, Error
from boringbrowser.resource_limits import _oversized, enable_resource_limits


def response(*lengths, **changes):
    return {
        "requestId": "id",
        "request": {"url": "https://fixture.test/image"},
        "resourceType": "Image",
        "responseStatusCode": 200,
        "responseHeaders": [{"name": "Content-Length", "value": n} for n in lengths],
        **changes,
    }


def test_only_unambiguous_declared_response_lengths():
    assert _oversized(response(" 01024\t"), 1024)
    assert _oversized(response("1024", "1024, 1024"), 1024)
    assert _oversized(response("1024", responseStatusCode=206), 1024)
    for lengths in ([], ["1024", "1"], ["2048, 2049"]):
        assert not _oversized(response(*lengths), 1024)
    for value in ("", "+1024", "-1024", "1023", "1e6", "１２３４", "9" * 5000):
        assert not _oversized(response(value), 1024)
    for status in (101, 204, 205, 301, 307, 304, 404, 500):
        assert not _oversized(response("2048", responseStatusCode=status), 1024)
    for extras in (
        {"resourceType": "Fetch"},
        {"request": {"url": "data:image/png;base64,"}},
        {"request": {"url": "http://fixture.test", "method": "HEAD"}},
        {"responseErrorReason": "Failed"},
    ):
        assert not _oversized(response("2048", **extras), 1024)
    event = response("2048")
    event["responseHeaders"].append({"name": "TRANSFER-encoding", "value": "chunked"})
    assert not _oversized(event, 1024)


async def test_unsupported_session_fails_startup_and_detaches():
    cdp = Mock(
        detach=AsyncMock(), send=AsyncMock(side_effect=PlaywrightError("unsupported"))
    )
    browser = Mock(new_browser_cdp_session=AsyncMock(return_value=cdp))
    with pytest.raises(Error, match="^invalid_browsing$"):
        await enable_resource_limits(browser, 1)
    cdp.detach.assert_awaited_once()
    cdp.remove_listener.assert_called_once_with(*cdp.on.call_args.args)


async def test_cancellation_waits_for_detach_and_preserves_the_first_error():
    enabling, detaching, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def send(*_):
        enabling.set()
        await asyncio.Future()

    async def detach():
        detaching.set()
        await release.wait()

    cdp = Mock(detach=AsyncMock(side_effect=detach), send=send)
    browser = Mock(new_browser_cdp_session=AsyncMock(return_value=cdp))
    async with asyncio.timeout(3):
        task = asyncio.create_task(enable_resource_limits(browser, 1))
        await enabling.wait()
        task.cancel("first")
        await detaching.wait()
        task.cancel("second")
        release.set()
        with pytest.raises(asyncio.CancelledError, match="first"):
            await task
    cdp.detach.assert_awaited_once()


async def test_shutdown_joins_inflight_replies():
    started, stopped = asyncio.Event(), asyncio.Event()

    async def send(method, params):
        if method == "Fetch.enable":
            return
        assert method == "Fetch.failRequest"
        assert params == {"requestId": "id", "errorReason": "BlockedByClient"}
        started.set()
        try:
            await asyncio.Future()
        finally:
            stopped.set()

    cdp = Mock(detach=AsyncMock(), send=send)
    close = await enable_resource_limits(
        Mock(new_browser_cdp_session=AsyncMock(return_value=cdp)), 1
    )
    cdp.on.call_args.args[1](response("1024"))
    await asyncio.wait_for(started.wait(), 2)
    await asyncio.wait_for(asyncio.gather(close(), close()), 2)
    assert stopped.is_set()
    cdp.detach.assert_awaited_once()


PAIR = '<img src="/1023"><img src="/1024">'


def site(hits):
    async def serve(request):
        path = request.path
        hits.append(path)
        if path == "/media-page":
            return web.Response(
                text=PAIR + '<audio preload="auto" src="/audio"></audio>',
                content_type="text/html",
                headers={"Cache-Control": "no-store"},
            )
        if path == "/pair":
            return web.Response(text=PAIR, content_type="text/html")
        if path == "/":
            return web.Response(
                content_type="text/html",
                text=PAIR
                + f"""
                <img src="/1025"><img src="/chunked"><img src="/gzip">
                <img src="/jump/1023"><img src="/jump/1024">
                <iframe src="http://localhost:{request.url.port}/pair"></iframe>
                <a href="/pair" target="_blank">Open</a>
                <script>
                  fetch('/4096').then(r => r.arrayBuffer()).then(bytes =>
                    document.body.dataset.size = bytes.byteLength);
                </script>""",
            )
        if path.startswith("/jump/"):
            return web.Response(
                status=302, body=b"x" * 2048, headers={"Location": path[5:]}
            )
        if path not in ("/1023", "/1024", "/1025", "/4096", "/chunked", "/gzip"):
            return web.Response(status=404)
        size = int(path[1:]) if path[1:].isdecimal() else 4096
        data = b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>'.ljust(
            size
        )
        headers = {"Content-Type": "image/svg+xml", "Cache-Control": "max-age=600"}
        if path == "/chunked":
            result = web.StreamResponse(headers=headers)
            result.enable_chunked_encoding()
            await result.prepare(request)
            await result.write(data)
            await result.write_eof()
            return result
        if path == "/gzip":
            data = gzip.compress(data)
            headers["Content-Encoding"] = "gzip"
        return web.Response(body=data, headers=headers)

    app = web.Application()
    app.router.add_get("/{path:.*}", serve)
    return TestServer(app, host="127.0.0.1")


async def widths(page):
    await page.wait_for_load_state()
    return await page.locator("img").evaluate_all(
        "imgs => imgs.map(e => e.naturalWidth)"
    )


@pytest.mark.parametrize("full", [False, True], ids=["default", "full"])
async def test_limit_before_first_navigation_and_across_targets(tmp_path, full):
    async with Driver(tmp_path) as driver, site([]) as server:
        if full and not (
            driver.executable or Path(driver.pw.chromium.executable_path).is_file()
        ):
            pytest.skip("Full Chromium is optional")
        profile = driver.configure(
            mode="temporary",
            urls=[str(server.make_url("/"))],
            browsing={"blockImages": True, "imageLimitKiB": 1, "blockMedia": True},
        )
        async with await driver.launch(profile, full_browser=full) as session:
            page = session.page
            assert await widths(page) == [1, 0, 0, 1, 1, 1, 0]
            await page.wait_for_function("document.body.dataset.size === '4096'")
            assert await widths(page.frames[1]) == [1, 0]
            async with session.context.expect_page() as opened:
                await page.get_by_text("Open").click()
            assert await widths(await opened.value) == [1, 0]
            async with (
                await driver.pw.chromium.connect_over_cdp(session.endpoint) as client,
                await client.new_context() as remote,
            ):
                other = await remote.new_page()
                await other.goto(str(server.make_url("/pair")))
                assert await widths(other) == [1, 0]


async def test_cache_and_existing_request_routes_survive_detach(tmp_path):
    hits = []
    async with Driver(tmp_path) as driver, site(hits) as server:
        profile = driver.configure(mode="temporary")
        async with await driver.launch(profile) as session:
            url = str(server.make_url("/pair"))
            close = await enable_resource_limits(session.browser, 1)
            try:
                for _ in range(2):
                    await session.page.goto(url)
                    assert await widths(session.page) == [1, 0]
                assert hits.count("/1023") == 1
            finally:
                await close()
            routed = []

            async def forward(route):
                routed.append(route.request.resource_type)
                await route.fallback()

            await session.context.route("**/*", forward)
            close = await enable_resource_limits(session.browser, 1)
            try:
                await session.page.goto(url)
                assert await widths(session.page) == [1, 0]
            finally:
                await close()
            await session.page.goto(url)
            assert await widths(session.page) == [1, 1]
            assert routed.count("image") == 4


@pytest.mark.parametrize("kib", [0, 1])
async def test_media_blocking_preserves_other_resource_cache(tmp_path, kib):
    hits = []
    async with Driver(tmp_path) as driver, site(hits) as server:
        profile = driver.configure(
            mode="temporary",
            browsing={
                "blockMedia": True,
                **({"blockImages": True, "imageLimitKiB": kib} if kib else {}),
            },
        )
        async with await driver.launch(profile) as session:
            for _ in range(2):
                await session.page.goto(str(server.make_url("/media-page")))
                await session.page.wait_for_function(
                    "!!document.querySelector('audio').error"
                )
                assert await widths(session.page) == [1, 0 if kib else 1]
            assert hits.count("/media-page") == 2
            assert hits.count("/1023") == 1
            assert "/audio" not in hits
            async with await session.new_context() as context:
                page = await context.new_page()
                await page.goto(str(server.make_url("/media-page")))
                await page.wait_for_function("!!document.querySelector('audio').error")
                assert await widths(page) == [1, 0 if kib else 1]
            assert hits.count("/1023") == 2
            assert "/audio" not in hits
        async with await driver.launch(profile, browsing={"blockMedia": False}) as task:
            await task.page.goto(str(server.make_url("/media-page")))
            await task.page.wait_for_function("!!document.querySelector('audio').error")
            assert "/audio" in hits
