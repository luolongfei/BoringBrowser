# SPDX-License-Identifier: GPL-3.0-only
"""Exercise /checkagent through a synthetic, in-memory browser session."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from boringbrowser.api import API
from boringbrowser.proxy_check import require_network
from boringbrowser.server import handle
from boringbrowser.settings import Error

URL = "https://health.test/check"
FORM = {
    "host": "proxy.test",
    "port": 1080,
    "proxyType": "socks5",
    "proxyUserName": "test-user",
    "proxyPassword": "test-password",
    "ipCheckService": "ip123in",
}
ROUTE = {
    "server": "socks5://proxy.test:1080",
    "username": "test-user",
    "password": "test-password",
}


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("BB_PROXY_CHECK_URL", URL)
    session = MagicMock()
    session.__aenter__.return_value = session
    session.context.route = AsyncMock()
    session.page.goto = AsyncMock()
    session.page.evaluate = AsyncMock()
    driver = SimpleNamespace(
        store=SimpleNamespace(data={"groups": {}, "profiles": {}}, save=Mock()),
        running={},
        launch=AsyncMock(return_value=session),
    )
    return API(driver, None)


@pytest.mark.parametrize("value", [None, False, True, 0.0, 1.0, "1", -1, 2, [], {}])
async def test_check_exists_is_numeric_and_binary(api, value):
    with pytest.raises(Error, match="^invalid_proxy$"):
        await api.dispatch("/checkagent", dict(FORM, checkExists=value), "*")
    api.driver.launch.assert_not_awaited()
    assert not api._checking_proxy and not api._next_check


async def test_full_scope_and_explicit_route_required_even_for_usage(api):
    body = dict(FORM, checkExists=1)
    with pytest.raises(Error, match="^forbidden$"):
        await api.dispatch("/checkagent", body, ["default"])
    for args in ({"id": "saved"}, {"proxyId": "saved"}, {"url": URL}, {"headers": {}}):
        with pytest.raises(Error, match="^invalid_proxy$"):
            await api.dispatch("/checkagent", body | args, "*")
    api.driver.launch.assert_not_awaited()
    api.driver.store.save.assert_not_called()
    assert not api._checking_proxy and not api._next_check


@pytest.mark.parametrize("used", ["true", "1", "false", "0"])
async def test_usage_only_from_https_headers_with_no_local_history(api, used):
    session = api.driver.launch.return_value
    data = {
        "ip": "2001:db8::42",
        "countryCode": "GB",
        "region": "ENG",
        "timeZone": "Europe/London",
        "used": used,
        "ignored": "synthetic",
    }
    active = used in ("true", "1")
    if active:
        data["usedTime"] = "2025-01-01T09:30:00Z"
    session.page.evaluate.return_value = [True, data]
    response, status = await handle(
        api, "/checkagent", dict(FORM, checkExists=1), "*", False
    )
    assert status == 200 and response["success"]
    result = response["data"]
    assert result["ok"] and result["elapsedMs"] >= 0 and result["success"]
    assert result["data"] == {
        "ip": "2001:db8::42",
        "countryCode": "GB",
        "region": "ENG",
        "timeZone": "Europe/London",
        "used": active,
        "usedTime": data.get("usedTime"),
    }
    api.driver.launch.assert_awaited_once_with(
        mode="temporary", proxy=ROUTE, ignore_urls=True
    )
    session.__aexit__.assert_awaited_once()
    session.page.goto.assert_awaited_once_with(URL, wait_until="domcontentloaded")
    _, params = session.page.evaluate.await_args.args
    assert params == {
        "url": URL,
        "fields": {
            "ip": "X-BB-IP",
            "countryCode": "X-BB-Country-Code",
            "region": "X-BB-Region",
            "timeZone": "X-BB-Time-Zone",
            "used": "X-BB-Used",
            "usedTime": "X-BB-Used-Time",
        },
    }
    api.driver.store.save.assert_not_called()
    assert api.driver.store.data == {"groups": {}, "profiles": {}}
    with pytest.raises(Error, match="^proxy_check_busy$"):
        await api.dispatch("/v1/proxy/check", {"proxy": ROUTE}, "*", True)


@pytest.mark.parametrize(
    "body", [FORM, dict(FORM, checkExists=0, ipCheckService="ip-api")]
)
async def test_usage_not_requested_by_default(api, body):
    page = api.driver.launch.return_value.page
    page.evaluate.return_value = [True, {"ip": "192.0.2.42", "used": "1"}]
    result = await api.dispatch("/checkagent", body, "*")
    assert result["success"] and result["data"] == {"ip": "192.0.2.42"}
    assert not {"used", "usedTime"} & page.evaluate.await_args.args[1]["fields"].keys()


@pytest.mark.parametrize("headers", [{}, {"used": "1"}, {"ip": "192.0.2.42"}])
async def test_missing_usage_is_unavailable_even_on_success(api, headers):
    session = api.driver.launch.return_value
    session.page.evaluate.return_value = [True, headers]
    with pytest.raises(Error, match="^proxy_check_unavailable$") as error:
        await api.dispatch("/checkagent", dict(FORM, checkExists=1), "*")
    assert error.value.status == 409 and not api._checking_proxy
    session.__aexit__.assert_awaited_once()


@pytest.mark.parametrize(
    "update",
    [
        {"ip": "192.0.2.42, 198.51.100.1"},
        {"ip": "fe80::1%en0"},
        {"ip": "proxy.test"},
        {"countryCode": "United Kingdom"},
        {"region": "GB,ENG"},
        {"timeZone": "../../private"},
        {"used": "yes"},
        {"usedTime": "2025-02-29T08:30:00Z"},
        {"used": "0", "usedTime": "2025-01-01T08:30:00Z"},
    ],
)
async def test_malformed_diagnostics_fail_without_echoing_fields(api, update):
    session = api.driver.launch.return_value
    headers = {"ip": "192.0.2.42", "used": "true"} | update
    session.page.evaluate.return_value = [True, headers]
    result, status = await handle(
        api, "/checkagent", dict(FORM, checkExists=1), "*", False
    )
    assert status == 200 and result == {
        "success": False,
        "code": "proxy_check_failed",
        "msg": "proxy_check_failed",
    }
    session.__aexit__.assert_awaited_once()
    api.driver.store.save.assert_not_called()


@pytest.mark.parametrize("native", [False, True])
async def test_http_and_native_checks_do_not_collect_diagnostics(
    api, monkeypatch, native
):
    page = api.driver.launch.return_value.page
    page.evaluate.return_value = [True, {"ip": "192.0.2.42", "used": "1"}]
    if native:
        result = await api.dispatch("/v1/proxy/check", {"proxy": ROUTE}, "*", True)
        assert set(result) == {"ok", "elapsedMs"}
    else:
        monkeypatch.setenv("BB_PROXY_CHECK_URL", "http://health.test/check")
        result = await api.dispatch("/checkagent", FORM, "*")
        assert result["success"] and result["data"] == {}
    assert result["ok"] and page.evaluate.await_args.args[1]["fields"] == {}


async def test_usage_over_plaintext_rejected_before_launch(api, monkeypatch):
    monkeypatch.setenv("BB_PROXY_CHECK_URL", "http://health.test/check")
    with pytest.raises(Error, match="^proxy_check_unavailable$"):
        await api.dispatch("/checkagent", dict(FORM, checkExists=1), "*")
    api.driver.launch.assert_not_awaited()


async def test_failed_head_cannot_supply_diagnostics(api):
    session = api.driver.launch.return_value
    session.page.evaluate.return_value = [False, {"ip": "192.0.2.42", "used": "1"}]
    with pytest.raises(Error, match="^proxy_check_failed$"):
        await api.dispatch("/checkagent", dict(FORM, checkExists=1), "*")
    session.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("ok", [False, True])
async def test_startup_checks_only_reachability_in_an_isolated_context(api, ok):
    session = api.driver.launch.return_value
    session.context.close = AsyncMock()
    session.context.new_page = AsyncMock(return_value=session.page)
    session.page.evaluate.return_value = [ok, {"ip": "192.0.2.42", "used": "1"}]
    browser = SimpleNamespace(new_context=AsyncMock(return_value=session.context))
    if ok:
        assert await require_network(browser, ROUTE, URL) is None
    else:
        with pytest.raises(Error, match="^network_check_failed$"):
            await require_network(browser, ROUTE, URL)
    browser.new_context.assert_awaited_once_with(proxy=ROUTE, service_workers="block")
    assert session.page.evaluate.await_args.args[1] == {"url": URL, "fields": {}}
    session.context.close.assert_awaited_once()
    api.driver.launch.assert_not_awaited()
