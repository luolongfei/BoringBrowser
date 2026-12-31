# SPDX-License-Identifier: GPL-3.0-only
"""A launch that requires CDP belongs to the client only after a successful upgrade."""

import asyncio
import tempfile
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import ClientSession, WSServerHandshakeError, web
from aiohttp.test_utils import TestClient, TestServer

from boringbrowser import Client, Driver, Error, Session
from boringbrowser.api import API
from boringbrowser.control import control
from boringbrowser.server import Relay, frontend, supervise
from boringbrowser.settings import validate_profile

KEY = "synthetic-handoff-only"


@asynccontextmanager
async def gateway(sock):
    async with (
        TestServer(frontend(sock)) as server,
        Client(server.make_url("/"), KEY) as client,
    ):
        yield client


@pytest.fixture
async def supervisor(monkeypatch):
    monkeypatch.delenv("BB_TLS_CERT", raising=False)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        sock = root / "run" / "driver.sock"
        async with supervise(root, sock, {KEY: "*"}, port=0) as api:
            api.relay._lifetime = 0.25
            yield api, sock


@pytest.fixture
async def service(supervisor, monkeypatch):
    async def echo(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            await ws.send_str(msg.data)
        return ws

    async def ready(*_):
        pass

    async def open_browser(session, *_):
        session.endpoint = str(upstream.make_url("/cdp").with_scheme("ws"))
        session.phase = "running"

    peer = web.Application()
    peer.router.add_get("/cdp", echo)
    monkeypatch.setattr(Driver, "_ensure_runtime", ready)
    monkeypatch.setattr(Session, "_open", open_browser)
    async with TestServer(peer) as upstream:
        yield supervisor


async def until(condition):
    async with asyncio.timeout(4):
        while not condition():
            await asyncio.sleep(0.01)


async def drained(api):
    await until(lambda: not api.relay.tickets and api.relay._expiry is None)


@pytest.mark.parametrize("value", [None, 0, 1, "true", [], {}])
async def test_attachment_flag_is_strict_before_launch(service, value):
    api, sock = service
    ident = api.driver.configure()
    async with gateway(sock) as client:
        with pytest.raises(Error) as failed:
            await client.call("/v1/start", id=ident, requireAttachment=value)
        assert failed.value.status == 400
    assert not api.driver.running and not api.relay.tickets


async def test_plain_and_console_launch_do_not_require_cdp(service, tmp_path):
    api, sock = service
    ids = [api.driver.configure() for _ in range(3)]
    (tmp_path / "assets").mkdir()
    password = "synthetic-test-admin"
    csrf = {"X-BB-Request": "1"}
    async with (
        gateway(sock) as client,
        TestClient(TestServer(frontend(sock, tmp_path, password))) as ui,
    ):
        await client.call("/v1/start", id=ids[0])
        await client.call("/v1/start", id=ids[1], requireAttachment=False)
        assert (
            await ui.post("/api/login", json={"password": password}, headers=csrf)
        ).ok
        response = await ui.post("/api/v1/start", json={"id": ids[2]}, headers=csrf)
        assert response.ok
        await drained(api)
        assert {row["id"] for row in await client.instances()} == set(ids)


@pytest.mark.parametrize("mode", ["temporary", "persistent", "resident"])
@pytest.mark.parametrize("route", ["/v1/start", "/browser/open"])
async def test_discovery_or_reissued_ticket_is_not_a_connection(service, mode, route):
    api, sock = service
    ident = api.driver.configure(mode=mode)
    async with gateway(sock) as client, ClientSession() as http:
        launch = await client.call(route, id=ident, requireAttachment=True)
        session = api.driver.running[ident]
        url = launch["ws"].replace("ws://", "http://", 1) + "/json/version"
        async with http.get(url) as response:
            assert response.status == 200
        await client.call("/v1/connect", id=ident, instanceId=session.id)
        # No further call or API process should be needed to trigger cleanup.
    await asyncio.wait_for(session.closed.wait(), 4)
    await drained(api)
    assert not api.driver.running
    assert not list(api.driver.store.root.glob("bb-*"))


@pytest.mark.parametrize("reissued", [False, True])
@pytest.mark.parametrize("route", ["/v1/start", "/browser/open"])
async def test_connected_then_detached_survives_the_original_deadline(
    service, reissued, route
):
    api, sock = service
    ident = api.driver.configure()
    async with gateway(sock) as client:
        launch = await client.call(route, id=ident, requireAttachment=True)
        current = api.driver.running[ident]
        ticket = await client.call("/v1/connect", id=ident) if reissued else launch
        async with ClientSession() as http, http.ws_connect(ticket["ws"]) as ws:
            await ws.send_str("test")
            assert await ws.receive_str(timeout=2) == "test"
        await until(lambda: not current.connections)
        # Retain an unused ticket as a deadline marker even if the first was consumed.
        await client.call("/v1/connect", id=ident)
    await drained(api)
    async with gateway(sock) as replacement:
        assert [row["instanceId"] for row in await replacement.instances()] == [
            current.id
        ]
        assert not current.stopping


@pytest.mark.parametrize("route", ["/v1/start", "/browser/open"])
async def test_expired_grant_cannot_stop_replacement_for_same_environment(
    service, route
):
    api, sock = service
    ident = api.driver.configure()
    async with gateway(sock) as client:
        first = await client.call(route, id=ident, requireAttachment=True)
        old = api.driver.running[ident]
        await client.stop(first)
        second = await client.call(route, id=ident)
        await drained(api)
        assert old.closed.is_set() and old.id != second["instanceId"]
        assert api.driver.running[ident].id == second["instanceId"]


async def test_incomplete_upgrade_does_not_claim_launch(service):
    api, sock = service
    entered = asyncio.Event()
    release = asyncio.Event()

    async def delayed(request):
        entered.set()
        await release.wait()
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.close()
        return ws

    ident = api.driver.configure()
    peer = web.Application()
    peer.router.add_get("/slow", delayed)
    async with (
        TestServer(peer) as upstream,
        gateway(sock) as client,
        ClientSession() as http,
    ):
        info = await client.call("/v1/start", id=ident, requireAttachment=True)
        session = api.driver.running[ident]
        session.endpoint = str(upstream.make_url("/slow").with_scheme("ws"))

        async def connect():
            async with http.ws_connect(info["ws"]) as ws:
                await ws.receive(timeout=2)

        pending = asyncio.create_task(connect())
        try:
            await asyncio.wait_for(entered.wait(), 2)
            await asyncio.wait_for(session.closed.wait(), 4)
            assert not session.connections and ident not in api.driver.running
        finally:
            release.set()
            await asyncio.gather(pending, return_exceptions=True)
        await drained(api)


async def test_resident_handoff_invalidates_deadline_of_previous_generation(service):
    api, sock = service
    ident = api.driver.configure(mode="resident")
    async with gateway(sock) as client:
        first = await client.call("/v1/start", id=ident, requireAttachment=True)
        session = api.driver.running[ident]
        await control(session, "request", {}, 0.04)
        with pytest.raises(Error, match="task_ended"):
            await asyncio.wait_for(session.checkpoint(), 2)
        await until(lambda: session.phase == "ended")
        assert session.id != first["instanceId"]
        current = await client.call("/v1/connect", id=ident)
        await drained(api)
        assert api.driver.running[ident] is session and not session.stopping
        assert current["instanceId"] == session.id


async def test_resident_expiry_invalidates_an_upgrade_already_in_progress(request):
    profile = validate_profile({"id": "sample", "seq": 1, "mode": "resident"})
    db = {"profiles": {"sample": profile}, "groups": {"default": "Default"}}
    driver = SimpleNamespace(store=SimpleNamespace(data=db), running={})
    s = Session(driver, profile, "resident", "fixed", None)
    driver.running[s.env] = s
    s.phase = "running"
    relay = Relay(public_url="ws://127.0.0.1")
    api = API(driver, relay)
    ref = {"id": s.env, "instanceId": s.id}
    issued = await api.dispatch("/v1/connect", ref, "*")
    request.addfinalizer(relay._expiry.cancel)
    token = issued["ws"].rsplit("/", 1)[1]
    upgrade = SimpleNamespace(headers={}, match_info={"ticket": token})
    entry = relay._ticket(upgrade, consume=True)
    assert relay._valid(entry) and token not in relay.tickets

    # Hold the gap between generation change and completion of route cleanup.
    closing, release = asyncio.Event(), asyncio.Event()

    async def close():
        closing.set()
        await release.wait()

    s.routes["pending"] = SimpleNamespace(close=close)
    s._remote_routes.add("pending")
    grant = await control(s, "request", {}, 30)
    paused = asyncio.create_task(api.dispatch("/v1/checkpoint", ref, "*"))
    await asyncio.sleep(0)
    assert s.phase == "paused"
    s.paused_until = 0
    expiry = asyncio.create_task(control(s, "heartbeat", grant, 30))
    try:
        await asyncio.wait_for(closing.wait(), 2)
        assert s.phase == "expiring" and s.id != ref["instanceId"]
        for path in ("/v1/connect", "/v1/stop"):
            with pytest.raises(Error, match="instance_changed"):
                await api.dispatch(path, ref, "*")
        current = {"id": s.env, "instanceId": s.id}
        with pytest.raises(Error, match="instance_busy"):
            await api.dispatch("/v1/connect", current, "*")
    finally:
        release.set()
        results = await asyncio.gather(paused, expiry, return_exceptions=True)
    assert [error.code for error in results] == ["task_ended", "control_expired"]
    assert s.phase == "ended"
    await api.dispatch("/v1/connect", current, "*")
    # Even after the same browser resumes, the stale upgrade must fail.
    assert s.phase == "running" and not relay._valid(entry)
    await api.dispatch("/v1/stop", current, "*")


async def test_unclaimed_real_browser_releases_capacity_and_temp_profile(supervisor):
    api, sock = supervisor
    api.relay._lifetime = 0.6
    ident = api.driver.configure(mode="temporary")
    async with gateway(sock) as client:
        await client.call("/v1/start", id=ident, requireAttachment=True)
        session = api.driver.running[ident]
    await asyncio.wait_for(session.closed.wait(), 10)
    assert not session.browser.is_connected()
    assert ident not in api.driver.running
    assert not list(api.driver.store.root.glob("bb-*"))
    await drained(api)


async def test_live_cdp_survives_restart_and_unclaimed_sibling_ticket(supervisor):
    api, sock = supervisor
    # Leave room for a real CDP handshake on a busy hosted runner.
    api.relay._lifetime = 2
    ident = api.driver.configure(mode="temporary")
    async with gateway(sock) as client:
        first = await client.call("/v1/start", id=ident, requireAttachment=True)
        ticket = await client.call(
            "/v1/connect", id=ident, instanceId=first["instanceId"]
        )
    # The API is now offline. Neither ticket lifetime nor CDP needs its process.
    async with ClientSession() as http, http.ws_connect(ticket["ws"]) as ws:
        await drained(api)
        await ws.send_json({"id": 1, "method": "Browser.getVersion"})
        reply = await ws.receive_json(timeout=3)
        assert reply["id"] == 1 and reply["result"]["product"]
    async with gateway(sock) as replacement:
        await replacement.stop(first)
    assert not api.driver.running


async def test_deadline_reclaims_once_and_skips_deliberate_stop(service, monkeypatch):
    api, sock = service
    api.relay._lifetime = 0.5
    stops = Counter()
    original = Session.stop

    async def count_stop(session):
        stops[session.id] += 1
        await original(session)

    monkeypatch.setattr(Session, "stop", count_stop)
    a, b, c = [api.driver.configure() for _ in range(3)]
    async with gateway(sock) as client:

        async def start(ident):
            return await client.call("/v1/start", id=ident, requireAttachment=True)

        launches = await asyncio.gather(*(start(ident) for ident in (a, b, c)))
        abandoned, stopped, attached = (api.driver.running[k] for k in (a, b, c))
        # Keep the session objects alive. Even a stopped session's weakref still
        # resolves in this test, so cleanup must recheck ownership.
        for _ in range(3):
            await client.call("/v1/connect", id=a)
        await client.stop(launches[1])
        async with ClientSession() as http, http.ws_connect(launches[2]["ws"]) as ws:
            await ws.send_str("connected")
            assert await ws.receive_str(timeout=2) == "connected"
        await until(lambda: not attached.connections)
        await drained(api)
        await asyncio.wait_for(abandoned.closed.wait(), 2)
        assert stops == {abandoned.id: 1, stopped.id: 1}
        assert not attached.stopping
        await client.stop(launches[2])
        assert stops[attached.id] == 1
        assert not api.driver.running


async def test_unconfirmed_pause_must_not_orphan_an_unclaimed_launch(service):
    api, sock = service
    ident = api.driver.configure()
    async with gateway(sock) as client:
        await client.call("/v1/start", id=ident, requireAttachment=True)
        current = api.driver.running[ident]
        # The admin requested control, but no caller ever reached a checkpoint.
        await control(current, "request", {}, 0.4)
        await asyncio.wait_for(current.closed.wait(), 3)
        await drained(api)
        assert ident not in api.driver.running and not current.connections


@pytest.mark.parametrize("early_release", [False, True])
async def test_confirmed_human_control_is_preserved_at_deadline(service, early_release):
    api, sock = service
    ident = api.driver.configure()
    async with gateway(sock) as client:
        info = await client.call("/v1/start", id=ident, requireAttachment=True)
        current = api.driver.running[ident]
        owner = await control(current, "request", {}, 8)
        waiting = asyncio.create_task(current.checkpoint())
        try:
            await until(lambda: current.phase == "paused")
            if not early_release:
                await drained(api)
            assert not current.stopping and not waiting.done()
            await control(current, "release", owner, 8)
            await asyncio.wait_for(waiting, 2)
            if early_release:
                assert api.relay._unclaimed
                await drained(api)
                # Allow the task scheduled by _expire to run.
                await asyncio.sleep(0)
            assert not current.stopping and api.driver.running[ident] is current
        finally:
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)
        await client.stop(info)


@pytest.mark.parametrize("first_attached", [False, True])
async def test_scoped_cleanup_ignores_another_claim_even_after_detach(
    service, first_attached
):
    api, sock = service
    api.relay._lifetime = 3
    ident = api.driver.configure(mode="temporary")
    async with gateway(sock) as client, ClientSession() as http:
        start = await client.launch(ident, requireAttachment=True)
        session = api.driver.running[ident]
        ref = {"id": ident, "instanceId": session.id, "ifStartId": start["startId"]}
        assert "startId" not in (await client.instances())[0]
        if first_attached:
            async with http.ws_connect(start["ws"]) as first:
                await first.send_str("first")
                assert await first.receive_str(timeout=2) == "first"
            await until(lambda: not session.connections)
        other = await client.connect(ident, instance_id=session.id)
        assert "startId" not in other
        async with http.ws_connect(other["ws"]) as ws:
            await ws.send_str("other")
            assert await ws.receive_str(timeout=2) == "other"
            await client.call("/v1/stop", **ref)
            await client.call("/v1/finish", **ref)
            assert not session.stopping
        await until(lambda: not session.connections)
        await client.call("/v1/stop", **ref)
        await client.call("/v1/finish", **ref)
        assert not session.stopping
        await client.stop(start)
        assert session.closed.is_set()


@pytest.mark.parametrize("connected", [False, True])
async def test_scoped_rollback_ignores_discovery_and_rejected_guards(
    service, connected
):
    api, sock = service
    api.relay._lifetime = 3
    ident = api.driver.configure(mode="resident")
    async with gateway(sock) as client, ClientSession() as http:
        start = await client.launch(ident, requireAttachment=True)
        session = api.driver.running[ident]
        ref = {"id": ident, "instanceId": session.id}
        await client.connect(ident)
        if connected:
            async with http.ws_connect(start["ws"]) as first:
                await first.send_str("first")
                assert await first.receive_str(timeout=2) == "first"
            await until(lambda: not session.connections)
        for invalid in (None, 0, "missing"):
            with pytest.raises(Error, match="invalid_request"):
                await client.call("/v1/stop", **ref, ifStartId=invalid)
        with pytest.raises(Error, match="invalid_request"):
            await client.call("/v1/stop", id=ident, ifStartId=start["startId"])
        await client.call("/v1/stop", **ref, ifStartId="f" * 32)
        assert not session.stopping
        await client.call("/v1/stop", **ref, ifStartId=start["startId"])
        assert session.closed.is_set()


@pytest.mark.parametrize("connected", [False, True])
async def test_scoped_cleanup_respects_confirmed_control_and_release(
    service, connected
):
    api, sock = service
    api.relay._lifetime = 3
    ident = api.driver.configure(mode="temporary")
    async with gateway(sock) as client, ClientSession() as http:
        start = await client.launch(ident, requireAttachment=True)
        session = api.driver.running[ident]
        ref = {"id": ident, "instanceId": session.id, "ifStartId": start["startId"]}
        if connected:
            async with http.ws_connect(start["ws"]) as first:
                await first.send_str("first")
                assert await first.receive_str(timeout=2) == "first"
            await until(lambda: not session.connections)
        ticket = await control(session, "request", {}, 8)
        waiting = asyncio.create_task(session.checkpoint())
        try:
            await until(lambda: session.phase == "paused")
            await client.call("/v1/stop", **ref)
            await client.call("/v1/finish", **ref)
            assert not session.stopping
            await control(session, "release", ticket, 8)
            await asyncio.wait_for(waiting, 2)
            await client.call("/v1/stop", **ref)
            assert not session.stopping
            await client.call("/v1/finish", **ref)
            assert session.closed.is_set() is connected
            if not connected:
                await client.stop(start)
        finally:
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)


@pytest.mark.parametrize("mode", ["temporary", "persistent", "resident"])
@pytest.mark.parametrize("end", ["release", "expire"])
async def test_operator_only_needs_receipt_then_returns_to_preview(service, mode, end):
    api, _ = service
    ident = api.driver.configure(mode=mode)
    launched = await api.dispatch("/v1/console/start", {"id": ident}, "*", True)
    s = api.driver.running[ident]
    assert launched == s.info() and not api.relay.tickets
    assert not s.start_owner and not s.attachment_pending
    ref = {"id": ident, "instanceId": s.id}

    async def window(op, **extra):
        return await api.dispatch("/v1/window/" + op, ref | extra, "*", True)

    ticket = await window("request")
    assert s.phase == "running" and s.ready.is_set()
    with pytest.raises(Error, match="pause_not_confirmed"):
        await window("key", key="Enter", **ticket)
    with pytest.raises(Error, match="control_expired"):
        await window("heartbeat", ticket="wrong")
    assert (await window("heartbeat", **ticket))["state"] == "paused"
    assert not s.ready.is_set()
    with pytest.raises(Error, match="instance_busy"):
        await api.dispatch("/v1/connect", ref, "*")
    if end == "release":
        await window("release", **ticket)
    else:
        s.paused_until = 0
        with pytest.raises(Error, match="control_expired"):
            await window("heartbeat", **ticket)
    assert s.control is None and s.timeout_task is None
    assert s.ready.is_set() and s.info() == launched
    with pytest.raises(Error, match="control_expired"):
        await window("release", **ticket)
    await window("release", **await window("request"))


@pytest.mark.parametrize("claim", ["socket", "checkpoint", "plain", "detached"])
async def test_operator_only_cannot_bypass_program_checkpoint(service, claim):
    api, sock = service
    ident = api.driver.configure()
    path = "/v1/start" if claim == "plain" else "/v1/console/start"
    await api.dispatch(path, {"id": ident}, "*", True)
    s = api.driver.running[ident]
    ref = {"id": ident, "instanceId": s.id}
    ticket = await control(s, "request", {"deferUntilHeartbeat": True}, 30)
    async with gateway(sock) as client, ClientSession() as http:
        if claim == "checkpoint":
            await client.call("/v1/checkpoint", **ref)
        if claim in ("socket", "detached"):
            connection = await client.call("/v1/connect", **ref)
            ws = await http.ws_connect(connection["ws"])
            await ws.send_str("claim")
            assert await ws.receive_str(timeout=2) == "claim"
            if claim == "detached":
                await ws.close()
                await until(lambda: not s.connections)
        renewed = await control(s, "heartbeat", ticket, 30)
        assert renewed["state"] == "pause_requested" and s.ready.is_set()
        checkpoint = asyncio.create_task(client.call("/v1/checkpoint", **ref))
        await until(lambda: s.phase == "paused")
        assert not checkpoint.done()
        await control(s, "release", ticket, 30)
        assert (await asyncio.wait_for(checkpoint, 2))["state"] == "running"
        if claim == "socket":
            await ws.close()


async def test_operator_only_denies_late_upgrade_and_never_grants_by_lookup(service):
    api, sock = service
    ident = api.driver.configure()
    await api.dispatch("/v1/console/start", {"id": ident}, "*", True)
    s = api.driver.running[ident]
    async with gateway(sock) as client, ClientSession() as http:
        conn = await client.call("/v1/connect", id=ident, instanceId=s.id)
        url = conn["ws"].replace("ws://", "http://", 1) + "/json/version"
        async with http.get(url) as response:
            assert response.ok
        ticket = await control(s, "request", {}, 30)
        assert (await control(s, "heartbeat", ticket, 30))["state"] == "paused"
        with pytest.raises(WSServerHandshakeError) as failed:
            await http.ws_connect(conn["ws"])
        assert failed.value.status == 403 and not s.connections
        await control(s, "release", ticket, 30)


async def test_operator_only_start_requires_console_and_saved_settings(
    service, tmp_path
):
    api, sock = service
    ident = api.driver.configure()
    path = "/v1/console/start"
    profile = {"id": ident}
    (tmp_path / "assets").mkdir()
    password = "synthetic-console-password"
    headers = {"X-BB-Request": "1"}
    async with (
        gateway(sock) as client,
        TestClient(TestServer(frontend(sock, tmp_path, password))) as ui,
    ):
        with pytest.raises(Error, match="forbidden"):
            await client.call(path, **profile)
        with pytest.raises(Error, match="forbidden"):
            await api.dispatch(path, profile, [], True)
        assert (
            await ui.post("/api" + path, json=profile, headers=headers)
        ).status == 401
        assert (
            await ui.post("/api/login", json={"password": password}, headers=headers)
        ).ok
        for extra in ({"proxy": {}}, {"headed": True}, {"requireAttachment": False}):
            denied = await ui.post("/api" + path, json=profile | extra, headers=headers)
            assert denied.status == 400
        assert not api.driver.running
        response = await ui.post("/api" + path, json=profile, headers=headers)
        assert (
            response.ok
            and (await response.json())["data"] == api.driver.running[ident].info()
        )
        assert not api.relay.tickets
