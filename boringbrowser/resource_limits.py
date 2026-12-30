# SPDX-License-Identifier: GPL-3.0-only
"""Filter media and declared image response sizes once per Chromium process."""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress

from playwright.async_api import Browser
from playwright.async_api import Error as PlaywrightError

from ._lifecycle import protected, rollback
from .settings import Error, check


def _oversized(event: dict, limit: int) -> bool:
    status = event.get("responseStatusCode", 0)
    request = event.get("request", {})
    if (
        event.get("resourceType") != "Image"
        or not request.get("url", "").startswith(("http://", "https://"))
        or request.get("method") == "HEAD"
        or event.get("responseErrorReason")
        or not 200 <= status < 300
        or status in (204, 205)
    ):
        return False

    # A repeated length is unambiguous only when every value agrees. Never
    # infer a length from a range, compression ratio, or downloaded body.
    length = None
    for header in event.get("responseHeaders", ()):
        name = header["name"].lower()
        if name == "transfer-encoding":
            return False
        if name != "content-length":
            continue
        for value in header["value"].split(","):
            value = value.strip(" \t")
            if not value.isascii() or not value.isdecimal():
                return False
            digits = value.lstrip("0") or "0"
            # Reject overflow before converting an untrusted decimal string.
            if len(digits) > 19 or (n := int(digits)) > 2**63 - 1:
                return False
            if length is not None and length != n:
                return False
            length = n
    return length is not None and length >= limit


async def enable_resource_limits(
    browser: Browser, limit_kib: int = 0, *, block_media: bool = False
) -> Callable[[], Awaitable[None]]:
    """Install before first navigation. Detaching releases any paused requests."""
    check(
        type(limit_kib) is int
        and limit_kib >= 0
        and type(block_media) is bool
        and (block_media or limit_kib > 0),
        "invalid_browsing",
    )
    # Narrow browser-level patterns keep the HTTP cache and avoid competing
    # with the client's per-page authentication handlers.
    patterns = []
    if block_media:
        patterns.append(
            {"urlPattern": "*", "resourceType": "Media", "requestStage": "Request"}
        )
    if limit_kib:
        patterns.extend(
            {
                "urlPattern": scheme + "://*",
                "resourceType": "Image",
                "requestStage": "Response",
            }
            for scheme in ("http", "https")
        )
    limit = limit_kib * 1024
    try:
        session = await protected(
            browser.new_browser_cdp_session(), lambda cdp: cdp.detach()
        )
    except PlaywrightError:
        raise Error("invalid_browsing") from None

    pending = set()
    cleanup = None

    async def reply(method, params):
        # The page can close or navigate again before Chromium gets the reply.
        with suppress(PlaywrightError):
            await session.send(method, params)

    def paused(event):
        # Only the request ID crosses the async boundary. The CDP event can
        # contain sensitive URLs, headers and POST data.
        method = "Fetch.continueRequest"
        params = {"requestId": event["requestId"]}
        if (block_media and event.get("resourceType") == "Media") or (
            limit and _oversized(event, limit)
        ):
            method = "Fetch.failRequest"
            params["errorReason"] = "BlockedByClient"
        task = asyncio.create_task(reply(method, params))
        pending.add(task)
        task.add_done_callback(pending.discard)

    async def release():
        session.remove_listener("Fetch.requestPaused", paused)
        try:
            with suppress(PlaywrightError):
                await session.detach()
        finally:
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

    async def close():
        nonlocal cleanup
        if cleanup is None:
            cleanup = asyncio.create_task(release())
        await protected(cleanup)

    try:
        session.on("Fetch.requestPaused", paused)
        async with asyncio.timeout(10):
            await session.send("Fetch.enable", {"patterns": patterns})
    except BaseException as failure:
        await rollback(close(), failure)
        if isinstance(failure, (PlaywrightError, TimeoutError)):
            raise Error("invalid_browsing") from None
        raise
    return close
