# SPDX-License-Identifier: GPL-3.0-only
"""Round-trip redacted proxy addresses without sharing credentials between profiles."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from boringbrowser import Error
from boringbrowser.api import API
from boringbrowser.settings import Store

ROUTE = {"proxyType": "http", "host": "proxy.invalid", "port": 8123}
SERVER = "http://proxy.invalid:8123"


@pytest.fixture
def api():
    store = Store.__new__(Store)
    store.data = dict(seq=0, groups={"default": "Default"}, profiles={}, tags={})
    store.save = Mock()
    return API(SimpleNamespace(store=store, running={}), relay=None)


def add(api, name, server=SERVER):
    proxy = {"server": server, "username": name, "password": "fixture-" + name}
    return api.driver.store.put({"proxy": proxy})


async def test_partial_edit_keeps_only_each_profiles_own_same_endpoint_auth(api):
    store = api.driver.store
    a, b = add(api, "alice"), add(api, "bob")
    expected = {p["id"]: p["proxy"].copy() for p in (a, b)}
    other = add(api, "carol", "http://other.invalid:8123")
    anonymous = store.put({"proxy": {"server": SERVER}})
    direct = store.put({})
    detail = await api.dispatch("/browser/detail", {"id": a["id"]}, "*")
    fields = ("proxyMethod", "proxyType", "host", "port", "isIpv6")
    data = {k: detail[k] for k in fields}
    batch = [a, anonymous, other, direct, b]
    data.update(ids=[p["id"] for p in batch], remark="edited")
    store.save.reset_mock()
    rows = await api.dispatch("/browser/update/partial", data, "*")
    store.save.assert_called_once()
    assert all(row["remark"] == "edited" for row in rows)
    public = repr((data, rows))
    assert not any(secret in public for secret in ("alice", "bob", "carol", "fixture-"))
    assert [row["proxy"]["authenticated"] for row in rows] == [
        p["id"] in expected for p in batch
    ]
    saved = store.data["profiles"]
    for old in batch:
        assert saved[old["id"]]["proxy"] == expected.get(old["id"], {"server": SERVER})


@pytest.mark.parametrize("path", ["/browser/modify", "/browser/update"])
@pytest.mark.parametrize(
    "server,route",
    [
        ("HTTP://Proxy.Invalid:08123/", ROUTE),
        (
            "socks5://[0:0:0:0:0:0:0:1]:8123",
            {**ROUTE, "proxyType": "socks5", "host": "::1"},
        ),
    ],
)
async def test_same_endpoint_after_normalization(api, path, server, route):
    old = add(api, "alice", server)
    await api.dispatch(path, {"id": old["id"], **route}, "*")
    assert api.driver.store.data["profiles"][old["id"]]["proxy"] == old["proxy"]


@pytest.mark.parametrize(
    "route,expected",
    [
        ({**ROUTE, "proxyUserName": "", "proxyPassword": ""}, {"server": SERVER}),
        (
            {**ROUTE, "proxyUserName": "new", "proxyPassword": "fixture-new"},
            {"server": SERVER, "username": "new", "password": "fixture-new"},
        ),
        ({**ROUTE, "proxyType": "https"}, {"server": "https://proxy.invalid:8123"}),
        ({**ROUTE, "port": 9000}, {"server": "http://proxy.invalid:9000"}),
        ({"proxyType": "direct"}, None),
    ],
)
async def test_clear_replace_or_change_endpoint(api, route, expected):
    old = add(api, "alice")
    await api.dispatch("/browser/update/partial", {"ids": [old["id"]], **route}, "*")
    assert api.driver.store.data["profiles"][old["id"]]["proxy"] == expected


async def test_add_and_dedicated_proxy_update_remain_full_replacements(api):
    old = add(api, "alice")
    for path in ("/browser/add", "/browser/update"):
        row = await api.dispatch(path, ROUTE, "*")
        assert row["proxy"] == {"server": SERVER, "authenticated": False}
    data = {"ids": [old["id"]], **ROUTE}
    await api.dispatch("/browser/proxy/update", data, "*")
    assert api.driver.store.data["profiles"][old["id"]]["proxy"] == {"server": SERVER}


async def test_invalid_edits_never_borrow_a_missing_field_or_write(api):
    old = add(api, "alice")
    data = {"ids": [old["id"]], **ROUTE}
    api.driver.store.save.reset_mock()
    for change in ({"proxyUserName": "new"}, {"proxyPassword": "new"}, {"port": 99999}):
        with pytest.raises(Error, match="invalid_proxy"):
            await api.dispatch("/browser/update/partial", {**data, **change}, "*")
    api.driver.store.save.assert_not_called()


@pytest.mark.parametrize("busy", [False, True])
async def test_ineligible_second_row_rejects_the_entire_patch(api, busy):
    store = api.driver.store
    store.data["groups"]["restricted"] = "Restricted"
    first = add(api, "alice")
    other = store.put({"groupId": "restricted"})
    if busy:
        api.driver.running[other["id"]] = object()
    store.save.reset_mock()
    data = {"ids": [first["id"], other["id"]], "remark": "change", **ROUTE}
    with pytest.raises(Error, match="environment_busy" if busy else "not_found"):
        await api.dispatch(
            "/browser/update/partial", data, "*" if busy else ["default"]
        )
    store.save.assert_not_called()
    assert store.data["profiles"][first["id"]]["remark"] == ""
