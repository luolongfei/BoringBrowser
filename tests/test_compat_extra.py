# SPDX-License-Identifier: GPL-3.0-only
"""Compatibility contracts on synthetic profiles and a loopback-only HTTP page."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Driver, Error, Session
from boringbrowser.api import API
from boringbrowser.server import Relay, handle
from boringbrowser.settings import Store

SCOPE = ["default"]


@pytest.fixture
async def api(tmp_path):
    driver = Driver(tmp_path)
    try:
        yield API(driver, SimpleNamespace(grant=lambda _: {}))
    finally:
        await driver.close()


async def test_group_order_is_scoped_persistent_and_optional(api):
    async def add(name, number):
        return (
            await api.dispatch(
                "/group/add", {"groupName": name, "sortNum": number}, "*"
            )
        )["id"]

    hidden = await add("Hidden", -40)
    first = await add("One", 2)
    second = await add("Two", 1)
    scope = [first, second]
    page = await api.dispatch("/group/list", {"pageSize": 1, "all": True}, scope)
    assert [item["id"] for item in page["list"]] == [second, first]
    assert page["totalNum"] == 2 and hidden not in json.dumps(page)
    await api.dispatch(
        "/group/edit", {"id": first, "groupName": "Moved", "sortNum": -5}, "*"
    )
    await api.dispatch("/group/edit", {"id": first, "groupName": "Renamed"}, "*")
    assert (await api.dispatch("/group/detail", {"id": first}, scope))["sortNum"] == -5
    page = await api.dispatch("/group/list", {"pageSize": 1}, scope)
    assert page["list"][0]["id"] == first
    assert Store(api.driver.store.root).data["groupSort"][first] == -5
    await api.dispatch("/group/delete", {"id": first}, "*")
    assert first not in Store(api.driver.store.root).data["groupSort"]
    with pytest.raises(Error):
        await add("Not a number", True)


async def test_profile_selection_precedes_pagination_and_response_building(
    api, monkeypatch
):
    group = (await api.dispatch("/group/add", {"groupName": "Private"}, "*"))["id"]
    drv = api.driver
    drv.configure(name="Match", groupId=group, remark="urgent")
    keys = [drv.configure(name="Match", remark="urgent") for _ in range(4)]
    drv.configure(name="Match", remark="less urgent")
    profile = drv.store.data["profiles"][keys[1]]
    live = Session(drv, profile, "temporary", "auto", None)
    live.phase = "running"
    drv.running[keys[1]] = live
    from boringbrowser import api as module

    render = Mock(wraps=module.public)
    monkeypatch.setattr(module, "public", render)
    filters = {
        "pageSize": 1,
        "page": 1,
        "minSeq": 1,
        "maxSeq": 6,
        "name": "mat",
        "remark": "urgent",
        "opened": False,
        "ownedByMe": True,
        "sort": "desc",
    }
    page = await api.dispatch("/browser/list", filters, SCOPE)
    assert page["totalNum"] == 3
    assert page["list"][0]["id"] == keys[2]
    assert render.call_count == 1
    page = await api.dispatch(
        "/browser/list", {"opened": True, "seq": profile["seq"]}, SCOPE
    )
    assert page["list"][0]["opened"] and page["totalNum"] == 1
    assert (await api.dispatch("/browser/list", {"ids": []}, SCOPE))["list"] == []
    assert (await api.dispatch("/browser/list", {"seq": 1}, SCOPE))["totalNum"] == 0


@pytest.mark.parametrize(
    "bad",
    [
        {"seq": 1, "minSeq": 1},
        {"minSeq": 3, "maxSeq": 2},
        {"opened": 1},
        {"ids": "partial"},
        {"sort": "unsupported"},
        {"ownedByMe": "true"},
        {"seq": True},
        {"remark": {}},
    ],
)
async def test_invalid_filters_are_reported_as_compatibility_errors(api, bad):
    response, status = await handle(api, "/browser/list", bad, SCOPE, False)
    assert status == 200
    assert not response["success"] and response["code"] == "invalid_request"


async def test_profile_wire_fields_and_dedicated_batch_updates(api):
    urls = ["https://example.test/a,b", "https://example.test/other"]
    item = await api.dispatch(
        "/browser/add",
        {
            "name": "Sample",
            "url": ", ".join(urls),
            "proxyType": "socks5",
            "host": "::1",
            "isIpv6": "true",
            "ipCheckService": "ip123in",
            "port": 1024,
            "proxyUserName": "fixture-user",
            "proxyPassword": "fixture-pass",
        },
        SCOPE,
    )
    env = item["id"]
    assert item["url"] == ",".join(urls) and item["urls"] == urls
    assert item["proxyMethod"] == 2 and item["proxyType"] == "socks5"
    assert item["host"] == "::1" and item["port"] == 1024 and item["isIpv6"]
    assert "fixture-" not in json.dumps(item)
    await api.dispatch(
        "/browser/remark/update",
        {"browserIds": [env], "name": "Ignore", "remark": "ok"},
        SCOPE,
    )
    native = await api.dispatch("/v1/environments/detail", {"id": env}, SCOPE)
    assert (
        native["name"] == "Sample"
        and native["remark"] == "ok"
        and "proxyType" not in native
    )
    with pytest.raises(Error, match="unsupported_proxy_method"):
        await api.dispatch(
            "/browser/proxy/update", {"ids": [env], "proxyMethod": 3}, SCOPE
        )
    with pytest.raises(Error):
        await api.dispatch("/browser/delete/ids", {"ids": [env] * 101}, SCOPE)
    assert (await api.dispatch("/browser/detail", {"id": env}, SCOPE))[
        "name"
    ] == "Sample"


async def test_window_settings_round_trip_and_explicit_reset(api):
    fields = {
        "abortImage": True,
        "abortMedia": True,
        "disableClipboard": True,
        "muteAudio": True,
        "credentialsEnableService": True,
        "disableGpu": True,
        "disableTranslatePopup": True,
        "disableNotifications": True,
        "memorySaver": True,
        "clearCacheWithoutExtensions": True,
        "clearCookiesBeforeLaunch": True,
        "clearHistoriesBeforeLaunch": True,
    }
    options = {
        **fields,
        "platform": "https://shop.test",
        "workbench": "localserver",
        "abortImageMaxSize": 0,
    }
    added = await api.dispatch(
        "/browser/add", {**options, "browserFingerPrint": {}}, SCOPE
    )
    ref = {"id": added["id"]}
    detail = await api.dispatch("/browser/detail", ref, SCOPE)
    listed = (await api.dispatch("/browser/list", {}, SCOPE))["list"][0]
    for item in (added, detail, listed):
        assert {k: item[k] for k in options} == options
        assert item["clearCacheFilesBeforeLaunch"] is False
        assert "browserFingerPrint" not in item
    native = await api.dispatch("/v1/environments/detail", ref, SCOPE)
    assert native["browsing"] == {
        "blockImages": True,
        "limitAutoplay": True,
        "blockClipboardRead": True,
        "muteAudio": True,
        "blockPasswordPrompt": True,
        "disableGpu": True,
        "blockTranslation": True,
        "blockNotifications": True,
        "memorySaver": True,
    }
    assert native["startup"] == {
        "clearCookies": True,
        "clearHistory": True,
        "cache": "resources",
        "showHome": True,
    }
    updated = await api.dispatch(
        "/browser/modify",
        {**ref, **dict.fromkeys(fields, False), "workbench": "disable", "platform": ""},
        SCOPE,
    )
    assert updated["platform"] == "" and updated["workbench"] == "disable"
    assert all(updated[k] is False for k in fields)
    assert updated["startup"] == updated["browsing"] == {}


async def test_disable_clipboard_preserves_separate_native_write_ban(api):
    key = api.driver.configure(browsing={"blockClipboard": True})
    item = await api.dispatch(
        "/browser/modify", {"id": key, "disableClipboard": False}, SCOPE
    )
    assert item["disableClipboard"] is True
    assert item["browsing"] == {"blockClipboard": True}


async def test_sparse_batch_preserves_each_profiles_unrelated_settings(api):
    a = api.driver.configure(
        startup={"cache": "all", "restoreTabs": True, "waitMs": 250},
        browsing={"blockCamera": True, "muteAudio": True},
    )
    b = api.driver.configure(
        startup={"cache": "resources", "clearCookies": True},
        browsing={"blockMicrophone": True, "disableGpu": True},
    )
    await api.dispatch(
        "/browser/update/partial",
        {"ids": [a, b], "muteAudio": False, "clearCacheFilesBeforeLaunch": False},
        SCOPE,
    )
    rows = Store(api.driver.store.root).data["profiles"]
    assert rows[a]["startup"] == {"restoreTabs": True, "waitMs": 250}
    assert rows[b]["startup"] == {"cache": "resources", "clearCookies": True}
    assert rows[a]["browsing"] == {"blockCamera": True}
    assert rows[b]["browsing"] == {"blockMicrophone": True, "disableGpu": True}
    with pytest.raises(Error, match="invalid_startup"):
        await api.dispatch(
            "/browser/update/partial",
            {"ids": [b, a], "clearHistoriesBeforeLaunch": True, "abortImage": True},
            SCOPE,
        )
    assert api.driver.store.data["profiles"] == rows
    assert Store(api.driver.store.root).data["profiles"] == rows
    item = await api.dispatch(
        "/browser/update", {"id": b, "clearCacheFilesBeforeLaunch": True}, SCOPE
    )
    assert item["startup"] == {"cache": "all", "clearCookies": True}
    assert item["clearCacheWithoutExtensions"] is False


@pytest.mark.parametrize(
    "bad",
    [
        {"abortImage": 1},
        {"abortImage": False, "abortImageMaxSize": 10},
        {"abortImage": True, "abortImageMaxSize": -1},
        {"abortImage": True, "abortImageMaxSize": 4.5},
        {"abortImageMaxSize": False},
        {"muteAudio": "false"},
        {"clearCookiesBeforeLaunch": None},
        {"clearCacheFilesBeforeLaunch": True, "clearCacheWithoutExtensions": True},
        {"workbench": "https://unexpected.test"},
        {"platform": "https://private:private@shop.test"},
        {"platform": "https://shop.test/?token=private"},
        {"proxyType": "noproxy", "proxyPassword": "private"},
        {"proxyType": "http", "host": "proxy.test", "port": 8888, "isIpv6": True},
        {"proxyUserName": "private"},
        {"disableClipboard": 0},
        {"abortMedia": "true"},
        {"syncTabs": True},
        {"browserFingerPrint": {"custom": True}},
        {"browserFingerPrint": []},
        {"password": "private"},
        {"cookie": "private"},
        {"account": {"username": "private"}},
        {"unsupported": False},
    ],
)
async def test_rejected_settings_never_partially_update_or_echo(api, bad):
    key = api.driver.configure(name="Original")
    body = {"id": key, "name": "Changed", **bad}
    result, status = await handle(api, "/browser/modify", body, SCOPE, False)
    assert status == 200 and not result["success"]
    assert "private" not in json.dumps(result)
    assert api.driver.store.data["profiles"][key]["name"] == "Original"


async def test_window_settings_never_disclose_admin_data(api):
    key = api.driver.configure(
        platform="https://private:private@shop.test",
        account={"username": "private", "password": "private", "totpSecret": "private"},
        startupCookies=[
            {"name": "private", "value": "private", "domain": "shop.test", "path": "/"}
        ],
    )
    result = await api.dispatch(
        "/browser/modify", {"id": key, "muteAudio": True}, SCOPE
    )
    assert result["platform"] == ""
    assert "private" not in json.dumps(result)
    profile = api.driver.store.data["profiles"][key]
    assert profile["account"]["username"] == "private"
    assert profile["startupCookies"][0]["name"] == "private"


async def test_queue_reauthorizes_when_group_changes(api, monkeypatch):
    private = (await api.dispatch("/group/add", {"groupName": "Other"}, "*"))["id"]
    first, second = api.driver.configure(), api.driver.configure()
    queued = asyncio.Event()
    resume = asyncio.Event()
    calls = []

    async def launch(key, **_):
        calls.append(key)
        queued.set()
        await resume.wait()
        return SimpleNamespace(
            info=lambda: {}, browser=SimpleNamespace(version="160.0.1")
        )

    monkeypatch.setattr(api.driver, "launch", launch)

    async def start(key):
        return await api.dispatch("/browser/open", {"id": key, "queue": True}, SCOPE)

    async with asyncio.timeout(3):
        task = asyncio.create_task(start(first))
        await queued.wait()
        waiting = asyncio.create_task(start(second))
        await asyncio.sleep(0)
        assert not waiting.done() and calls == [first]
        await api.dispatch(
            "/browser/group/update", {"browserIds": [second], "groupId": private}, "*"
        )
        resume.set()
        assert (await task)["coreVersion"] == "160"
        with pytest.raises(Error, match="not_found"):
            await waiting
        assert calls == [first]


async def test_open_rejects_invalid_arguments_and_credential_urls(api, monkeypatch):
    key = api.driver.configure()
    launch = AsyncMock()
    monkeypatch.setattr(api.driver, "launch", launch)
    for params in (
        {"ignoreDefaultUrls": "false"},
        {"muteAudio": True},
        {"queue": 1},
        {"newPageUrl": "https://probe.test/"},
        {"ignoreDefaultUrls": True, "newPageUrl": "file:///data"},
        {"ignoreDefaultUrls": True, "newPageUrl": "https://probe.test:bad/"},
        {"ignoreDefaultUrls": True, "newPageUrl": "https://foo:bar@probe.test/"},
        {"args": ["--remote-debugging-port=9222"]},
    ):
        with pytest.raises(Error):
            await api.dispatch("/browser/open", {"id": key, **params}, SCOPE)
    launch.assert_not_called()


async def test_one_off_url_and_browser_metadata(tmp_path):
    hits = []

    async def respond(req):
        hits.append(req.path)
        return web.Response(text="synthetic")

    app = web.Application()
    app.router.add_get("/{path:.*}", respond)
    async with (
        TestServer(app) as site,
        Driver(tmp_path) as driver,
        Relay(port=0) as relay,
    ):
        api = API(driver, relay)
        original = str(site.make_url("/saved"))
        new = str(site.make_url("/once"))
        key = driver.configure(name="Review", remark="Test", urls=[original])
        info = await api.dispatch(
            "/browser/open",
            {
                "id": key,
                "ignoreDefaultUrls": True,
                "newPageUrl": new,
                "queue": True,
                "args": ["--incognito"],
            },
            SCOPE,
        )
        assert info["name"] == "Review" and info["remark"] == "Test"
        assert (
            info["groupId"] == "default"
            and info["seq"] == 1
            and info["coreVersion"].isdigit()
        )
        assert info["mode"] == "temporary" and "/once" in hits and "/saved" not in hits
        assert driver.store.data["profiles"][key]["urls"] == [original]
        assert (await api.dispatch("/browser/pids/all", {}, SCOPE)) == {
            key: info["pid"]
        }
        assert (await api.dispatch("/browser/pids/alive", {"ids": []}, SCOPE)) == {}
        await api.dispatch("/browser/close", {"id": key}, SCOPE)


async def test_batch_changes_rollback_on_storage_failure(api, monkeypatch):
    keys = [api.driver.configure(name=name) for name in ("A", "B")]
    baseline = Store(api.driver.store.root).data
    monkeypatch.setattr(
        api.driver.store, "save", Mock(side_effect=OSError("synthetic"))
    )
    for route, data in [
        ("/browser/update/partial", {"ids": keys, "name": "Lost"}),
        ("/browser/delete/ids", {"ids": keys}),
        ("/group/add", {"groupName": "Lost", "sortNum": 1}),
    ]:
        with pytest.raises(OSError):
            await api.dispatch(route, data, "*")
        assert api.driver.store.data == baseline


async def test_tags_delete_all_or_none(api):
    async def tag(name):
        return (
            await api.dispatch(
                "/browserTag/create", {"tagName": name, "tagColor": "#cc0088"}, "*"
            )
        )["id"]

    first, second = await tag("A"), await tag("B")
    key = api.driver.configure()
    await api.dispatch(
        "/browserTag/updateRelation", {"browserId": key, "addTagIds": [first]}, "*"
    )
    for other in (first, "missing"):
        with pytest.raises(Error):
            await api.dispatch("/browserTag/delete", {"ids": [second, other]}, "*")
        assert len(await api.dispatch("/browserTag/list", {}, "*")) == 2
    await api.dispatch(
        "/browserTag/updateRelation", {"browserId": key, "removeTagIds": [first]}, "*"
    )
    await api.dispatch("/browserTag/delete", {"ids": [first, second]}, "*")
    assert not await api.dispatch("/browserTag/list", {}, "*")


async def test_log_search_page_sort_and_update(api):
    base = dict(log_key="fixture", log_name="row", log_type="Test", log_value="value")
    for extra in ("One", "other", "one"):
        await api.dispatch(
            "/extralog/add",
            {**base, "log_extra_info": extra, "log_remark": "note"},
            "*",
        )
    criteria = {"page_size": 1, "search_key": "log_extra_info", "search_value": "ONE"}
    data = await api.dispatch("/extralog/list", criteria, "*")
    assert data["page_size"] == 1 and data["totalNum"] == 2
    assert data["list"][0]["id"] == 3
    data = await api.dispatch("/extralog/list", {**criteria, "order_by": "asc"}, "*")
    assert data["list"][0]["id"] == 1
    await api.dispatch("/extralog/update", {"id": 1, "log_remark": "updated"}, "*")
    detail = await api.dispatch("/extralog/detail", {"id": 1}, "*")
    assert detail["log_remark"] == "updated" and detail["log_extra_info"] == "One"
    with pytest.raises(Error):
        await api.dispatch("/extralog/list", {"search_key": "no-such-field"}, "*")
    with pytest.raises(Error):
        await api.dispatch("/extralog/list", {}, SCOPE)


async def test_cookie_format_needs_no_running_browser(api):
    rows = await api.dispatch(
        "/browser/cookies/format",
        {"cookie": "fixture=test", "hostname": "probe.test"},
        SCOPE,
    )
    assert len(rows) == 1 and rows[0]["domain"] == "probe.test"


async def test_alive_probes_follow_scope_and_filter_dead_sessions(api, monkeypatch):
    hidden = (await api.dispatch("/group/add", {"groupName": "Private"}, "*"))["id"]
    drv = api.driver
    ids = []
    for number, group in enumerate(("default", "default", hidden), 1):
        key = drv.configure(groupId=group)
        ids.append(key)
        session = Session(
            drv, drv.store.data["profiles"][key], "temporary", "auto", None
        )
        session.phase = "running"
        session.browser = SimpleNamespace(is_connected=lambda: True)
        session.pid = number
        drv.running[key] = session
    calls = []

    def probe(pid, signal):
        calls.append(pid)
        assert signal == 0
        if pid == 1:
            raise ProcessLookupError

    monkeypatch.setattr("boringbrowser.compat.os", SimpleNamespace(kill=probe))
    assert await api.dispatch("/browser/pids/alive", {"ids": ids}, SCOPE) == {ids[1]: 2}
    assert calls == [1, 2]


async def test_image_threshold_roundtrip_and_sparse_updates(api):
    item = await api.dispatch(
        "/browser/add", {"abortImage": True, "abortImageMaxSize": 10}, SCOPE
    )
    ref = {"id": item["id"]}
    assert item["browsing"] == {"blockImages": True, "imageLimitKiB": 10}
    await api.dispatch("/browser/modify", dict(ref, abortImageMaxSize=32.0), SCOPE)
    detail = await api.dispatch("/browser/detail", ref, SCOPE)
    assert detail["abortImage"] and detail["abortImageMaxSize"] == 32
    await api.dispatch(
        "/browser/update/partial", {"ids": [item["id"]], "abortImage": False}, SCOPE
    )
    detail = await api.dispatch("/browser/detail", ref, SCOPE)
    assert (
        not detail["abortImage"]
        and detail["abortImageMaxSize"] == 0
        and not detail["browsing"]
    )
    detail = await api.dispatch(
        "/browser/modify", dict(ref, abortImage=True, abortImageMaxSize=0), SCOPE
    )
    assert detail["browsing"] == {"blockImages": True}
