# SPDX-License-Identifier: GPL-3.0-only
"""RPA receipts and transport behavior without a driver or browser."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from aiohttp import ClientTimeout, web
from aiohttp.test_utils import TestServer

from boringbrowser import Client, Error

RUN = "/rpa/run"
STOP = "/rpa/stop"
STATUS = "/v1/rpa/status"
ID = "smoke_test"
TOKEN = "a" * 32
RECEIPT = {"id": ID, "browserId": "profile", "state": "running", "runId": TOKEN}


def site(handler):
    app = web.Application()
    app.router.add_post("/{path:.*}", handler)
    return TestServer(app)


async def test_registered_id_actions_are_distinct_from_instance_commands():
    seen = []

    async def handle(req):
        assert req.headers["X-Api-Key"] == "fixture"
        body = await req.json()
        seen.append((req.path, body))
        state = {RUN: "running", STOP: "stopped", STATUS: "completed"}[req.path]
        return web.json_response(
            {
                "success": True,
                "data": dict(RECEIPT, state=state, instanceId="inst", extra="ignored"),
            }
        )

    async with site(handle) as peer, Client(peer.make_url("/"), "fixture") as client:
        started = await client.run_rpa(ID)
        assert started == dict(RECEIPT, instanceId="inst")
        assert (await client.rpa_status(ID))["state"] == "completed"
        assert (await client.stop_rpa(ID, if_run_id=started["runId"]))[
            "state"
        ] == "stopped"
        await client.stop_rpa(ID)
    assert seen == [
        (RUN, {"id": ID}),
        (STATUS, {"id": ID}),
        (STOP, {"id": ID, "ifRunId": TOKEN}),
        (STOP, {"id": ID}),
    ]


@pytest.mark.parametrize("value", ["", "../run", "a" * 65, 7, None, False, {}])
async def test_invalid_id_or_guard_never_sends_an_unguarded_stop(value):
    client = Client("http://127.0.0.1:1", "fixture")
    client.call = AsyncMock()
    for method in (client.run_rpa, client.rpa_status, client.stop_rpa):
        with pytest.raises(Error, match="^invalid_id$"):
            await method(value)
    with pytest.raises(Error, match="^invalid_id$"):
        await client.stop_rpa(ID, if_run_id=value)
    client.call.assert_not_awaited()


@pytest.mark.parametrize(
    "path,status,code,expected",
    [
        (RUN, 200, "not_found", "not_found"),
        (RUN, 200, "forbidden", "forbidden"),
        (RUN, 200, "environment_busy", "environment_busy"),
        (STOP, 200, "instance_changed", "instance_changed"),
        (STATUS, 403, "forbidden", "forbidden"),
        (STATUS, 401, "unauthorized", "unauthorized"),
        (RUN, 200, "sensitive text", "request_failed"),
    ],
)
async def test_http_200_compat_failures_and_native_permissions(
    path, status, code, expected
):
    seen = []

    async def handle(req):
        seen.append(req.path)
        return web.json_response(
            {"success": False, "code": code, "msg": "private", "data": RECEIPT},
            status=status,
        )

    async with site(handle) as peer, Client(peer.make_url("/"), "fixture") as client:
        action = {
            RUN: client.run_rpa,
            STOP: client.stop_rpa,
            STATUS: client.rpa_status,
        }[path]
        with pytest.raises(Error) as failure:
            await action(ID)
        assert (failure.value.code, failure.value.status) == (expected, status)
    assert seen == [path]


async def test_receipt_validation_and_failed_status_redaction():
    client = Client("http://127.0.0.1:1", "forbidden")
    client.call = AsyncMock()
    for change in [
        {"id": "other"},
        {"browserId": "../x"},
        {"state": "unknown"},
        {"instanceId": None},
        {"state": "idle"},
        {"runId": None},
        {"runId": "A" * 32},
    ]:
        client.call.return_value = RECEIPT | change
        with pytest.raises(Error, match="^invalid_response$"):
            await client.rpa_status(ID)
    idle = dict(RECEIPT, state="idle", runId=None)
    client.call.return_value = idle
    assert await client.rpa_status(ID) == idle
    with pytest.raises(Error, match="^invalid_response$"):
        await client.run_rpa(ID)
    with pytest.raises(Error, match="^instance_changed$"):
        await client.stop_rpa(ID, if_run_id=TOKEN)
    for code in ("forbidden", "private response", {}, "wait_timeout"):
        client.call.return_value = dict(RECEIPT, state="failed", error=code)
        status = await client.rpa_status(ID)
        assert status["error"] == (
            "wait_timeout" if code == "wait_timeout" else "request_failed"
        )


@pytest.mark.parametrize("action", ["timeout", "cancel", "stop"])
async def test_lost_start_can_be_queried_without_retry_or_implicit_stop(
    monkeypatch, action
):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def handle(req):
        calls.append(req.path)
        if req.path == RUN:
            entered.set()
            await release.wait()
            return web.json_response({"success": False, "code": "task_ended"})
        if req.path == STOP:
            assert await req.json() == {"id": ID, "ifRunId": TOKEN}
            release.set()
        state = "stopped" if release.is_set() else "starting"
        return web.json_response({"success": True, "data": dict(RECEIPT, state=state)})

    async with site(handle) as peer, Client(peer.make_url("/"), "fixture") as client:
        if action == "timeout":
            monkeypatch.setattr(
                "boringbrowser.client.ClientTimeout",
                lambda **_: ClientTimeout(total=0.15),
            )
        pending = asyncio.create_task(client.run_rpa(ID))
        try:
            async with asyncio.timeout(3):
                await entered.wait()
                assert client._wait_pools["rpa"] is not client._http
                if action == "cancel":
                    pending.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await pending
                elif action == "timeout":
                    with pytest.raises(Error, match="^request_timeout$"):
                        await pending
                    monkeypatch.undo()
                else:
                    stopped = await client.stop_rpa(ID, if_run_id=TOKEN)
                    assert stopped["state"] == "stopped"
                    with pytest.raises(Error, match="^task_ended$"):
                        await pending
                first = await client.rpa_status(ID)
                assert first == await client.rpa_status(ID)
                assert first["state"] == ("stopped" if action == "stop" else "starting")
        finally:
            release.set()
            await asyncio.gather(pending, return_exceptions=True)
    assert calls == [RUN, *([STOP] if action == "stop" else []), STATUS, STATUS]
