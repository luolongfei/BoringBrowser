# SPDX-License-Identifier: GPL-3.0-only
"""Unambiguous writes and stable record IDs across deletion and restart."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from boringbrowser.api import API
from boringbrowser.settings import Error, Store

LOG = dict(log_name="demo", log_type="testing", log_key="key", log_value="synthetic")


def open_api(root):
    return API(SimpleNamespace(store=Store(root), running={}), None)


@pytest.mark.parametrize("operation", ["delete", "clear"])
@pytest.mark.parametrize("legacy", [True, False])
async def test_never_reuse_a_record_id(tmp_path, legacy, operation):
    api = open_api(tmp_path)
    for expected in (1, 2):
        assert (await api.dispatch("/extralog/add", LOG, "*"))["id"] == expected
    if legacy:
        api.driver.store.data.pop("recordSeq")
        api.driver.store.save()
        api = open_api(tmp_path)
    await api.dispatch(
        "/extralog/" + operation, {"id": 2} if operation == "delete" else {}, "*"
    )
    api = open_api(tmp_path)
    row = await api.dispatch("/extralog/add", LOG, "*")
    assert row["id"] == 3
    with pytest.raises(Error, match="not_found"):
        await api.dispatch("/extralog/delete", {"id": 2}, "*")
    assert await api.dispatch("/extralog/detail", {"id": 3}, "*") == row


@pytest.mark.parametrize("previous", [False, True])
async def test_failed_write_restores_rows_and_sequence(tmp_path, previous, monkeypatch):
    api = open_api(tmp_path)
    if previous:
        await api.dispatch("/extralog/add", LOG, "*")
    store = api.driver.store
    before = deepcopy(store.data)
    with monkeypatch.context() as m:
        m.setattr(store, "save", Mock(side_effect=OSError("full")))
        with pytest.raises(OSError):
            await api.dispatch("/extralog/add", LOG, "*")
    assert store.data == before
    assert (await api.dispatch("/extralog/add", LOG, "*"))["id"] == (
        2 if previous else 1
    )


async def test_ambiguous_targets_and_unrecognized_fields_are_not_writes(tmp_path):
    api = open_api(tmp_path)
    await api.dispatch("/extralog/add", LOG, "*")
    group = await api.dispatch("/group/add", {"groupName": "Group"}, "*")
    tag = await api.dispatch(
        "/browserTag/create", {"tagName": "Tag", "tagColor": "#fefefe"}, "*"
    )
    env = api.driver.store.put({"name": "Test"})["id"]
    store = api.driver.store
    before = deepcopy(store.data)
    revision = store.revision
    for path, fields in [
        ("/group/delete", {**group, "groupId": "default"}),
        ("/group/edit", {**group, "groupName": "Other", "unknown": True}),
        ("/group/add", {**group, "groupName": "Other"}),
        ("/browserTag/update", {"id": tag["id"], "name": "Other"}),
        ("/browserTag/update", {"id": tag["id"]}),
        ("/browserTag/updateRelation", {"browserId": env, "tagIds": [tag["id"]]}),
        (
            "/browserTag/updateRelation",
            {"browserId": env, "id": "other", "addTagIds": [tag["id"]]},
        ),
        ("/extralog/add", {**LOG, "id": 1}),
        ("/extralog/update", {"id": 1, "log_name": "demo", "recordId": 2}),
        ("/extralog/delete", {"id": 1, "ids": [1]}),
        ("/extralog/clear", {"id": 1}),
    ]:
        with pytest.raises(Error):
            await api.dispatch(path, fields, "*")
        assert store.data == before and store.revision == revision


@pytest.mark.parametrize("invalid", [0, False, [], {}])
async def test_invalid_window_id_does_not_create_a_profile(tmp_path, invalid):
    api = open_api(tmp_path)
    with pytest.raises(Error, match="invalid_id"):
        await api.dispatch("/browser/update", {"id": invalid, "name": "bad"}, "*")
    assert not api.driver.store.data["profiles"]


async def test_log_detail_local_owner_only_and_legacy_shape(tmp_path):
    api = open_api(tmp_path)
    store = api.driver.store
    store.data["records"]["11"] = dict(LOG, id=11, extra="private")
    store.save()
    row = await api.dispatch("/extralog/add", LOG, "*")
    assert row["log_username"] == "local" and len(row["log_userid"]) == 32
    assert row["log_desc"] == row["log_extra_info"] == row["log_remark"] == ""
    assert row["created_time"] and row["id"] == 12
    api = open_api(tmp_path)
    assert (
        await api.dispatch("/extralog/detail", {"id": "12", "name": "ignored"}, "*")
        == row
    )
    old = await api.dispatch("/extralog/detail", {"id": 11}, "*")
    assert old["log_username"] == old["log_userid"] == old["created_time"] == ""
    assert "extra" not in old
    assert (await api.dispatch("/extralog/list", {}, "*"))["list"] == [row, old]
    assert (await api.dispatch("/extralog/add", LOG, "*"))["log_userid"] == row[
        "log_userid"
    ]
    for selector in (
        {"id": 12.0},
        {"id": True},
        {"id": "012"},
        {"id": 12, "ids": [11]},
        {"id": 12, "name": False},
    ):
        with pytest.raises(Error):
            await api.dispatch("/extralog/detail", selector, "*")
    with pytest.raises(Error, match="forbidden"):
        await api.dispatch("/extralog/detail", {"id": 12}, ["default"])
    independent = await open_api(tmp_path / "other").dispatch("/extralog/add", LOG, "*")
    assert independent["log_userid"] != row["log_userid"]
