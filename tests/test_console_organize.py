# SPDX-License-Identifier: GPL-3.0-only
"""Console organization is one guarded update, even when API clients write too."""

import copy

import pytest

from boringbrowser import Driver, Error
from boringbrowser.api import API

PATH = "/v1/console/organize"


@pytest.fixture
async def api(tmp_path):
    driver = Driver(tmp_path)
    try:
        driver.store.data["groups"]["other"] = "Team"
        driver.store.data["tags"] = {
            k: {"id": k, "tagName": k.upper(), "tagColor": "#3366EF"}
            for k in ("a", "b", "c", "d")
        }
        driver.configure(
            name="One",
            tags=["b", "a"],
            account={"username": "synthetic", "password": "testing"},
            urls=["https://example.test/first"],
        )
        driver.configure(name="Two", tags=["b", "c"], remark="keep")
        yield API(driver, None)
    finally:
        await driver.close()


async def selection(api):
    state = await api.dispatch("/v1/console/sync", {}, "*", True)
    return [{"id": p["id"], "revision": p["revision"]} for p in state["environments"]]


async def send(api, items, **changes):
    db = api.driver.store.data
    catalog = api._revision([db["groups"], db["tags"]])
    return await api.dispatch(
        PATH, {"items": items, "catalogRevision": catalog, **changes}, "*", True
    )


@pytest.mark.parametrize(
    "scope,admin", [("*", False), (["default"], True), (["default"], False)]
)
async def test_admin_only(api, scope, admin):
    with pytest.raises(Error) as denied:
        await api.dispatch(
            PATH, {"items": await selection(api), "groupId": "other"}, scope, admin
        )
    assert denied.value.status == 403


async def test_atomic_move_tags_and_noop(api, tmp_path):
    store = api.driver.store
    items = await selection(api)
    before = copy.deepcopy(store.data)
    rev = store.revision
    params = {"groupId": "other", "addTagIds": ["c", "d"], "removeTagIds": ["b"]}
    assert await send(api, items, **params) == {"updated": 2}
    assert store.revision == rev + 1
    expected = copy.deepcopy(before)
    for selected, tags in zip(items, [["a", "c", "d"], ["c", "d"]]):
        expected["profiles"][selected["id"]].update(groupId="other", tags=tags)
    assert store.data == expected
    fresh = await selection(api)
    assert all(new["revision"] != old["revision"] for new, old in zip(fresh, items))
    assert await send(api, fresh, **params) == {"updated": 0}
    assert store.revision == rev + 1
    await api.driver.close()
    other = Driver(tmp_path)
    try:
        assert other.store.data == expected
    finally:
        await other.close()


@pytest.mark.parametrize(
    "reason,code",
    [
        ("busy", "environment_busy"),
        ("stale", "profile_changed"),
        ("disappeared", "not_found"),
        ("duplicate", "invalid_request"),
        ("stale_hidden", "profile_changed"),
    ],
)
async def test_last_item_conflict_does_not_move_any(api, reason, code):
    items = await selection(api)
    ident = items[-1]["id"]
    if reason == "busy":
        api.driver.running[ident] = object()
    elif reason == "stale":
        api.driver.configure(ident, name="Changed")
    elif reason == "disappeared":
        items[-1]["id"] = "gone"
    elif reason == "duplicate":
        items.append(items[0])
    else:
        api.driver.configure(ident, account={"password": "changed"})
    store = api.driver.store
    before = copy.deepcopy(store.data)
    old = store.file.read_bytes()
    try:
        with pytest.raises(Error) as conflict:
            await send(api, items, groupId="other")
        assert conflict.value.code == code
        assert store.data == before
        assert store.file.read_bytes() == old
    finally:
        api.driver.running.clear()


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"groupId": "missing"},
        {"proxy": None},
        {"groupId": None},
        {"addTagIds": ["a"], "removeTagIds": ["a"]},
        {"addTagIds": ["missing"]},
        {"removeTagIds": [1]},
        {"addTagIds": "abc"},
        {"addTagIds": [{}]},
        {"addTagIds": ["c", "d"]},
        {"name": "new", "groupId": "other"},
    ],
)
async def test_invalid_updates(api, fields):
    rev = api.driver.store.revision
    with pytest.raises(Error):
        await send(api, await selection(api), **fields)
    assert api.driver.store.revision == rev


@pytest.mark.parametrize(
    "items",
    [
        None,
        {},
        [],
        [None],
        [{}],
        [{"id": "a"}],
        [{"id": [], "revision": 0}],
        [{}] * 101,
    ],
)
async def test_invalid_items(api, items):
    with pytest.raises(Error):
        await send(api, items, groupId="other")


async def test_legacy_tags_are_never_silently_dropped(api):
    ident = (await selection(api))[0]["id"]
    imported = ["a", "c", "imported", "b", "d"]
    api.driver.configure(ident, tags=imported)
    assert await send(api, await selection(api), groupId="other") == {"updated": 2}
    assert api.driver.store.data["profiles"][ident]["tags"] == imported
    assert await send(api, await selection(api), removeTagIds=["d"]) == {"updated": 1}
    assert api.driver.store.data["profiles"][ident]["tags"] == imported[:-1]


async def test_storage_failure_rolls_back(api, monkeypatch):
    def reject():
        raise OSError("full")

    store = api.driver.store
    items = await selection(api)
    original = store.data["profiles"]
    monkeypatch.setattr(store, "save", reject)
    with pytest.raises(OSError):
        await send(api, items, groupId="other", addTagIds=["d"], remark="pending")
    assert store.data["profiles"] is original
    assert await selection(api) == items


@pytest.mark.parametrize("field", ["group", "tag", "missing", "profile_revision"])
async def test_stale_target_names_require_a_new_preview(api, field):
    store = api.driver.store
    items = await selection(api)
    state = await api.dispatch("/v1/console/sync", {}, "*", True)
    payload = dict(
        items=items,
        groupId="other",
        addTagIds=["d"],
        catalogRevision=state["catalogRevision"],
    )
    if field == "group":
        store.data["groups"]["other"] = "Renamed"
        store.data["groups"]["new"] = "Team"
    elif field == "tag":
        store.data["tags"]["d"]["tagName"] = "Renamed"
    elif field == "missing":
        del payload["catalogRevision"]
    else:
        payload["catalogRevision"] = items[0]["revision"]
    before = copy.deepcopy(store.data)
    with pytest.raises(Error) as failed:
        await api.dispatch(PATH, payload, "*", True)
    assert failed.value.code == "profile_changed"
    assert failed.value.status == 409 and store.data == before


async def test_unrelated_profile_edit_does_not_invalidate_catalog(api):
    state = await api.dispatch("/v1/console/sync", {}, "*", True)
    items = await selection(api)
    api.driver.configure(items[1]["id"], remark="Edited elsewhere")
    assert await send(
        api, items[:1], catalogRevision=state["catalogRevision"], groupId="other"
    ) == {"updated": 1}


async def test_remark_replace_and_clear_are_guarded_sparse_updates(api, tmp_path):
    store = api.driver.store
    items = await selection(api)
    other = api.driver.configure(name="Unselected", remark="untouched")
    before = copy.deepcopy(store.data)
    revision = store.revision
    # Supplementary characters are one Unicode code point each.
    text = "👋" * 4094 + "\n文"
    assert await send(api, items, groupId="other", remark=text) == {"updated": 2}
    expected = copy.deepcopy(before)
    for item in items:
        expected["profiles"][item["id"]].update(groupId="other", remark=text)
    assert store.data == expected
    assert store.revision == revision + 1
    with pytest.raises(Error, match="profile_changed"):
        await send(api, items, remark="")
    first = {item["id"] for item in items}
    selected = [item for item in await selection(api) if item["id"] in first]
    assert await send(api, selected, remark=text) == {"updated": 0}
    assert store.revision == revision + 1
    assert await send(api, selected, remark="") == {"updated": 2}
    selected = [item for item in await selection(api) if item["id"] in first]
    assert await send(api, selected, remark="") == {"updated": 0}
    for item in items:
        expected["profiles"][item["id"]]["remark"] = ""
    assert store.data == expected
    assert store.revision == revision + 2
    assert store.data["profiles"][other]["remark"] == "untouched"
    await api.driver.close()
    async with Driver(tmp_path, idle_seconds=60) as reopened:
        assert reopened.store.data == expected


@pytest.mark.parametrize("value", [None, 1, False, [], {}, " \n", "x" * 4097, "\ud800"])
async def test_invalid_remark_cannot_apply_other_changes(api, value):
    store = api.driver.store
    revision = store.revision
    before = copy.deepcopy(store.data)
    with pytest.raises(Error) as error:
        await send(api, await selection(api), groupId="other", remark=value)
    assert error.value.code == "invalid_request"
    assert store.data == before
    assert store.revision == revision


async def test_edited_remark_on_last_target_cancels_entire_batch(api):
    items = await selection(api)
    api.driver.configure(items[-1]["id"], remark="Edited elsewhere")
    store = api.driver.store
    before = copy.deepcopy(store.data)
    revision = store.revision
    with pytest.raises(Error) as error:
        await send(api, items, removeTagIds=["b"], remark="")
    assert error.value.code == "profile_changed"
    assert store.data == before
    assert store.revision == revision


async def test_legacy_missing_remark_is_already_clear(api, tmp_path):
    store = api.driver.store
    first = (await selection(api))[0]["id"]
    del store.data["profiles"][first]["remark"]
    store.save()
    raw = store.file.read_bytes()
    await api.driver.close()
    async with Driver(tmp_path, idle_seconds=60) as driver:
        reopened = API(driver, None)
        items = [p for p in await selection(reopened) if p["id"] == first]
        assert await send(reopened, items, remark="") == {"updated": 0}
        assert driver.store.file.read_bytes() == raw
