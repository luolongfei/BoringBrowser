# SPDX-License-Identifier: GPL-3.0-only
"""Scoped local window queries, including reordered and sparse snapshots."""

from types import SimpleNamespace

import pytest

from boringbrowser import Driver, Error
from boringbrowser.api import API
from boringbrowser.compat import window_page
from boringbrowser.settings import validate_profile


@pytest.fixture
async def api(tmp_path):
    async with Driver(tmp_path, idle_seconds=60) as driver:
        yield API(driver, relay=None)


async def test_blank_remark_is_an_exact_filter_before_counting(api):
    hidden = (await api.dispatch("/group/add", {"groupName": "Private"}, "*"))["id"]
    add = api.driver.configure
    keys = [
        add(name="Straße", groupId=hidden),
        add(name="Straße"),
        add(name="Straße", remark=" "),
        add(name="Other"),
        add(name="Straße", remark="note"),
        add(name="Straße"),
    ]
    filters = {"ids": keys, "name": "STRASSE", "sort": "desc", "opened": False}

    async def query(**options):
        page = await api.dispatch("/browser/list", {**filters, **options}, ["default"])
        return page["totalNum"], [item["id"] for item in page["list"]]

    assert await query() == (4, [keys[i] for i in (5, 4, 2, 1)])
    assert await query(remark="", page=1, pageSize=1) == (2, [keys[1]])
    assert await query(remark=" ") == (1, [keys[2]])
    assert await query(remark="note", minSeq=2, maxSeq=4) == (0, [])
    assert await query(remark="", groupId=hidden) == (0, [])
    with pytest.raises(Error, match="invalid_request"):
        await query(remark=None)


async def test_owner_flags_describe_local_windows_without_granting_access(api):
    scope = ["default"]
    hidden = (await api.dispatch("/group/add", {"groupName": "Private"}, "*"))["id"]
    other = api.driver.configure(groupId=hidden)
    ref = {"id": api.driver.configure()}
    detail = await api.dispatch("/browser/detail", ref, scope)
    assert detail["belongToMe"] is True
    for key in ("isShare", "isDelete", "isRemove"):
        assert type(detail[key]) is int and detail[key] == 0
    for owned in (True, False):
        page = await api.dispatch("/browser/list", {"ownedByMe": owned}, scope)
        assert page["list"] == [detail]
        assert page["totalNum"] == 1
    with pytest.raises(Error, match="not_found"):
        await api.dispatch("/browser/detail", {"id": other}, scope)
    await api.dispatch("/browser/delete", ref, scope)
    assert (await api.dispatch("/browser/list", {}, scope))["totalNum"] == 0


@pytest.mark.parametrize("sort", ["asc", "desc"])
@pytest.mark.parametrize("order", [(1, 3, 4, 5, 8, 9), (1, 9, 3, 5, 4, 8)])
def test_scope_and_pagination_are_stable_even_after_reordering(sort, order):
    # A denied record must be skipped before inspecting sequence or other fields,
    # including on a second pass through a reordered snapshot.
    profiles = [{"seq": n, "groupId": "default"} for n in order]
    profiles.insert(2, {"groupId": "private"})
    expected = sorted(order, reverse=sort == "desc")
    rendered = []

    def view(p):
        rendered.append(p["seq"])
        return p["seq"]

    for page in (0, 1, 2, 3, 10**30):
        rendered.clear()
        result = window_page(
            dict(enumerate(profiles)),
            {},
            {"sort": sort, "page": page, "pageSize": 2},
            view,
            lambda p: p["groupId"] == "default",
        )
        assert result["list"] == rendered == expected[page * 2 : (page + 1) * 2]
        assert result["total"] == result["totalNum"] == len(expected)
        assert result["page"] == page and result["pageSize"] == 2


@pytest.mark.parametrize(
    "path",
    [
        "/browser/add",
        "/browser/update",
        "/browser/modify",
        "/browser/update/partial",
        "/browser/proxy/update",
        "/browser/group/update",
        "/browser/remark/update",
        "/browser/delete",
        "/browser/delete/ids",
        "/v1/environments/delete",
    ],
)
async def test_mixed_targets_never_modify_any_profile(api, path):
    store = api.driver.store
    a, b = api.driver.configure(), api.driver.configure()
    before = store.revision
    for selectors in (
        {"id": b, "ids": [a]},
        {"ids": [a], "browserIds": [b]},
        {"id": a, "browserIds": [a]},
    ):
        with pytest.raises(Error) as failed:
            await api.dispatch(path, {**selectors, "remark": "updated"}, "*")
        assert failed.value.status == 400
    assert store.revision == before
    assert set(store.data["profiles"]) == {a, b}
    assert not any(p["remark"] for p in store.data["profiles"].values())


async def test_catalog_responses_do_not_mutate_saved_entries(api):
    store = api.driver.store
    tag = await api.dispatch(
        "/browserTag/create", dict(tagName="Test", tagColor="#cc0088"), "*"
    )
    record = await api.dispatch(
        "/extralog/add",
        dict(log_key="key", log_name="name", log_type="Test", log_value="value"),
        "*",
    )
    before = store.revision
    for obj in [
        tag,
        (await api.dispatch("/browserTag/list", {}, "*"))[0],
        (await api.dispatch("/v1/editor", {}, "*", True))["tags"][0],
    ]:
        obj["tagName"] = "edited"
    for obj in [
        record,
        await api.dispatch("/extralog/detail", {"id": record["id"]}, "*"),
        (await api.dispatch("/extralog/list", {}, "*"))["list"][0],
    ]:
        obj["log_value"] = "edited"
    assert store.data["tags"][tag["id"]]["tagName"] == "Test"
    assert store.data["records"][str(record["id"])]["log_value"] == "value"
    assert store.revision == before


async def test_session_profile_does_not_retain_saved_proxy_secrets(api):
    from boringbrowser import Session

    env = api.driver.configure(
        proxy={
            "server": "http://offline.test:8800",
            "username": "fixture",
            "password": "test",
        }
    )
    source = api.driver.store.data["profiles"][env]
    session = Session(api.driver, source, "temporary", "auto", None)
    assert session.profile["proxy"] == {
        "server": "http://offline.test:8800",
        "authenticated": True,
    }
    assert source["proxy"]["username"] == "fixture"


@pytest.fixture
def list_api():
    rows = [
        ("a", "default", "Match A"),
        ("hidden", "private", "Match hidden"),
        ("b", "default", "Match B"),
        ("c", "other", "Other"),
    ]
    profiles = {
        key: validate_profile(dict(id=key, seq=i, groupId=group, name=name))
        for i, (key, group, name) in enumerate(rows, 1)
    }
    groups = {"default": "Default", "private": "Private", "other": "Other"}
    store = SimpleNamespace(data=dict(groups=groups, profiles=profiles))
    return API(SimpleNamespace(store=store, running={}), relay=None)


@pytest.mark.parametrize("path", ["/v1/environments", "/browser/list"])
async def test_list_ids_never_expand_an_empty_selection(list_api, path):
    async def query(**filters):
        result = await list_api.dispatch(path, filters, ["default", "other"])
        rows = result if path == "/v1/environments" else result["list"]
        return [p["id"] for p in rows]

    assert await query() == ["a", "b", "c"]
    assert await query(ids=[]) == []
    assert await query(ids=["hidden", "missing"]) == []
    selected = ["c", "b", "hidden", "a", "b"]
    assert await query(ids=selected) == ["a", "b", "c"]
    assert await query(ids=selected, name="Match") == ["a", "b"]
    assert await query(ids=selected, groupId="other") == ["c"]
    if path == "/browser/list":
        assert await query(ids=selected, page=1, pageSize=1) == ["b"]
    else:
        assert await query(ids=["a"] * 1001) == ["a"]


@pytest.mark.parametrize("path", ["/v1/environments", "/browser/list"])
async def test_list_rejects_malformed_ids_before_filtering(list_api, path):
    for ids in (None, False, 0, "", "abc", {"a": True}):
        with pytest.raises(Error, match="^invalid_request$"):
            await list_api.dispatch(path, {"ids": ids}, "*")
    for bad in (None, True, 1, [], {}, "", "a/b"):
        with pytest.raises(Error, match="^invalid_id$"):
            await list_api.dispatch(path, {"ids": ["a", bad]}, [])
