# SPDX-License-Identifier: GPL-3.0-only
"""One-use CDP tickets and task ownership against a loopback relay, no browser."""

import asyncio
import traceback
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Client, Error

OWNER = {"id": "local", "instanceId": "original"}
KEY = "synthetic_api_key"
TICKET = "t" * 43
PRIVATE = "synthetic_private_reply"
VERSION = {"product": "Chrome/121", "protocolVersion": "1.3"}


def redacted(error):
    rendered = repr(error) + "".join(traceback.format_exception(error))
    if any(secret in rendered for secret in (KEY, TICKET, PRIVATE)):
        pytest.fail("private CDP details in exception", pytrace=False)
    assert error.__cause__ is None and error.__context__ is None


@pytest.fixture
async def relay():
    peer = SimpleNamespace(
        fault=None,
        requests=[],
        commands=[],
        held=asyncio.Event(),
        closed=asyncio.Event(),
    )

    async def serve(request):
        peer.requests.append(request.headers)
        if peer.fault == "redirect" and len(peer.requests) == 1:
            raise web.HTTPTemporaryRedirect(location=f"/elsewhere/connect/{TICKET}")
        if peer.fault == "disconnect":
            request.transport.close()
            return web.Response()
        socket = peer.socket = web.WebSocketResponse()
        await socket.prepare(request)
        try:
            if peer.fault == "rejected":
                await socket.close(code=1008)
                return socket
            async for message in socket:
                command = message.json()
                peer.commands.append(command)
                method = command["method"]
                if peer.fault == "hold" or method == "Fixture.hold":
                    peer.held.set()
                    continue  # Keep reading so the peer can still acknowledge close.
                reply = {"id": command["id"], "result": command.get("params", {})}
                if "sessionId" in command:
                    reply["sessionId"] = command["sessionId"]
                if method == "Browser.getVersion":
                    reply["result"] = VERSION
                # A later valid frame cannot repair a protocol mismatch.
                elif method == "Fixture.wrongId":
                    await socket.send_json({**reply, "id": command["id"] + 1})
                elif method == "Fixture.floatId":
                    await socket.send_json({**reply, "id": float(command["id"])})
                elif method == "Fixture.wrongSession":
                    await socket.send_json({**reply, "sessionId": "unrelated"})
                elif method == "Fixture.invalid":
                    await socket.send_str("{" + PRIVATE)
                elif method == "Fixture.error":
                    reply.pop("result")
                    reply["error"] = {"code": -32000, "message": PRIVATE}
                else:
                    await socket.send_json({"method": "Fixture.event", "params": {}})
                await socket.send_json(reply)
        finally:
            peer.closed.set()
        return socket

    app = web.Application()
    app.router.add_get("/{path:.*}", serve)
    async with TestServer(app) as server, Client("http://127.0.0.1:1", KEY) as api:
        ws = str(server.make_url(f"/prefix/connect/{TICKET}").with_scheme("ws"))
        peer.info = {**OWNER, "ws": ws, "http": TICKET, "httpUrl": ws}
        peer.api = api
        api.call = AsyncMock(return_value=peer.info)
        yield peer


@pytest.mark.parametrize("fault", ["redirect", "disconnect", "rejected"])
async def test_failed_upgrade_is_never_repeated_or_delivered(relay, fault):
    relay.fault = fault
    with pytest.raises(Error) as failure:
        async with relay.api.attach_cdp(relay.info):
            pytest.fail("unclaimed attachment was delivered")
    redacted(failure.value)
    assert len(relay.requests) == 1
    relay.api.call.assert_not_awaited()


@pytest.mark.parametrize(
    "old,new",
    [
        ("ws://", "http://"),
        ("ws://", "ws://user:password@"),
        (TICKET, TICKET[:-1]),
        (TICKET, TICKET + "/extra"),
        (TICKET, TICKET + "?query"),
        (TICKET, TICKET + "#fragment"),
        ("/connect/", "/other/"),
    ],
)
async def test_invalid_ticket_rejected_before_io(relay, old, new):
    relay.info["ws"] = relay.info["ws"].replace(old, new)
    with pytest.raises(Error) as failure:
        async with relay.api.attach_cdp(relay.info):
            pytest.fail("invalid ticket delivered")
    redacted(failure.value)
    assert not relay.requests


async def test_lease_outlives_http_and_keeps_original_owner(relay):
    api = relay.api
    async with api.attach_cdp(relay.info) as session:
        assert len(relay.requests) == 1
        headers = relay.requests[0]
        for name in ("Origin", "Cookie", "Authorization", "X-Api-Key"):
            assert name not in headers
        assert not {"ws", "http", "httpUrl"}.intersection(session.info)
        await api.close()
        params = {"sessionId": "child", "value": 17}
        assert await session.send("Fixture.echo", params, session_id="page") == params
        assert await session.send("Fixture.echo") == {}
        session.info.update(id="peer", instanceId="replacement")
        await session.checkpoint()
        await api.resources(session)
    await asyncio.wait_for(relay.closed.wait(), 2)
    assert [m["method"] for m in relay.commands] == [
        "Browser.getVersion",
        "Fixture.echo",
        "Fixture.echo",
    ]
    assert relay.commands[1]["sessionId"] == "page"
    assert "sessionId" not in relay.commands[2]
    assert api.call.await_args_list == [
        call("/v1/checkpoint", **OWNER),
        call("/v1/instances/resources", **OWNER),
    ]
    with pytest.raises(Error):
        await session.send("Fixture.afterClose")


@pytest.mark.parametrize(
    "fault", ["wrongId", "floatId", "wrongSession", "invalid", "error"]
)
async def test_bad_replies_do_not_escape_or_reach_later_commands(relay, fault):
    async with relay.api.attach_cdp(relay.info) as session:
        with pytest.raises(Error) as failure:
            await session.send("Fixture." + fault, session_id="page", timeout=1)
        redacted(failure.value)
        if fault != "error":  # A valid CDP error is a reply to one command.
            with pytest.raises(Error):
                await session.send("Fixture.afterFault")
    assert len(relay.commands) == 2


async def test_unsent_invalid_commands_do_not_consume_the_socket(relay):
    async with relay.api.attach_cdp(relay.info) as session:
        for options in (
            {"timeout": True},
            {"timeout": 0},
            {"timeout": float("inf")},
            {"session_id": ""},
            {"params": []},
            {"params": {"number": float("nan")}},
        ):
            with pytest.raises(Error) as failure:
                await session.send("Fixture.bad", **options)
            redacted(failure.value)
        assert await session.send("Fixture.next") == {}
    assert [m["method"] for m in relay.commands] == [
        "Browser.getVersion",
        "Fixture.next",
    ]


async def test_queued_timeout_and_cancel_leave_the_current_command_intact(relay):
    async with asyncio.timeout(5), relay.api.attach_cdp(relay.info) as session:
        active = asyncio.create_task(session.send("Fixture.hold"))
        try:
            await relay.held.wait()
            with pytest.raises(Error):
                await session.send("Fixture.queue", timeout=0.05)
            waiting = asyncio.create_task(session.send("Fixture.cancel"))
            await asyncio.sleep(0)
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
            assert len(relay.commands) == 2
            await relay.socket.send_json({"id": relay.commands[1]["id"], "result": {}})
            assert await active == {}
            assert await session.send("Fixture.next") == {}
        finally:
            active.cancel()
            await asyncio.gather(active, return_exceptions=True)


@pytest.mark.parametrize("cancel", [True, False])
async def test_abandoned_inflight_command_retires_socket(relay, cancel):
    async with asyncio.timeout(5), relay.api.attach_cdp(relay.info) as session:
        task = asyncio.create_task(
            session.send("Fixture.hold", timeout=3 if cancel else 0.1)
        )
        await relay.held.wait()
        queued = asyncio.create_task(session.send("Fixture.queued"))
        await asyncio.sleep(0)
        if cancel:
            task.cancel()
        with pytest.raises(asyncio.CancelledError if cancel else Error):
            await task
        with pytest.raises(Error):
            await queued
        await relay.closed.wait()
        assert len(relay.commands) == 2


@pytest.mark.parametrize("owned", [True, False])
async def test_close_during_handshake_releases_only_newly_launched_owner(relay, owned):
    api = relay.api
    relay.fault = "hold"

    async def work():
        scope = (
            api.cdp_task("local", requireAttachment=False)
            if owned
            else api.attach_cdp(relay.info)
        )
        async with scope:
            pytest.fail("stale handshake delivered")

    async with asyncio.timeout(5):
        job = asyncio.create_task(work())
        await relay.held.wait()
        relay.info.update(id="peer", instanceId="replacement")
        await api.close()
        async with api:
            if not relay.socket.closed:
                await relay.socket.send_json(
                    {"id": relay.commands[0]["id"], "result": VERSION}
                )
            with pytest.raises(Error):
                await job
        await relay.closed.wait()
    expected = [
        call("/v1/start", id="local", requireAttachment=True),
        call("/v1/stop", **OWNER),
    ]
    assert api.call.await_args_list == (expected if owned else [])


@pytest.mark.parametrize("delivered", [False, True])
async def test_repeated_cancellation_joins_cleanup_for_the_right_phase(
    relay, delivered
):
    entered, release, done = asyncio.Event(), asyncio.Event(), asyncio.Event()
    if not delivered:
        relay.fault = "hold"

    async def cleanup(_):
        entered.set()
        await release.wait()
        done.set()

    api = relay.api
    api.stop, api.finish = (
        AsyncMock(side_effect=cleanup),
        AsyncMock(side_effect=cleanup),
    )

    async def work():
        async with api.cdp_task("local") as session:
            await session.send("Fixture.hold")

    async with asyncio.timeout(5):
        job = asyncio.create_task(work())
        try:
            await relay.held.wait()
            job.cancel("first")
            await entered.wait()
            job.cancel("again")
            await asyncio.sleep(0)
            assert not job.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError, match="first"):
            await job
        await relay.closed.wait()
    assert done.is_set()
    assert api.stop.await_args_list == ([] if delivered else [call(OWNER)])
    assert api.finish.await_args_list == ([call(OWNER)] if delivered else [])


@pytest.mark.parametrize("fail", [True, False])
async def test_task_finishes_original_generation_once_and_keeps_primary_error(
    relay, fail
):
    api = relay.api
    primary = LookupError("body")

    async def run():
        async with api.cdp_task("local", mode="resident", wait_ms=10) as session:
            session.info.update(id="peer", instanceId="replacement")
            if fail:
                api.call.side_effect = Error("cleanup_failed")
                raise primary

    if fail:
        with pytest.raises(LookupError) as caught:
            await run()
        assert caught.value is primary
    else:
        await run()
    await asyncio.wait_for(relay.closed.wait(), 2)
    assert api.call.await_args_list == [
        call(
            "/v1/start", id="local", mode="resident", wait_ms=10, requireAttachment=True
        ),
        call("/v1/finish", **OWNER),
    ]


@pytest.mark.parametrize("delivered", [False, True])
async def test_scoped_cleanup_pins_server_guard_and_never_exposes_it(relay, delivered):
    client = relay.api
    start = "1a" * 16
    relay.info["startId"] = start
    client.call = AsyncMock(return_value=relay.info)
    if delivered:
        async with client.cdp_task("local") as task:
            assert "startId" not in task.info
            task.info.update(startId="2b" * 16, ifStartId="3c" * 16)
            relay.info["startId"] = "4d" * 16
    else:
        relay.info["ws"] = "invalid"
        with pytest.raises(Error):
            async with client.cdp_task("local"):
                pytest.fail("invalid connection delivered")
    assert client.call.await_args_list == [
        call("/v1/start", id="local", requireAttachment=True),
        call("/v1/finish" if delivered else "/v1/stop", **OWNER, ifStartId=start),
    ]


@pytest.mark.parametrize("invalid", ["", None, False, "a" * 31, "b" * 33])
async def test_malformed_guard_cannot_downgrade_to_unconditional_stop(relay, invalid):
    relay.api.call = AsyncMock(return_value=dict(relay.info, startId=invalid))
    with pytest.raises(Error, match="invalid_response"):
        async with relay.api.cdp_task("local"):
            pytest.fail("malformed guard was accepted")
    relay.api.call.assert_awaited_once_with(
        "/v1/start", id="local", requireAttachment=True
    )
    assert not relay.requests


@pytest.mark.parametrize("method", ["stop", "finish"])
@pytest.mark.parametrize("guard", [True, False])
async def test_successful_explicit_end_finishes_only_that_scope(relay, method, guard):
    client = relay.api
    if guard:
        relay.info["startId"] = "2" * 32
    async with client.cdp_task("local") as session:
        session.info.update(id="mutated", instanceId="another")
        await getattr(client, method)(session.info)
    assert client.call.await_args_list == [
        call("/v1/start", id="local", requireAttachment=True),
        call("/v1/" + method, **OWNER),
    ]
    assert not client._unfinished


@pytest.mark.parametrize("other", [True, False])
async def test_unrelated_or_failed_stop_never_suppresses_cleanup(relay, other):
    client = relay.api
    start = "a" * 32
    relay.info["startId"] = start
    client.call.side_effect = [
        relay.info,
        {} if other else Error("instance_changed", 409),
        Error("not_running", 409),
    ]
    with pytest.raises(Error, match="not_running"):
        async with client.cdp_task("local") as session:
            if other:
                await client.stop({"id": "local", "instanceId": "previous"})
            else:
                with pytest.raises(Error, match="instance_changed"):
                    await client.stop(session)
    assert client.call.await_args_list[-1] == call(
        "/v1/finish", **OWNER, ifStartId=start
    )
    assert not client._unfinished


async def test_stop_then_callback_failure_preserves_original_failure(relay):
    client = relay.api
    with pytest.raises(RuntimeError, match="callback"):
        async with client.cdp_task("local") as session:
            await client.stop(session)
            raise RuntimeError("callback")
    assert client.call.await_count == 2
    assert not client._unfinished
