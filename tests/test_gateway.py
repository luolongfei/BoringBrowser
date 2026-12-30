# SPDX-License-Identifier: GPL-3.0-only
"""Exercise both gateways against a private Unix socket and a synthetic CDP peer."""

import asyncio
import gc
import gzip
import tempfile
import weakref
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import ClientSession, UnixConnector, WSServerHandshakeError, web
from aiohttp.test_utils import TestClient, TestServer

from boringbrowser.driver import Session
from boringbrowser.gateway import desktop_mode, frontend
from boringbrowser.server import Relay, unix_app
from boringbrowser.settings import new_id, validate_profile

KEY = "gateway-test-key-for-single-group"
PASSWORD = "gateway-test-login-only"
CSRF = {"X-BB-Request": "1"}


class Probe:
    async def dispatch(self, path, body, scope, admin):
        return {"scope": scope, "admin": admin, "path": path}


class RelaySession(SimpleNamespace):
    """A weak-referenceable stand-in for a live Session."""


@asynccontextmanager
async def unix_service(app):
    # Keep the path short enough for AF_UNIX on macOS.
    with tempfile.TemporaryDirectory(dir="/tmp") as root:
        path = Path(root) / "driver.sock"
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        try:
            await web.UnixSite(runner, str(path)).start()
            yield path
        finally:
            await runner.cleanup()


@pytest.fixture
async def socket_path():
    async with unix_service(unix_app(Probe(), {KEY: ["tests"]})) as path:
        yield path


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


async def check_failure(response, status, code):
    assert response.status == status
    assert response.content_type == "application/json"
    assert response.headers["Cache-Control"] == "no-store"
    assert await response.json() == {"success": False, "code": code, "msg": code}


@pytest.mark.parametrize("direct", [False, True], ids=["gateway", "driver"])
async def test_api_request_errors_are_json(socket_path, direct):
    client = (
        ClientSession(
            base_url="http://localhost", connector=UnixConnector(path=str(socket_path))
        )
        if direct
        else TestClient(TestServer(frontend(socket_path)))
    )
    async with client:
        path = "/v1/groups"
        headers = {"Content-Type": "application/json"}
        authorized = {**headers, "X-Api-Key": KEY}
        malformed = b'{"synthetic-private-value":'
        for raw in (malformed, b"\xff", b""):
            response = await client.post(path, data=raw, headers=authorized)
            await check_failure(response, 400, "invalid_request")
        response = await client.post(path, data="{}", headers={"X-Api-Key": KEY})
        await check_failure(response, 415, "unsupported_media_type")
        response = await client.post(
            path, data=b"x" * (1024**2 + 1), headers=authorized
        )
        await check_failure(response, 413, "request_too_large")
        # Media type is checked at the gateway, authentication at the driver.
        response = await client.post(path, data="{}")
        if direct:
            await check_failure(response, 401, "unauthorized")
        else:
            await check_failure(response, 415, "unsupported_media_type")
        response = await client.post(path, data=malformed, headers=headers)
        await check_failure(response, 401, "unauthorized")
        response = await client.post(
            "/v1/environments/account", data=malformed, headers=headers
        )
        await check_failure(response, 403, "forbidden")
        response = await client.post(path, json={}, headers=authorized)
        assert response.status == 200 and (await response.json())["success"]


async def test_gateway_does_not_relabel_plain_driver_errors_as_json():
    async def legacy(req):
        return web.Response(status=400, text="synthetic-private-value")

    app = web.Application()
    app.router.add_post("/v1/groups", legacy)
    async with (
        unix_service(app) as sock,
        TestClient(TestServer(frontend(sock))) as client,
    ):
        response = await client.post("/v1/groups", json={}, headers={"X-Api-Key": KEY})
        await check_failure(response, 400, "invalid_request")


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
        await check_failure(
            await ui.post(target, json={}, headers=spoof), 401, "unauthorized"
        )
        await check_failure(
            await ui.post(target, data="{}", headers=CSRF),
            415,
            "unsupported_media_type",
        )
        login = "/api/login"
        await check_failure(
            await ui.post(login, json={"password": PASSWORD}), 403, "forbidden"
        )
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
        session = RelaySession(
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
        ref, _, binding = relay.tickets[token]
        relay.tickets[token] = (ref, 0, binding)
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
        session = RelaySession(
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
        session = RelaySession(id="preview")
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


async def test_unused_grants_do_not_retain_stopped_sessions():
    driver = SimpleNamespace(running={})
    async with Relay(port=0) as relay:
        refs = []
        for _ in range(100):
            p = validate_profile({"id": new_id(), "seq": 1, "mode": "temporary"})
            s = Session(driver, p, "temporary", "fixed", None)
            driver.running[s.env] = s
            s.phase = "running"
            refs.append(weakref.ref(s))
            relay.grant(s)
            await s.stop()
        del s
        await asyncio.sleep(0)
        gc.collect()
        await asyncio.sleep(0)
        assert not driver.running and not relay.tickets
        assert not any(ref() is not None for ref in refs)


async def test_repeated_cdp_grants_release_ticket_state_and_pin_only_the_handshake():
    async with Relay(port=0) as relay:
        s = RelaySession(id="resident", phase="running", connections=set())
        ref = weakref.ref(s)
        for _ in range(200):
            token = relay.grant(s)["ws"].rsplit("/", 1)[-1]
            req = SimpleNamespace(headers={}, match_info={"ticket": token})
            relay._ticket(req)
            assert len(relay.tickets) == 1
            entry = relay._ticket(req, consume=True)
            assert not relay.tickets
            with pytest.raises(web.HTTPForbidden):
                relay._ticket(req, consume=True)
        del s
        gc.collect()
        assert ref() is entry[0] and relay._valid(entry)
        del entry
        gc.collect()
        assert ref() is None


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


@pytest.mark.parametrize("path", ["/v1/checkpoint", "/v1/ack-pause"])
async def test_pause_deadline_belongs_to_driver(socket_path, monkeypatch, path):
    deadlines = {}
    post = ClientSession.post

    def record(self, url, *args, **kwargs):
        if isinstance(self.connector, UnixConnector):
            deadlines[url.removeprefix("http://localhost")] = self.timeout
        return post(self, url, *args, **kwargs)

    monkeypatch.setattr(ClientSession, "post", record)
    async with TestClient(TestServer(frontend(socket_path))) as client:
        for route in (path, "/v1/start", "/v1/health"):
            response = await client.post(route, json={}, headers={"X-Api-Key": KEY})
            assert response.ok
            await response.read()
    assert deadlines[path].total is None
    assert deadlines[path].sock_connect == 20
    assert deadlines["/v1/start"].total == 3900
    assert deadlines["/v1/health"].total is not None
