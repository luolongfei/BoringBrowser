# SPDX-License-Identifier: GPL-3.0-only
"""Regression tests for the local compatibility layer, without external services."""

import json

import pytest

from boringbrowser import Driver, Error, Session
from boringbrowser.api import API
from boringbrowser.settings import Store


@pytest.fixture
def api(tmp_path):
    return API(Driver(tmp_path), relay=None)


async def test_group_and_window_lifecycle(api):
    group = (await api.dispatch("/group/add", {"groupName": "A"}, "*"))["id"]
    scope = [group]
    await api.dispatch("/group/edit", {"id": group, "groupName": "B"}, "*")
    info = await api.dispatch("/group/detail", {"id": group}, scope)
    assert info == {"id": group, "groupName": "B"}
    assert (await api.dispatch("/group/list", {}, scope))["list"] == [info]
    with pytest.raises(Error, match="forbidden"):
        await api.dispatch("/group/delete", {"id": group}, scope)
    with pytest.raises(Error, match="group_forbidden"):
        await api.dispatch("/browser/add", {"groupId": "default"}, scope)

    row = await api.dispatch("/browser/add", {"name": "First", "groupId": group}, scope)
    ref = {"id": row["id"]}
    with pytest.raises(Error, match="group_not_empty"):
        await api.dispatch("/group/delete", {"id": group}, "*")
    await api.dispatch("/browser/modify", {**ref, "name": "Updated"}, scope)
    await api.dispatch("/browser/remark/update", {**ref, "remark": "test"}, scope)
    detail = await api.dispatch("/browser/detail", ref, scope)
    assert (detail["name"], detail["remark"], detail["groupName"]) == (
        "Updated",
        "test",
        "B",
    )
    assert detail["seq"] == row["seq"]
    move = {"browserIds": [row["id"]], "groupId": "default"}
    with pytest.raises(Error, match="group_forbidden"):
        await api.dispatch("/browser/group/update", move, scope)
    assert (await api.dispatch("/browser/detail", ref, scope))["groupId"] == group
    await api.dispatch("/browser/group/update", move, "*")
    with pytest.raises(Error, match="not_found"):
        await api.dispatch("/browser/detail", ref, scope)
    await api.dispatch("/group/delete", {"id": group}, "*")
    await api.dispatch("/browser/delete", ref, ["default"])
    assert (await api.dispatch("/browser/list", {}, "*"))["totalNum"] == 0


async def test_pagination_filters_before_counting(api):
    other = (await api.dispatch("/group/add", {"groupName": "Hidden"}, "*"))["id"]
    await api.dispatch("/browser/add", {"groupId": other, "name": "Match hidden"}, "*")
    rows = [
        await api.dispatch("/browser/update", {"name": n}, "*")
        for n in ("Match A", "Other", "Match B")
    ]
    params = {"pageSize": 1, "name": "Match"}
    for index, expected in enumerate([[rows[0]], [rows[2]], []]):
        page = await api.dispatch(
            "/browser/list", {**params, "page": index}, ["default"]
        )
        assert page["totalNum"] == 2
        assert page["list"] == expected
    assert (await api.dispatch("/browser/list", {"pageSize": 101}, "*"))[
        "pageSize"
    ] == 100
    for bad in ({"page": -1}, {"pageSize": 0}, {"page": True}, {"pageSize": "2"}):
        with pytest.raises(Error, match="invalid_request"):
            await api.dispatch("/browser/list", bad, "*")


@pytest.mark.parametrize(
    "scheme,host,authority",
    [("http", "proxy.test", "proxy.test"), ("socks5", "::1", "[::1]")],
)
async def test_proxy_update_redacts_credentials_and_persists(
    api, scheme, host, authority
):
    scope = ["default"]
    env = api.driver.configure()
    params = {
        "ids": [env],
        "proxyMethod": 2,
        "proxyType": scheme,
        "host": host,
        "port": 8080,
        "proxyUserName": "fixture-user",
        "proxyPassword": "fixture-password",
    }
    updated = await api.dispatch("/browser/proxy/update", params, scope)
    detail = await api.dispatch("/browser/detail", {"id": env}, scope)
    listing = await api.dispatch("/browser/list", {}, scope)
    visible = json.dumps([updated, detail, listing])
    assert "fixture-user" not in visible and "fixture-password" not in visible
    assert detail["proxy"] == {
        "server": f"{scheme}://{authority}:8080",
        "authenticated": True,
    }

    def saved():
        return Store(api.driver.store.root).data["profiles"][env]["proxy"]

    before = saved()
    assert (
        before["username"] == params["proxyUserName"]
        and before["password"] == params["proxyPassword"]
    )
    for invalid in (
        {"port": 0},
        {"port": 65536},
        {"proxyPassword": ""},
        {"proxyType": "unsupported"},
    ):
        with pytest.raises(Error, match="invalid_proxy"):
            await api.dispatch("/browser/proxy/update", {**params, **invalid}, scope)
        assert saved() == before
    await api.dispatch(
        "/browser/proxy/update", {"ids": [env], "proxyType": "noproxy"}, scope
    )
    assert saved() is None


async def test_mixed_scope_batches_leave_all_profiles_untouched(api):
    group = (await api.dispatch("/group/add", {"groupName": "Private"}, "*"))["id"]
    ok = api.driver.configure(name="Allowed")
    hidden = api.driver.configure(name="Private", groupId=group)
    before = Store(api.driver.store.root).data
    for path, options in [
        ("/browser/delete/ids", {}),
        (
            "/browser/proxy/update",
            {"proxyType": "http", "host": "proxy.test", "port": 8080},
        ),
        ("/browser/update/partial", {"name": "Renamed"}),
    ]:
        with pytest.raises(Error, match="not_found"):
            await api.dispatch(path, {"ids": [ok, hidden], **options}, ["default"])
        assert api.driver.store.data == before
        assert Store(api.driver.store.root).data == before


async def test_close_by_id_and_sequence_only_stops_authorized_sessions(api):
    group = (await api.dispatch("/group/add", {"groupName": "Restricted"}, "*"))["id"]

    def attach(group_id):
        # Use real session cleanup with an empty resource stack. No browser or network.
        key = api.driver.configure(groupId=group_id)
        profile = api.driver.store.data["profiles"][key]
        session = Session(api.driver, profile, "persistent", "auto", None)
        session.phase = "running"
        api.driver.running[key] = session
        return session

    first, other, hidden = attach("default"), attach("default"), attach(group)
    scope = ["default"]
    with pytest.raises(Error, match="not_found"):
        await api.dispatch("/browser/close", {"id": hidden.env}, scope)
    with pytest.raises(Error, match="environment_busy"):
        await api.dispatch("/browser/delete", {"id": first.env}, scope)
    with pytest.raises(Error, match="invalid_request"):
        await api.dispatch("/browser/close/byseqs", {"seqs": [True]}, scope)
    assert not any(s.closed.is_set() for s in (first, other, hidden))
    seqs = [first.profile["seq"], hidden.profile["seq"]]
    await api.dispatch("/browser/close/byseqs", {"seqs": seqs}, scope)
    assert first.closed.is_set() and not other.closed.is_set()
    assert await api.dispatch("/browser/opened/ids", {}, scope) == [other.env]
    await api.dispatch("/browser/close", {"id": other.env}, scope)
    assert other.closed.is_set() and not hidden.closed.is_set()
    assert await api.dispatch("/browser/opened/ids", {}, "*") == [hidden.env]
    await hidden.stop()
