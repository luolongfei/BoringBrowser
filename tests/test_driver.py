import asyncio
import tempfile
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from boringbrowser import Driver, Error, Session
from boringbrowser.driver import _debug_endpoint
from boringbrowser.server import frontend, supervise
from boringbrowser.settings import Store, policy, proxy_config


@pytest.mark.parametrize(
    "mode,expected",
    [("temporary", "random"), ("persistent", "fixed"), ("resident", "fixed")],
)
def test_modes(mode, expected):
    assert policy(mode, "auto") == expected
    assert policy(mode, "fixed") == "fixed"
    assert policy(mode, "random") == "random"


def test_vault(tmp_path):
    store = Store(tmp_path)
    p = store.put(
        {
            "proxy": {
                "server": "http://localhost:4567",
                "username": "synthetic",
                "password": "example-synthetic-only",
            }
        }
    )
    assert b"example-synthetic-only" not in store.file.read_bytes()
    assert Store(tmp_path).data["profiles"][p["id"]] == p
    with pytest.raises(Error):
        proxy_config({"server": "socks5://user:password@localhost:1234"})


async def test_lifetime(tmp_path):
    async with Driver(tmp_path) as driver:
        env = driver.configure(size=[1200, 780])
        a = await driver.launch(env)
        assert a.size == [1200, 780]
        with pytest.raises(Error, match="environment_busy"):
            await driver.launch(env)
        with pytest.raises(Error, match="wait_timeout"):
            await driver.launch(env, wait_ms=10)
        wait = asyncio.create_task(driver.launch(env, wait_ms=5000))
        await asyncio.sleep(0.08)
        assert not wait.done()
        await a.context.add_cookies(
            [
                dict(
                    name="synthetic",
                    value="one",
                    domain="example.test",
                    path="/",
                    expires=2100000000,
                )
            ]
        )
        c = await a.new_context()
        assert not await c.cookies()
        await a.stop()
        b = await wait
        assert b.id != a.id and b.size == a.size
        assert (await b.context.cookies())[0]["name"] == "synthetic"
        await b.finish()
        assert not driver.running
        async with await driver.launch() as s:
            assert s.mode == "temporary"
            assert await s.page.evaluate("2+2") == 4
        assert not list(tmp_path.glob("bb-*"))


@pytest.fixture
def sock():
    with tempfile.TemporaryDirectory(prefix="bb-", dir="/tmp") as d:
        yield Path(d) / "bb.sock"


async def test_api_restart_and_scope(tmp_path, sock):
    async with supervise(
        tmp_path / "data", sock, {"demo": "ab".split(), "all": "*"}, port=0
    ) as api:
        api.driver.store.data["groups"]["ab"] = "Automation"
        first = api.driver.configure(groupId="ab", mode="resident")
        other = api.driver.configure()

        async def start_http():
            client = TestClient(TestServer(frontend(sock)))
            await client.start_server()
            return client

        http = await start_http()

        async def request(path, key="demo", **data):
            async with http.post(
                path, json=data, headers={"X-Api-Key": key}
            ) as response:
                return await response.json()

        try:
            assert not (await request("/browser/list", "wrong"))["success"]
            assert [
                p["id"] for p in (await request("/browser/list"))["data"]["list"]
            ] == [first]
            assert not (await request("/browser/open", id=other))["success"]
            opened = await request("/browser/open", id=first)
            assert opened["success"], opened.get("code")
            item = opened["data"]
            assert item["ws"].startswith("ws://127.0.0.1:")
            assert item["httpUrl"] == "http://" + item["http"]
            assert item["ws"] == "ws://" + item["http"]
            browser = await api.driver.pw.chromium.connect_over_cdp(item["httpUrl"])
            page = browser.contexts[0].pages[0]
            await page.set_content(
                "<input id=test><button onclick='this.innerText=String(+this.innerText+1)'>0</button>"
            )
            await page.fill("input", "still here")
            await http.close()
            await page.click("button")
            http = await start_http()
            assert await page.input_value("input") == "still here"
            assert await page.inner_text("button") == "1"
            assert (await request("/browser/ports"))["data"][first] == str(
                api.relay.port
            )
            assert (await request("/browser/pids/alive", ids=[first]))["data"][
                first
            ] == item["pid"]
            assert (await request("/v1/instances"))["data"][0]["instanceId"] == item[
                "instanceId"
            ]
            assert not (await request("/v1/stop", id=first, instanceId="stale"))[
                "success"
            ]
            assert (await request("/browser/open", "all", id=other))["success"]
            assert (await request("/browser/opened/ids"))["data"] == [first]
            assert not (
                await request(
                    "/browser/proxy/update", ids=[first, other], proxyType="noproxy"
                )
            )["success"]
            assert (await request("/browser/close/all"))["data"]["closed"] == 1
            assert (await request("/browser/opened/ids", "all"))["data"] == [other]
            assert (await request("/browser/close/all", "all"))["data"]["closed"] == 1
        finally:
            await http.close()


async def test_cdp_secure_url_and_native_contract(tmp_path, sock, monkeypatch):
    async def synthetic_open(session, *args):
        session.phase = "running"

    monkeypatch.setattr(Session, "_open", synthetic_open)
    url = "wss://relay.example.test:9443/cdp"
    async with supervise(tmp_path / "data", sock, {}, port=0, url=url) as api:
        env = api.driver.configure()
        scope = ["default"]
        request = {"id": env}
        opened = await api.dispatch("/browser/open", request, scope)
        assert opened["ws"].startswith(url + "/connect/")
        assert opened["httpUrl"] == opened["ws"].replace("wss://", "https://", 1)
        assert "http" not in opened
        for path in ("/v1/connect", "/v1/start"):
            with pytest.raises(Error, match="not_found"):
                await api.dispatch(path, request, ["other"])
            item = await api.dispatch(path, request, scope)
            assert item["ws"].startswith(url + "/connect/")
            assert "http" not in item and "httpUrl" not in item
            await api.dispatch("/v1/stop", request, scope)


async def test_admin_cooperation(tmp_path, sock):
    build = tmp_path / "static"
    (build / "assets").mkdir(parents=True)
    admin_pw = "generated-test-password"
    async with supervise(tmp_path / "data", sock, {}, port=0) as api:
        env = api.driver.configure()
        s = await api.driver.launch(env)
        async with TestClient(TestServer(frontend(sock, build, admin_pw))) as ui:

            async def post(action, **d):
                async with ui.post(
                    "/api/" + action, headers={"X-BB-Request": "1"}, json=d
                ) as r:
                    return r.status, (
                        await r.json()
                    ) if r.content_type == "application/json" else {}

            assert (await post("v1/groups"))[0] == 401
            assert (await post("login", password=admin_pw))[0] == 200
            data = {"id": env, "instanceId": s.id}
            ticket = (await post("v1/window/request", **data))[1]["data"]["ticket"]
            data["ticket"] = ticket
            assert (await post("v1/window/click", x=0.1, y=0.3, **data))[0] == 409
            task = asyncio.create_task(s.checkpoint())
            await asyncio.sleep(0.01)
            assert s.phase == "paused" and not task.done()
            assert (await post("v1/window/snapshot", **data))[1]["data"]["image"]
            assert (await post("v1/window/release", **data))[0] == 200
            await asyncio.wait_for(task, 1)
            assert s.phase == "running"
            assert (await post("logout"))[0] == 200
            assert (await post("v1/groups"))[0] == 401


async def test_debug_endpoint_waits_for_complete_file(tmp_path):
    path = tmp_path / "DevToolsActivePort"
    url = "/devtools/browser/1f150b9b-1513-4b88-99a6-97b5c1bd019a"
    task = asyncio.create_task(_debug_endpoint(path))
    await asyncio.sleep(0.025)
    path.write_text("43210\n" + url[:24])
    await asyncio.sleep(0.045)
    assert not task.done()
    path.write_text("43210\n" + url)
    assert await task == "ws://127.0.0.1:43210" + url
    path.write_text("65536\n" + url)
    with pytest.raises(Error, match="invalid_debug_endpoint"):
        await _debug_endpoint(path, timeout=0)


async def test_service_first_run_creates_private_root_before_socket(sock):
    root = sock.parent / "var"
    sock = root / "run" / "driver.sock"
    async with supervise(root, sock, {}, port=0):
        assert root.stat().st_mode & 0o777 == 0o700
        assert sock.parent.stat().st_mode & 0o777 == 0o700
        assert sock.is_socket()
    assert not sock.exists()


async def test_service_rejects_open_root_before_creating_socket(tmp_path):
    root = tmp_path / "var"
    root.mkdir()
    root.chmod(0o755)
    sock = root / "run" / "driver.sock"
    with pytest.raises(Error, match="unsafe_directory"):
        async with supervise(root, sock, {}, port=0):
            pytest.fail("accepted a shared data directory")
    assert root.stat().st_mode & 0o777 == 0o755
    assert not sock.parent.exists()
