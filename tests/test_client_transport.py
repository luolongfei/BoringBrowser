# SPDX-License-Identifier: GPL-3.0-only
"""Transport errors must not put private headers or upstream content in SDK logs."""

import asyncio
import traceback

import pytest
from aiohttp import ClientTimeout, web
from aiohttp.test_utils import TestServer

from boringbrowser import Client, Error

KEY = "synthetic_private_key"
BODY = "synthetic error body"


@pytest.mark.parametrize(
    "kind,code,status",
    [
        ("html", "invalid_response", 502),
        ("broken", "invalid_response", 502),
        ("array", "invalid_response", 502),
        ("unsafe", "request_failed", 409),
        ("object", "request_failed", 409),
        ("reflected", "request_failed", 409),
        ("prefixed", "request_failed", 409),
        ("unknown", "request_failed", 409),
        ("long", "request_failed", 409),
        ("driver", "environment_busy", 409),
        ("disconnect", "driver_disconnected", 502),
    ],
)
async def test_remote_errors_are_redacted(kind, code, status):
    calls = 0

    async def respond(request):
        nonlocal calls
        calls += 1
        if kind == "html":
            return web.Response(text=BODY, content_type="text/html", status=502)
        if kind in ("broken", "array"):
            text = '{"truncated":' if kind == "broken" else "[]"
            return web.Response(text=text, content_type="application/json")
        if kind == "disconnect":
            request.transport.close()
            return web.Response()
        value = {
            "unsafe": BODY,
            "reflected": request.headers["X-Api-Key"],
            "prefixed": "bad_" + request.headers["X-Api-Key"],
            "unknown": "arbitrary_response_value",
            "object": {"detail": BODY},
            "long": "x" * 81,
            "driver": "environment_busy",
        }[kind]
        return web.json_response(
            {"success": False, "code": value, "msg": BODY}, status=409
        )

    app = web.Application()
    app.router.add_post("/v1/start", respond)
    async with TestServer(app) as peer, Client(peer.make_url("/"), KEY) as client:
        with pytest.raises(Exception) as failed:
            await client.launch("synthetic")
        error = failed.value
        # Even a failing test should not print a transport exception with headers.
        rendered = repr(error) + "".join(traceback.format_exception(error))
        if KEY in rendered or BODY in rendered:
            pytest.fail("unredacted SDK error", pytrace=False)
        assert isinstance(error, Error)
        assert error.__context__ is None
        assert (error.code, error.status) == (code, status)
        assert calls == 1


@pytest.mark.parametrize("cancel", [False, True])
async def test_timeout_is_distinct_from_caller_cancellation(monkeypatch, cancel):
    entered, release = asyncio.Event(), asyncio.Event()

    async def respond(request):
        entered.set()
        await release.wait()
        return web.json_response({"success": True, "data": {}})

    app = web.Application()
    app.router.add_post("/v1/health", respond)
    if not cancel:
        monkeypatch.setattr(
            "boringbrowser.client.ClientTimeout", lambda **_: ClientTimeout(total=0.1)
        )
    async with TestServer(app) as peer, Client(peer.make_url("/"), KEY) as client:
        task = asyncio.create_task(client.call("/v1/health"))
        try:
            if cancel:
                await asyncio.wait_for(entered.wait(), 2)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                with pytest.raises(Error) as failed:
                    await asyncio.wait_for(task, 2)
                assert (failed.value.code, failed.value.status) == (
                    "request_timeout",
                    504,
                )
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("invalid", [None, 1, "", "  ", "sample\r\nheader"])
def test_invalid_key_is_rejected_before_connecting(invalid):
    with pytest.raises(Error, match="invalid_api_key"):
        Client("http://127.0.0.1:1", invalid)


async def test_even_a_known_error_code_cannot_echo_the_trimmed_api_key():
    async def reflect(request):
        return web.json_response(
            {"success": False, "code": request.headers["X-Api-Key"].strip()},
            status=403,
        )

    app = web.Application()
    app.router.add_post("/v1/groups", reflect)
    async with (
        TestServer(app) as peer,
        Client(peer.make_url("/"), " forbidden ") as client,
    ):
        with pytest.raises(Error, match="^request_failed$") as failed:
            await client.groups()
        assert failed.value.status == 403


def test_published_sdk_error_codes_match_the_driver():
    from pathlib import Path

    with pytest.MonkeyPatch.context() as paths:
        paths.syspath_prepend(str(Path(__file__).resolve().parents[1]))
        from tools.sdk_errors import outputs

    for path, expected in outputs().items():
        assert path.read_text(encoding="utf-8") == expected, (
            "Run python tools/sdk_errors.py"
        )
