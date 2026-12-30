# SPDX-License-Identifier: GPL-3.0-only
"""A loopback proxy answers synthetic .test requests without forwarding them."""

import asyncio
import base64
import secrets
import ssl
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from tempfile import NamedTemporaryFile
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from boringbrowser import Driver, Error, proxy_check
from boringbrowser.api import API
from boringbrowser.proxy_check import check_proxy
from boringbrowser.server import handle

URL = "http://health.test/check"
PROXY = {"server": "http://127.0.0.1:1234"}


@pytest.mark.parametrize(
    "url",
    [
        None,
        "file:///etc/hosts",
        "http://name:secret@health.test/",
        "http://health.test/?",
        "https://health.test/endpoint?url=other",
        "http://health.test/#fragment",
        "http://health.test:65536/",
        "http://localhost/",
        "http://x.LOCALHOST/",
        "http://localhost./",
        "http://127.1/",
        "http://0x7f.0x1/",
        "http://2130706433/",
        "http://169.254.169.254/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://local%68ost/",
        "http://health.test\\@localhost/",
        "http://health.test/\r\n",
        "http://health.test/check/%2e%2e/other",
    ],
)
async def test_unconfigured_or_unsafe_endpoint_never_launches(monkeypatch, url):
    if url is None:
        monkeypatch.delenv("BB_PROXY_CHECK_URL", raising=False)
    else:
        monkeypatch.setenv("BB_PROXY_CHECK_URL", url)
    launch = AsyncMock()
    with pytest.raises(Error, match="^proxy_check_unavailable$") as caught:
        await check_proxy(SimpleNamespace(launch=launch), PROXY)
    assert caught.value.status == 409
    launch.assert_not_awaited()


@pytest.mark.parametrize(
    "proxy",
    [
        None,
        {},
        {"server": "direct://"},
        {"server": "http://user:password@proxy.test:88"},
        {"server": "http://proxy.test:88/path"},
        {"server": "http://proxy.test:88,direct://"},
        {**PROXY, "bypass": "*"},
        {**PROXY, "url": "http://other.test/"},
        {**PROXY, "username": "synthetic"},
    ],
)
async def test_no_direct_fallback_or_caller_supplied_target(monkeypatch, proxy):
    monkeypatch.setenv("BB_PROXY_CHECK_URL", URL)
    launch = AsyncMock()
    with pytest.raises(Error, match="^invalid_proxy$"):
        await check_proxy(SimpleNamespace(launch=launch), proxy)
    launch.assert_not_awaited()


@asynccontextmanager
async def synthetic_proxy(status, hits, pause=None):
    password = secrets.token_hex(12)
    auth = "Basic " + base64.b64encode(f"test:{password}".encode()).decode()

    async def serve(req):
        supplied = req.headers.get("Proxy-Authorization")
        hits.append((req.method, req.raw_path, supplied == auth))
        if req.method != "HEAD" or req.raw_path != URL:
            return web.Response(status=403)
        if supplied != auth:
            return web.Response(
                status=407, headers={"Proxy-Authenticate": 'Basic realm="local"'}
            )
        if pause:
            pause[0].set()
            await pause[1].wait()
        return web.Response(
            status=status,
            headers={
                "Location": "/other"
                if status == 307
                else "http://unexpected.test/redirect",
                "Refresh": "0; url=http://unexpected.test/refresh",
                "Link": "<http://unexpected.test/resource>; rel=preload; as=image",
            },
            content_type="text/html",
            text='<script>fetch("http://unexpected.test/script")</script>',
        )

    app = web.Application()
    app.router.add_route("*", "/{target:.*}", serve)
    async with TestServer(app, host="127.0.0.1") as server:
        yield {
            "server": f"http://127.0.0.1:{server.port}",
            "username": "test",
            "password": password,
        }


@pytest.mark.parametrize(
    "status,valid", [(200, True), (302, True), (307, True), (503, True), (200, False)]
)
async def test_only_fixed_head_reaches_authenticated_proxy(
    tmp_path, monkeypatch, status, valid
):
    monkeypatch.setenv("BB_PROXY_CHECK_URL", URL)
    hits = []
    async with Driver(tmp_path) as driver, synthetic_proxy(status, hits) as config:
        if not valid:
            config["password"] = "wrong"
        if valid and status == 200:
            result = await check_proxy(driver, config)
            assert set(result) == {"ok", "elapsedMs"}
            assert result["ok"] is True and result["elapsedMs"] >= 0
        else:
            with pytest.raises(Error, match="^proxy_check_failed$"):
                await check_proxy(driver, config)
        assert hits and {hit[:2] for hit in hits} == {("HEAD", URL)}
        assert any(hit[2] for hit in hits) is valid
        assert not driver.running and not driver.store.data["profiles"]
        assert not list(tmp_path.glob("bb-*"))


async def test_cancellation_releases_browser_and_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("BB_PROXY_CHECK_URL", URL)
    started, release = asyncio.Event(), asyncio.Event()
    async with (
        Driver(tmp_path) as driver,
        synthetic_proxy(200, [], (started, release)) as config,
    ):
        api = API(driver, None)
        route = "/v1/proxy/check"
        saved = {"id": driver.configure(proxy=config)}
        task = asyncio.create_task(handle(api, route, saved, "*", True))
        try:
            await asyncio.wait_for(started.wait(), 10)
            result, status = await handle(api, route, {"proxy": config}, "*", True)
            assert status == 429 and result["code"] == "proxy_check_busy"
            (session,) = driver.running.values()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not driver.running and not list(tmp_path.glob("bb-*"))
            assert session.closed.is_set() and not session.browser.is_connected()
            assert not api._checking_proxy
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)


async def test_admin_requires_exactly_one_authorized_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv("BB_PROXY_CHECK_URL", URL)
    async with Driver(tmp_path) as driver:
        api = API(driver, None)
        launch = AsyncMock()
        monkeypatch.setattr(driver, "launch", launch)
        saved = {"id": driver.configure(proxy=PROXY)}
        for body, scope, admin, status, code in (
            (saved, "*", False, 403, "forbidden"),
            (saved, ["other"], True, 404, "not_found"),
            ({"id": driver.configure()}, "*", True, 400, "invalid_proxy"),
            ({**saved, "proxy": PROXY}, "*", True, 400, "invalid_proxy"),
            ({**saved, "url": "https://other.test/"}, "*", True, 400, "invalid_proxy"),
        ):
            response, actual = await handle(api, "/v1/proxy/check", body, scope, admin)
            assert actual == status
            assert response == {"success": False, "code": code, "msg": code}
        launch.assert_not_awaited()


def untrusted_tls(tmp_path):
    """A fresh name-matching certificate, used only by this test server."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "health.test")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("health.test")]), critical=False
        )
        .sign(key, hashes.SHA256())
    )
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with NamedTemporaryFile(dir=tmp_path) as pem:
        pem.write(cert.public_bytes(serialization.Encoding.PEM))
        pem.write(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        pem.flush()
        tls.load_cert_chain(pem.name)
    return tls


async def test_https_probe_rejects_untrusted_certificate(tmp_path, monkeypatch):
    target = "https://health.test/check"
    monkeypatch.setenv("BB_PROXY_CHECK_URL", target)
    names, failures = [], []
    tls = untrusted_tls(tmp_path)
    tls.set_servername_callback(lambda sock, name, context: names.append(name))

    async def tunnel(reader, writer):
        try:
            async with asyncio.timeout(6):
                request = await reader.readuntil(b"\r\n\r\n")
                if not request.startswith(b"CONNECT health.test:443 HTTP/1.1\r\n"):
                    return
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await writer.drain()
                # Terminate TLS locally. No DNS lookup or forwarding.
                await writer.start_tls(tls)
        except (OSError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    async with (
        asyncio.TaskGroup() as peers,
        await asyncio.start_server(
            lambda r, w: peers.create_task(tunnel(r, w)), "127.0.0.1", 0
        ) as server,
        Driver(tmp_path) as driver,
    ):
        launch = driver.launch

        def failed(request):
            if request.method == "HEAD" and request.url == target:
                failures.append(request.failure)

        async def observe(**kwargs):
            session = await launch(**kwargs)
            session.context.on("requestfailed", failed)
            return session

        monkeypatch.setattr(driver, "launch", observe)
        port = server.sockets[0].getsockname()[1]
        with pytest.raises(Error, match="^proxy_check_failed$"):
            await check_proxy(driver, {"server": f"http://127.0.0.1:{port}"})
        assert set(names) == {"health.test"}
        assert "net::ERR_CERT_AUTHORITY_INVALID" in failures
        assert not driver.running and not list(tmp_path.glob("bb-*"))


async def test_single_deadline_and_capacity_errors(monkeypatch):
    monkeypatch.setenv("BB_PROXY_CHECK_URL", "https://health.test:443/")
    monkeypatch.setattr(proxy_check, "_TIMEOUT", 0.03)

    async def stall(**kwargs):
        await asyncio.Event().wait()

    driver = SimpleNamespace(launch=AsyncMock(side_effect=stall))
    with pytest.raises(Error, match="^proxy_check_failed$"):
        await check_proxy(driver, PROXY)
    driver.launch.side_effect = Error("instance_limit", 429)
    with pytest.raises(Error, match="^instance_limit$") as caught:
        await check_proxy(driver, PROXY)
    assert caught.value.status == 429
    driver.launch.side_effect = RuntimeError("synthetic private details")
    with pytest.raises(Error, match="^proxy_check_failed$") as caught:
        await check_proxy(driver, PROXY)
    assert caught.value.status == 502
    assert caught.value.__suppress_context__
