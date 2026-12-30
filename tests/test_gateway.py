# SPDX-License-Identifier: GPL-3.0-only
"""Exercise both gateways against a private Unix socket and a synthetic CDP peer."""

import asyncio
import gzip
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import ClientSession, WSServerHandshakeError, web
from aiohttp.test_utils import TestClient, TestServer

from boringbrowser.gateway import desktop_mode, frontend
from boringbrowser.server import Relay, unix_app

KEY = "gateway-test-key-for-single-group"
PASSWORD = "gateway-test-login-only"
CSRF = {"X-BB-Request": "1"}


class Probe:
    async def dispatch(self, path, body, scope, admin):
        return {"scope": scope, "admin": admin, "path": path}


@pytest.fixture
async def socket_path():
    # Keep the path short enough for AF_UNIX on macOS.
    with tempfile.TemporaryDirectory(dir="/tmp") as root:
        path = Path(root) / "driver.sock"
        runner = web.AppRunner(unix_app(Probe(), {KEY: ["tests"]}), access_log=None)
        await runner.setup()
        try:
            await web.UnixSite(runner, str(path)).start()
            yield path
        finally:
            await runner.cleanup()


async def test_api_uses_only_key_scope(socket_path):
    async with TestClient(TestServer(frontend(socket_path))) as client:
        headers = {"X-Internal-Admin": "1", **CSRF}
        for token in ("", "wrong", KEY):
            if token:
                headers["X-Api-Key"] = token
            async with client.post("/v1/groups", json={}, headers=headers) as response:
                data = await response.json()
                if token != KEY:
                    assert response.status == 401
                    assert data["code"] == "unauthorized"
                else:
                    assert response.status == 200
                    assert data["data"] == {
                        "scope": ["tests"],
                        "admin": False,
                        "path": "/v1/groups",
                    }
                    assert response.headers["Cache-Control"] == "no-store"


async def test_admin_caches_only_versioned_assets(socket_path, tmp_path):
    assets = tmp_path / "assets"
    assets.mkdir()
    (tmp_path / "index.html").write_text("<html></html>")
    (assets / "NOTICE.txt").write_text("notice")
    script = b"export default 'ok';"
    name = "index-D6WPR_rn.js"
    (assets / name).write_bytes(script)
    (assets / (name + ".gz")).write_bytes(gzip.compress(script))
    font = "regular-DEadb33F.woff2"
    (assets / font).write_bytes(b"font")
    async with TestClient(TestServer(frontend(socket_path, tmp_path, PASSWORD))) as ui:
        for encoding in ("gzip", "identity"):
            async with ui.get(
                "/assets/" + name, headers={"Accept-Encoding": encoding}
            ) as response:
                assert response.headers.get("Content-Encoding", "identity") == encoding
                assert "immutable" in response.headers["Cache-Control"]
                assert response.headers["Vary"] == "Accept-Encoding"
                assert await response.read() == script
        assert "immutable" in (await ui.get("/assets/" + font)).headers["Cache-Control"]
        for path in ("/assets/NOTICE.txt", "/assets/missing-DEadb33F.js"):
            assert "immutable" not in (await ui.get(path)).headers.get(
                "Cache-Control", ""
            )
        assert (await ui.get("/")).headers["Cache-Control"] == "no-store"
        for path in ("login", "v1/groups", "logout"):
            response = await ui.post(
                "/api/" + path, json={"password": PASSWORD}, headers=CSRF
            )
            assert response.status == 200
            assert response.headers["Cache-Control"] == "no-store"


async def test_admin_session_csrf_and_logout(socket_path, tmp_path, monkeypatch):
    monkeypatch.delenv("BB_SECURE_COOKIE", raising=False)
    (tmp_path / "assets").mkdir()
    app = frontend(socket_path, tmp_path, PASSWORD)
    async with TestClient(TestServer(app)) as ui:
        target = "/api/v1/groups"
        spoof = {**CSRF, "X-Api-Key": KEY, "X-Internal-Admin": "1"}
        assert (await ui.post(target, json={}, headers=spoof)).status == 401
        assert (await ui.post(target, data="{}", headers=CSRF)).status == 415
        login = "/api/login"
        assert (await ui.post(login, json={"password": PASSWORD})).status == 403
        assert (
            await ui.post(login, json={"password": "wrong"}, headers=CSRF)
        ).status == 401
        response = await ui.post(login, json={"password": PASSWORD}, headers=CSRF)
        assert response.status == 200
        cookie = response.cookies["bb_session"]
        assert cookie["httponly"] and cookie["samesite"] == "Strict"
        assert cookie["path"] == "/api"
        assert (await ui.post(target, json={})).status == 403
        response = await ui.post(target, json={}, headers=CSRF)
        assert (await response.json())["data"] == {
            "scope": "*",
            "admin": True,
            "path": "/v1/groups",
        }
        assert (await ui.post("/api/logout", json={}, headers=CSRF)).status == 200
        replay = {**CSRF, "Cookie": "bb_session=" + cookie.value}
        assert (await ui.post(target, json={}, headers=replay)).status == 401


async def test_cdp_ticket_consumed_once_and_bound_to_generation(monkeypatch):
    monkeypatch.delenv("BB_TLS_CERT", raising=False)
    upstream_calls = []

    async def echo(request):
        upstream_calls.append(request.path)
        sock = web.WebSocketResponse()
        await sock.prepare(request)
        async for message in sock:
            await sock.send_str(message.data)
        return sock

    peer = web.Application()
    peer.router.add_get("/echo", echo)
    async with (
        TestServer(peer) as upstream,
        Relay(port=0) as relay,
        ClientSession() as client,
    ):
        session = SimpleNamespace(
            id="first",
            profile={"groupId": "tests"},
            phase="running",
            connections=set(),
            stopping=False,
            endpoint=str(upstream.make_url("/echo").with_scheme("ws")),
        )
        ticket = relay.grant(session)["ws"]
        base = ticket.replace("ws://", "http://", 1)
        discovery = base + "/json/version"
        original = relay.tickets.copy()
        for url in (discovery, discovery + "/"):
            async with client.get(url, headers={"Host": "forged.invalid"}) as response:
                assert response.status == 200
                assert await response.json() == {"webSocketDebuggerUrl": ticket}
                assert response.headers["Cache-Control"] == "no-store"
                assert response.headers["Cross-Origin-Resource-Policy"] == "same-origin"
                assert "Access-Control-Allow-Origin" not in response.headers
        assert (await client.get(base)).status == 426
        incomplete = {"Upgrade": "websocket", "Connection": "Upgrade"}
        assert (await client.get(base, headers=incomplete)).status == 426
        assert (await client.head(discovery)).status == 405
        for url in (base + "/json/list", f"http://127.0.0.1:{relay.port}/json/version"):
            assert (await client.get(url)).status == 404
        for headers in (
            {"Origin": "https://wrong.invalid"},
            {"Sec-Fetch-Site": "cross-site"},
        ):
            assert (await client.get(discovery, headers=headers)).status == 403
            with pytest.raises(WSServerHandshakeError) as denied:
                await client.ws_connect(ticket, headers=headers)
            assert denied.value.status == 403
        assert relay.tickets == original and not upstream_calls
        async with client.ws_connect(ticket) as ws:
            await ws.send_str("test")
            assert await ws.receive_str(timeout=2) == "test"
            assert not relay.tickets
        async with asyncio.timeout(2):
            while session.connections:
                await asyncio.sleep(0)
        assert upstream_calls == ["/echo"]
        previous = relay.grant(session)["ws"]
        session.id = "second"
        moved = relay.grant(session)["ws"]
        session.profile["groupId"] = "private"
        expired = relay.grant(session)["ws"]
        token = expired.rsplit("/", 1)[-1]
        relay.tickets[token] = (session, 0, relay.tickets[token][2])
        for invalid in (ticket, previous, moved, expired):
            url = invalid.replace("ws://", "http://", 1) + "/json/version"
            assert (await client.get(url)).status == 403
            with pytest.raises(WSServerHandshakeError) as denied:
                await client.ws_connect(invalid)
            assert denied.value.status == 403
        assert upstream_calls == ["/echo"]
        assert not relay.tickets


@pytest.mark.parametrize("state", ["paused", "occupied", "stopping"])
async def test_discovery_and_upgrade_recheck_availability(state):
    async with Relay(port=0) as relay, ClientSession() as client:
        session = SimpleNamespace(
            id="instance", phase="running", stopping=False, connections=set()
        )
        ticket = relay.grant(session)["ws"]
        discovery = ticket.replace("ws://", "http://", 1) + "/json/version"
        assert (await client.get(discovery)).status == 200
        if state == "occupied":
            session.connections.add(object())
        elif state == "stopping":
            session.stopping = True
        else:
            session.phase = state
        assert (await client.get(discovery)).status == 403
        assert len(relay.tickets) == 1
        with pytest.raises(WSServerHandshakeError) as denied:
            await client.ws_connect(ticket)
        assert denied.value.status == 403
        assert not relay.tickets


async def test_unused_tickets_expire_without_another_request():
    async with Relay(port=0) as relay:
        relay._lifetime = 0.02
        session = SimpleNamespace(id="preview")
        relay.grant(session)
        first_timer = relay._expiry
        relay.grant(session)
        assert len(relay.tickets) == 2 and relay._expiry is first_timer
        async with asyncio.timeout(2):
            while relay.tickets:
                await asyncio.sleep(0.005)
        assert relay._expiry is None
        relay.grant(session)
        timer = relay._expiry
    assert timer.cancelled() and not relay.tickets


def test_desktop_requires_explicit_loopback_on_both_processes(monkeypatch):
    monkeypatch.delenv("BB_DESKTOP", raising=False)
    assert not desktop_mode("0.0.0.0")
    monkeypatch.setenv("BB_DESKTOP", "1")
    assert desktop_mode()
    for host, url in (
        ("0.0.0.0", None),
        ("127.0.0.1", "ws://relay.test"),
        ("::", None),
    ):
        with pytest.raises(ValueError, match="^desktop_local_only$"):
            desktop_mode(host, url)
    monkeypatch.setenv("BB_DESKTOP", "on")
    with pytest.raises(ValueError, match="^invalid_desktop_mode$"):
        desktop_mode()


async def test_desktop_mismatch_and_forged_header(socket_path):
    async with (
        TestClient(TestServer(frontend(socket_path))) as standard,
        TestClient(TestServer(frontend(socket_path, desktop=True))) as desktop,
    ):
        headers = {"X-Api-Key": KEY, "X-Internal-Desktop": "1"}
        assert (await standard.post("/health", json={}, headers=headers)).status == 200
        assert (await desktop.post("/health", json={}, headers=headers)).status == 403
