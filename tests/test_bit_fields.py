# SPDX-License-Identifier: GPL-3.0-only
"""Window forms, visibility and private staged data. No browser or network."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from boringbrowser.api import API
from boringbrowser.compat import bit_options
from boringbrowser.preferences import context_options
from boringbrowser.server import handle
from boringbrowser.settings import Error, Store

LOCAL = ["default"]
LANGUAGE = {"isIpCreateLanguage": False, "languages": "zh-Hant-TW"}
COOKIE = {"name": "demo", "value": "fixture-only", "domain": "example.test"}
STATIC = {
    "proxyMethod": 2,
    "proxyType": "socks5",
    "host": "::1",
    "port": 1234,
    "ipCheckService": "DB-IP",
    "isIpv6": True,
    "enableSocks5Udp": False,
    "refreshProxyUrl": "",
    "dynamicIpUrl": "",
    "dynamicIpChannel": "common",
    "isDynamicIpChangeIp": False,
    "isGlobalProxyInfo": False,
    "duplicateCheck": 0,
}


@pytest.fixture
def api():
    store = Store.__new__(Store)
    store.data = {"seq": 0, "profiles": {}, "groups": {"default": "A", "private": "B"}}
    store.save = Mock()
    return API(SimpleNamespace(store=store, running={}), relay=None)


async def test_manual_language_uses_the_same_context_as_native_and_resets(api):
    form = {"browserFingerPrint": dict(LANGUAGE, languages="zh-hant-tw")}
    row = await api.dispatch("/browser/add", form, LOCAL)
    ref = {"id": row["id"]}
    listed = (await api.dispatch("/browser/list", {}, LOCAL))["list"]
    assert [row] == listed == [await api.dispatch("/browser/detail", ref, LOCAL)]
    assert row["browserFingerPrint"] == LANGUAGE
    raw = await api.dispatch("/v1/environments/detail", ref, LOCAL)
    assert raw["locale"] == "zh-Hant-TW" and "browserFingerPrint" not in raw
    assert context_options(raw)["locale"] == "zh-Hant-TW"
    reset = {"browserFingerPrint": dict(LANGUAGE, languages="")}
    updated = await api.dispatch("/browser/modify", ref | reset, LOCAL)
    assert not updated["locale"] and "browserFingerPrint" not in updated
    assert "locale" not in context_options(updated)


@pytest.mark.parametrize(
    "options",
    [
        {"languages": "de"},
        {"isIpCreateLanguage": False},
        dict(LANGUAGE, isIpCreateLanguage=0),
        dict(LANGUAGE, isIpCreateLanguage=True),
        dict(LANGUAGE, languages="fr,es"),
        dict(LANGUAGE, languages=1),
        dict(LANGUAGE, languages=None),
        dict(LANGUAGE, ignoreHttpsErrors=True),
        dict(LANGUAGE, ignoreHttpsErrors=0),
    ],
)
async def test_bad_preferences_do_not_partially_edit(api, options):
    store = api.driver.store
    rows = [store.put({"locale": lang}) for lang in ("en", "fr")]
    store.save.reset_mock()
    data = {"ids": [r["id"] for r in rows], "browserFingerPrint": options}
    with pytest.raises(Error):
        await api.dispatch("/browser/update/partial", data, LOCAL)
    store.save.assert_not_called()
    assert [r["locale"] for r in store.data["profiles"].values()] == ["en", "fr"]


async def test_cookie_array_is_a_private_one_off_queue(tmp_path):
    store = Store(tmp_path)
    api = API(SimpleNamespace(store=store, running={}), relay=None)
    form = {"cookie": json.dumps([COOKIE]), "syncCookies": False}
    row = await api.dispatch("/browser/add", form, LOCAL)
    ref = {"id": row["id"]}
    views = [
        row,
        await api.dispatch("/browser/modify", dict(ref, cookie="", name="A"), LOCAL),
        await api.dispatch("/browser/detail", ref, LOCAL),
        (await api.dispatch("/browser/list", {}, LOCAL))["list"][0],
    ]
    assert all(r["pendingCookieCount"] == 1 for r in views)
    assert all("cookie" not in r and "startupCookies" not in r for r in views)
    assert COOKIE["value"] not in json.dumps(views)
    assert COOKIE["value"].encode() not in store.file.read_bytes()
    saved = Store(tmp_path).data["profiles"][row["id"]]
    assert saved["startupCookies"] == [dict(COOKIE, path="/")]
    cleared = await api.dispatch("/browser/modify", dict(ref, cookie="[]"), LOCAL)
    assert cleared["pendingCookieCount"] == 0
    assert Store(tmp_path).data["profiles"][row["id"]]["startupCookies"] == []


async def test_batch_keeps_separate_queues_and_locale_and_checks_every_target(api):
    store = api.driver.store
    first, second = store.put({"mode": "temporary"}), store.put({})
    restricted = store.put({"groupId": "private"})
    store.save.reset_mock()
    pair = [first["id"], second["id"]]
    form = {"ids": pair, "browserFingerPrint": LANGUAGE, "cookie": json.dumps([COOKIE])}
    route = "/browser/update/partial"
    with pytest.raises(Error, match="not_found"):
        await api.dispatch(route, dict(form, ids=pair + [restricted["id"]]), LOCAL)
    with pytest.raises(Error, match="group_forbidden"):
        await api.dispatch(route, dict(form, groupId="private"), LOCAL)
    api.driver.running[pair[1]] = object()
    with pytest.raises(Error, match="environment_busy"):
        await api.dispatch(route, form, LOCAL)
    del api.driver.running[pair[1]]
    store.save.assert_not_called()
    assert list(store.data["profiles"].values()) == [first, second, restricted]
    rows = await api.dispatch(route, form, LOCAL)
    store.save.assert_called_once()
    assert [r["randomFingerprint"] for r in rows] == [True, False]
    assert all(
        r["pendingCookieCount"] == 1 and r["locale"] == "zh-Hant-TW" for r in rows
    )
    assert COOKIE["value"] not in json.dumps(rows)
    a, b = [store.data["profiles"][i]["startupCookies"] for i in pair]
    assert a == b and a is not b and a[0] is not b[0]
    assert "startupCookies" not in store.data["profiles"][restricted["id"]]


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        json.dumps(COOKIE),
        '{"cookie":"fixture-only"}',
        '[{"name":"one","name":"two","value":"fixture-only","domain":"example.test"}]',
        json.dumps([COOKIE, dict(COOKIE, account="fixture-only")]),
        json.dumps([COOKIE, dict(COOKIE, domain="")]),
        '[{"name":"fixture-only"}',
    ],
)
async def test_bad_queues_do_not_write_or_echo(api, raw):
    result, _ = await handle(api, "/browser/add", {"cookie": raw}, LOCAL, False)
    assert not result["success"] and result["code"] == "invalid_cookies"
    assert "fixture-only" not in json.dumps(result)
    api.driver.store.save.assert_not_called()


def test_cookie_limit_covers_all_targets_before_copying():
    for records in ([COOKIE] * 6, [dict(COOKIE, value="汉" * 367)]):
        options = {"cookie": json.dumps(records, ensure_ascii=False)}
        assert bit_options(options)["startupCookies"]
        with pytest.raises(Error, match="invalid_cookies"):
            bit_options(options, targets=1000)


async def test_complete_static_form_and_dedicated_proxy_endpoint(api):
    row = await api.dispatch(
        "/browser/add",
        {
            "name": "",
            "groupId": "",
            "host": "",
            "port": "",
            "isIpv6": "false",
            "syncExtensions": False,
            "syncTabs": False,
            "isValidUsername": False,
            "browserFingerPrint": {"ignoreHttpsErrors": False},
        },
        LOCAL,
    )
    assert row["groupId"] == "default" and row["name"] and row["proxyType"] == "noproxy"
    assert not row["syncExtensions"] and not row["syncTabs"]
    with pytest.raises(Error, match="group_forbidden"):
        await api.dispatch("/browser/add", {"groupId": ""}, ["private"])
    params = dict(STATIC, ids=[row["id"]])
    route = "/browser/proxy/update"
    (result,) = await api.dispatch(route, params, LOCAL)
    assert result["proxy"]["server"] == "socks5://[::1]:1234"
    assert result["isIpv6"] is True and result["isDynamicIpChangeIp"] is False
    api.driver.store.save.reset_mock()
    for invalid in (
        {"name": "not a proxy field"},
        {"cookie": "[]"},
        {"enableSocks5Udp": True},
        {"isDynamicIpChangeIp": 0},
        {"dynamicIpUrl": "https://example.test"},
        {"refreshProxyUrl": "https://example.test"},
        {"duplicateCheck": False},
        {"isGlobalProxyInfo": True},
        {"dynamicIpChannel": "unknown"},
        {"host": "", "proxyType": "noproxy", "port": False, "isIpv6": False},
    ):
        with pytest.raises(Error):
            await api.dispatch(route, params | invalid, LOCAL)
    api.driver.store.save.assert_not_called()


async def test_fixed_options_check_scope_and_lock_but_never_write(api):
    store = api.driver.store
    row = store.put({"startup": {"restoreTabs": True}})
    hidden = store.put({"groupId": "private"})
    store.save.reset_mock()
    check = {"id": row["id"], "syncCookies": False, "syncTabs": False}
    route = "/browser/modify"
    item = await api.dispatch(route, check, LOCAL)
    assert not item["syncTabs"] and item["startup"]["restoreTabs"]
    with pytest.raises(Error, match="not_found"):
        await api.dispatch(route, dict(check, id=hidden["id"]), LOCAL)
    with pytest.raises(Error, match="unsupported_field"):
        await api.dispatch(route, dict(check, syncCookies=True, name="edit"), LOCAL)
    api.driver.running[row["id"]] = object()
    with pytest.raises(Error, match="environment_busy"):
        await api.dispatch(route, check, LOCAL)
    store.save.assert_not_called()


async def test_list_detail_status_and_filters_are_consistent(api):
    ids = {}
    for phase in ("running", "paused", "starting", "stopping", "stopped"):
        row = api.driver.store.put({})
        ids[phase] = key = row["id"]
        api.driver.running[key] = SimpleNamespace(
            profile=row, env=key, phase=phase, info=lambda p=phase: {"state": p}
        )
        item = await api.dispatch("/browser/detail", {"id": key}, LOCAL)
        assert item["opened"] is (phase in ("running", "paused"))
        assert type(item["status"]) is int and item["status"] == int(item["opened"])
    for opened, phases in [
        (False, ("starting", "stopping", "stopped")),
        (True, ("running", "paused")),
    ]:
        rows = await api.dispatch("/browser/list", {"opened": opened}, LOCAL)
        assert [r["id"] for r in rows["list"]] == [ids[p] for p in phases]
    for route, query in (
        ("/browser/list", {"id": ids["running"]}),
        ("/browser/list", {"groupID": "private"}),
        ("/browser/detail", {"id": ids["running"], "ids": [ids["paused"]]}),
    ):
        with pytest.raises(Error):
            await api.dispatch(route, query, LOCAL)
