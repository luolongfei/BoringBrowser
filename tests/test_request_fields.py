# SPDX-License-Identifier: GPL-3.0-only
"""Check raw JSON before a dict or an SDK can discard duplicate fields."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import ClientSession, UnixConnector
from aiohttp.test_utils import TestClient, TestServer
from test_gateway import CSRF, KEY, PASSWORD, check_failure, unix_service

from boringbrowser.__main__ import _stdio_requests
from boringbrowser.gateway import frontend
from boringbrowser.server import unix_app

JSON = {"Content-Type": "application/json"}


@pytest.mark.parametrize("direct", [False, True], ids=["gateway", "driver"])
async def test_duplicate_targets_rejected_before_dispatch_after_key_check(direct):
    dispatch = AsyncMock(return_value=True)
    app = unix_app(SimpleNamespace(dispatch=dispatch), {KEY: ["qa"]})
    async with unix_service(app) as sock:
        http = (
            ClientSession(
                base_url="http://localhost", connector=UnixConnector(path=str(sock))
            )
            if direct
            else TestClient(TestServer(frontend(sock)))
        )
        async with http:
            headers = {**JSON, "X-Api-Key": KEY}
            for path, body in (
                ("/rpa/run", r'{"id":"private","\u0069d":"other"}'),
                ("/rpa/stop", '{"id":"x","ifRunId":"private","ifRunId":"other"}'),
                ("/autopaste", '{"browserId":"x","url":"private","url":"other"}'),
                ("/utils/readexcel", '{"filepath":"private","filepath":"other"}'),
                (
                    "/browser/cookies/set",
                    '{"cookies":[{"value":"private","value":"other"}]}',
                ),
            ):
                await check_failure(
                    await http.post(path, data=body, headers=headers),
                    400,
                    "invalid_request",
                )
            await check_failure(
                await http.post(path, data=body, headers=JSON), 401, "unauthorized"
            )
            dispatch.assert_not_awaited()
            # The same key in independent records is valid.
            valid = {"cookies": [{"name": "one"}, {"name": "two"}]}
            reply = await http.post(path, json=valid, headers=headers)
            assert reply.status == 200 and (await reply.json())["success"]
            dispatch.assert_awaited_once_with(path, valid, ["qa"], False)


async def test_duplicate_login_and_review_fields_never_reach_the_driver(tmp_path):
    (tmp_path / "assets").mkdir()
    dispatch = AsyncMock()
    app = unix_app(SimpleNamespace(dispatch=dispatch), {})
    headers = {**JSON, **CSRF}
    password = json.dumps(PASSWORD)
    async with (
        unix_service(app) as sock,
        TestClient(TestServer(frontend(sock, tmp_path, PASSWORD))) as http,
    ):
        login = "/api/login"
        bad = '{"password":"private","password":' + password + "}"
        await check_failure(
            await http.post(login, data=bad, headers=headers), 401, "unauthorized"
        )
        good = await http.post(login, json={"password": PASSWORD}, headers=CSRF)
        assert good.status == 200
        for route, extra in (
            ("/api/v1/environments/account", '"id":"private","id":"other"'),
            (
                "/api/v1/console/create-checked",
                '"environment":{"name":"private","name":"other"}',
            ),
        ):
            body = '{"password":' + password + "," + extra + "}"
            await check_failure(
                await http.post(route, data=body, headers=headers),
                403,
                "verification_failed",
            )
        dispatch.assert_not_awaited()


async def test_stdio_rejects_duplicate_envelopes_and_recovers_on_next_frame():
    reader = asyncio.StreamReader()
    dispatch = AsyncMock(return_value=True)
    replies = []
    invalid = (
        '{"requestId":1,"requestId":2,"path":"/rpa/run","data":{}}',
        '{"path":"/rpa/run","path":"/rpa/stop","data":{}}',
        r'{"path":"/rpa/stop","data":{"id":"private","\u0069d":"other"}}',
        '{"cancel":1,"cancel":2}',
    )
    for frame in invalid:
        reader.feed_data(frame.encode() + b"\n")
    reader.feed_data(b'{"path":"/health","data":{}}\n')
    reader.feed_eof()
    await _stdio_requests(SimpleNamespace(dispatch=dispatch), reader, replies.append)
    assert replies[:-1] == [{"success": False, "code": "invalid_request"}] * len(
        invalid
    )
    assert replies[-1] == {"success": True, "data": True}
    dispatch.assert_awaited_once_with("/health", {}, "*", False)
