# SPDX-License-Identifier: GPL-3.0-only
"""Drawer and compatible API writers share the same catalog."""

import copy

import pytest

from boringbrowser import Driver, Error
from boringbrowser.api import API
from boringbrowser.settings import Store

PATH = "/v1/console/tags"
TAG = {"tagName": "Field", "tagColor": "#5989FF"}


@pytest.fixture
async def api(tmp_path):
    async with Driver(tmp_path, idle_seconds=60) as driver:
        yield API(driver, None)


async def read(api):
    return await api.dispatch(PATH, {}, "*", True)


async def write(api, revision, op, **fields):
    body = {"catalogRevision": revision, "op": op, **fields}
    return await api.dispatch(PATH, body, "*", True)


@pytest.mark.parametrize(
    "scope,admin", [("*", False), (["default"], True), ([], False)]
)
async def test_admin_only(api, scope, admin):
    rev = (await read(api))["catalogRevision"]
    for data in ({}, {"op": "create", "catalogRevision": rev, **TAG}):
        with pytest.raises(Error, match="forbidden"):
            await api.dispatch(PATH, data, scope, admin)
    assert not (await read(api))["tags"]


async def test_catalog_lifecycle_and_independent_writers(api, tmp_path):
    store = api.driver.store
    state = await read(api)
    assert state["tags"] == []
    added = await write(api, state["catalogRevision"], "create", **TAG)
    rev = added["catalogRevision"]
    (tag,) = added["tags"]
    key = tag["id"]
    assert tag == {"id": key, **TAG, "used": 0}
    assert (await api.dispatch("/v1/console/sync", {}, "*", True))[
        "catalogRevision"
    ] == rev
    tag["tagColor"] = "#000000"
    assert (await read(api))["tags"][0]["tagColor"] == TAG["tagColor"]
    before = store.revision
    await write(api, rev, "update", id=key, **TAG)
    assert before == store.revision
    with pytest.raises(Error, match="profile_changed"):
        await write(api, state["catalogRevision"], "delete", id=key)
    updated = await write(
        api, rev, "update", id=key, tagName="  North  ", tagColor="#34FFFF"
    )
    assert updated["tags"][0]["tagName"] == "North"
    assert Store(tmp_path).data["tags"][key]["tagColor"] == "#34FFFF"
    await api.dispatch("/browserTag/update", {"id": key, "tagName": "South"}, "*")
    with pytest.raises(Error, match="profile_changed") as conflict:
        await write(api, updated["catalogRevision"], "delete", id=key)
    assert conflict.value.status == 409
    last = await read(api)
    assert last["tags"][0]["tagName"] == "South"
    assert not (await write(api, last["catalogRevision"], "delete", id=key))["tags"]
    assert not Store(tmp_path).data["tags"]


async def test_reference_counts_and_deletion_recheck_without_polling(api):
    new = await write(api, (await read(api))["catalogRevision"], "create", **TAG)
    key = new["tags"][0]["id"]
    api.driver.configure(tags=[key, key], remark="do not export")
    api.driver.configure(tags=["retired", key])
    assert (await read(api))["tags"] == [{"id": key, **TAG, "used": 2}]
    with pytest.raises(Error, match="tag_in_use") as conflict:
        await write(api, new["catalogRevision"], "delete", id=key)
    assert conflict.value.status == 409
    assert len(api.driver.store.data["tags"]) == 1


@pytest.mark.parametrize(
    "op,fields,error",
    [
        ("create", {**TAG, "id": "external"}, "invalid_request"),
        ("create", {**TAG, "tagName": "  "}, "invalid_tag_name"),
        ("create", {**TAG, "tagName": "two\nlines"}, "invalid_tag_name"),
        ("create", {**TAG, "tagName": "x" * 51}, "invalid_tag_name"),
        ("create", {**TAG, "tagName": 0}, "invalid_tag_name"),
        ("create", {**TAG, "tagColor": "#FFF"}, "invalid_tag_color"),
        ("create", {**TAG, "tagColor": "3366EF"}, "invalid_tag_color"),
        ("create", {**TAG, "tagColor": None}, "invalid_tag_color"),
        ("delete", {"id": "missing"}, "not_found"),
        ("delete", {"ids": ["a"]}, "invalid_id"),
        ("update", {"id": ["a"], **TAG}, "invalid_id"),
        ("update", {"id": "a", **TAG, "other": 1}, "invalid_request"),
        ("updateRelation", {}, "invalid_request"),
        ("clear", {}, "invalid_request"),
        ([], {}, "invalid_request"),
    ],
)
async def test_invalid_commands_do_not_write(api, op, fields, error):
    rev = (await read(api))["catalogRevision"]
    with pytest.raises(Error, match=error):
        await write(api, rev, op, **fields)
    assert (await read(api)) == {"catalogRevision": rev, "tags": []}


async def test_catalog_limit_and_name_normalization(api):
    for index in range(20):
        name = "Café" if not index else str(index)
        await api.dispatch("/browserTag/create", {**TAG, "tagName": name}, "*")
    s = await read(api)
    rev = s["catalogRevision"]
    with pytest.raises(Error, match="tag_limit"):
        await write(api, rev, "create", **TAG)
    with pytest.raises(Error, match="tag_name_taken"):
        await write(
            api,
            rev,
            "update",
            id=s["tags"][1]["id"],
            tagName=" CAFE\u0301 ",
            tagColor="#0055EE",
        )
    assert (
        len((await write(api, rev, "update", id=s["tags"][0]["id"], **TAG))["tags"])
        == 20
    )


async def test_sorting_change_invalidates_an_open_group_form(api):
    group = (
        await api.dispatch("/group/add", {"groupName": "Active", "sortNum": -42}, "*")
    )["id"]
    rev = (await read(api))["catalogRevision"]
    data = {"id": group, "groupName": "Active", "catalogRevision": rev}
    store = api.driver.store
    initial = store.revision
    await api.dispatch("/group/edit", data, "*", True)
    assert store.revision == initial
    await api.dispatch("/group/edit", {**data, "sortNum": 1}, "*", True)
    with pytest.raises(Error, match="profile_changed"):
        await api.dispatch("/group/delete", data, "*", True)
    assert (await api.dispatch("/group/detail", {"id": group}, "*"))["sortNum"] == 1
    current = {
        **data,
        "sortNum": None,
        "catalogRevision": (await read(api))["catalogRevision"],
    }
    await api.dispatch("/group/edit", current, "*", True)
    assert "sortNum" not in await api.dispatch("/group/detail", {"id": group}, "*")
    for bad in (None, 2**53, True, 1.1):
        with pytest.raises(Error, match="invalid_sort_number"):
            await api.dispatch("/group/add", {"groupName": "New", "sortNum": bad}, "*")
    with pytest.raises(Error, match="group_name_taken"):
        await api.dispatch("/group/add", {"groupName": " active "}, "*")


async def test_storage_error_preserves_both_revisions(api, monkeypatch):
    store = api.driver.store
    before = copy.deepcopy(store.data)
    state = await read(api)

    def fail():
        raise OSError("disk")

    monkeypatch.setattr(store, "save", fail)
    with pytest.raises(OSError):
        await write(api, state["catalogRevision"], "create", **TAG)
    assert before == store.data and await read(api) == state
