# SPDX-License-Identifier: GPL-3.0-only
"""Exercise authenticated SOCKS5 through real Chromium. No DNS or forwarding."""

import asyncio
import secrets
import tempfile
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import pytest
from aiohttp.test_utils import TestServer
from playwright.async_api import Error as PlaywrightError

from boringbrowser import Client, Driver
from boringbrowser.api import API
from boringbrowser.proxy import AuthSocks
from boringbrowser.server import frontend, handle, supervise

PRIVATE_HEADERS = (b"authorization:", b"proxy-authorization:", b"cookie:", b"referer:")


@asynccontextmanager
async def socks_peer(label, *, check_only=False):
    user = label.encode()
    password = secrets.token_hex(12).encode()
    hits = []
    clients = set()

    async def field(reader):
        return await reader.readexactly((await reader.readexactly(1))[0])

    async def handler(reader, writer):
        clients.add(asyncio.current_task())
        try:
            async with asyncio.timeout(8):
                if await reader.readexactly(3) != b"\x05\x01\x02":
                    return
                writer.write(b"\x05\x02")
                if await reader.readexactly(1) != b"\x01":
                    return
                if (await field(reader), await field(reader)) != (user, password):
                    hits.append("denied")
                    writer.write(b"\x01\x01")
                    return
                writer.write(b"\x01\x00")
                if await reader.readexactly(4) != b"\x05\x01\x00\x03":
                    return
                if (await field(reader), await reader.readexactly(2)) != (
                    b"probe.test",
                    b"\x00\x50",
                ):
                    return
                writer.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x50")
                request = await reader.readuntil(b"\r\n\r\n")
                method, path, _ = request.split(b" ", 2)
                if check_only:
                    headers = request.lower().split(b"\r\n")[1:]
                    if (
                        (method, path) != (b"HEAD", b"/check")
                        or b"host: probe.test" not in headers
                        or any(h.startswith(PRIVATE_HEADERS) for h in headers)
                    ):
                        hits.append("unexpected")
                        return
                    hits.append("HEAD /check")
                    writer.write(
                        b"HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n"
                    )
                    await writer.drain()
                    return
                if method != b"GET":
                    return
                hits.append(path.decode("ascii"))
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n"
                    b"Connection: close\r\nCache-Control: no-store\r\n\r\n" + user
                )
                await writer.drain()
        except (asyncio.IncompleteReadError, OSError):
            pass
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()
            clients.discard(asyncio.current_task())

    try:
        async with await asyncio.start_server(handler, "127.0.0.1", 0) as srv:
            port = srv.sockets[0].getsockname()[1]
            yield (
                {
                    "server": f"socks5://127.0.0.1:{port}",
                    "username": label,
                    "password": password.decode(),
                },
                hits,
            )
    finally:
        await asyncio.gather(*clients)


@pytest.mark.parametrize("saved", [False, True], ids=["new", "stored"])
@pytest.mark.parametrize("valid", [False, True], ids=["rejected", "accepted"])
async def test_socks_proxy_check(tmp_path, monkeypatch, saved, valid):
    monkeypatch.setenv("BB_PROXY_CHECK_URL", "http://probe.test/check")
    adapters = []
    start = AuthSocks.start

    async def observe(adapter):
        adapters.append(adapter)
        return await start(adapter)

    monkeypatch.setattr(AuthSocks, "start", observe)
    async with (
        socks_peer("check-fixture", check_only=True) as (config, hits),
        Driver(tmp_path) as driver,
    ):
        if not valid:
            config["password"] = "synthetic-invalid"
        if saved:
            ident = driver.configure(proxy=config, urls=["http://probe.test/never"])
            payload = {"id": ident}
            before = driver.store.file.read_bytes()
        else:
            payload = {"proxy": config}
        result, status = await handle(
            API(driver, None), "/v1/proxy/check", payload, "*", True
        )
        if valid:
            assert hits == ["HEAD /check"]
            assert status == 200
            elapsed = result["data"]["elapsedMs"]
            assert type(elapsed) is int and elapsed >= 0
            assert result == {
                "success": True,
                "data": {"ok": True, "elapsedMs": elapsed},
            }
        else:
            assert set(hits) == {"denied"}
            assert status == 502
            assert result == {
                "success": False,
                "code": "proxy_check_failed",
                "msg": "proxy_check_failed",
            }

        (adapter,) = adapters
        assert adapter.closing and not adapter.server.is_serving()
        assert not adapter.clients and not adapter.finishing
        assert not adapter.user and not adapter.password
        assert not driver.running and not list(tmp_path.glob("bb-*"))
        if saved:
            assert driver.store.file.read_bytes() == before
            assert not (tmp_path / "profiles" / ident).exists()
        else:
            assert not driver.store.data["profiles"]


@asynccontextmanager
async def launch(root, proxy, remote):
    if not remote:
        async with Driver(root) as driver, await driver.launch(proxy=proxy) as session:
            yield session
        return
    with tempfile.TemporaryDirectory(prefix="bb-", dir="/tmp") as runtime:
        sock = Path(runtime) / "driver.sock"
        async with (
            supervise(root, sock, {"demo": ["default"]}, port=0),
            TestServer(frontend(sock)) as server,
            Client(server.make_url("/"), "demo") as client,
        ):
            env = await client.create(name="socks", mode="temporary")
            async with client.task(env["id"], proxy=proxy) as session:
                yield session


@pytest.mark.parametrize("remote", [False, True], ids=["direct", "http-cdp"])
async def test_socks_browser_contexts(tmp_path, remote):
    async with (
        socks_peer("instance") as (first, a),
        socks_peer("context") as (second, b),
        launch(tmp_path, first, remote) as session,
    ):

        async def visit(page, path, expected):
            response = await page.goto("http://probe.test" + path, timeout=10000)
            assert response.status == 200 and await response.text() == expected

        await visit(session.page, "/one", "instance")
        other = await session.new_context(proxy=second)
        await visit(await other.new_page(), "/two", "context")
        await other.close()
        blocked = await session.new_context(
            proxy={**second, "password": "test-invalid"}
        )
        page = await blocked.new_page()
        with pytest.raises(PlaywrightError, match="net::ERR_"):
            await page.goto("http://probe.test/blocked", timeout=10000)
        await blocked.close()
        await visit(session.page, "/three", "instance")
        assert "/one" in a and "/three" in a and "/two" not in a
        assert "/two" in b and "denied" in b and "/blocked" not in a + b


async def test_launch_check_reuses_socks_adapter(tmp_path, monkeypatch):
    monkeypatch.setenv("BB_PROXY_CHECK_URL", "http://probe.test/check")
    async with (
        socks_peer("launch-check", check_only=True) as (config, hits),
        Driver(tmp_path, max_instances=1) as driver,
    ):
        ident = driver.configure(proxy=config, startup={"requireNetwork": True})
        async with await driver.launch(ident) as session:
            assert session.browser.contexts == [session.context]
            assert hits == ["HEAD /check"]
        assert not driver.running
