# SPDX-License-Identifier: GPL-3.0-only
"""Profile writes must apply the names and IDs shown in the editor."""

import copy

import pytest

from boringbrowser import Driver, Error
from boringbrowser.api import API

CREATE = "/v1/environments/create"
EDIT = "/v1/environments/edit"


@pytest.fixture
async def api(tmp_path):
    driver = Driver(tmp_path)
    try:
        db = driver.store.data
        db["groups"]["g"] = "Team"
        db["tags"] = {
            k: {"id": k, "tagName": k.upper(), "tagColor": "#3366EF"} for k in "abcd"
        }
        yield API(driver, None)
    finally:
        await driver.close()


def draft(tags=("b", "a")):
    return {
        "name": "Test",
        "groupId": "g",
        "tags": list(tags),
        "selectedCatalog": {
            "group": {"id": "g", "groupName": "Team"},
            "tags": [
                {"id": k, "tagName": k.upper() if k in ("a", "b", "c", "d") else None}
                for k in tags
            ],
        },
    }


async def test_only_reviewed_names_matter_and_snapshot_is_not_stored(api):
    body = draft()
    original = copy.deepcopy(body)
    await api.dispatch("/group/add", {"groupName": "Other"}, "*")
    await api.dispatch("/browserTag/update", {"id": "d", "tagName": "New"}, "*")
    created = await api.dispatch(CREATE, body, "*", True)
    assert body == original and created["tagNames"] == ["B", "A"]
    assert "selectedCatalog" not in created
    profile = api.driver.store.data["profiles"][created["id"]]
    assert "selectedCatalog" not in profile
    await api.dispatch("/browserTag/update", {"id": "a", "tagColor": "#0033FE"}, "*")
    # An edit can omit unchanged IDs while still guarding the displayed names.
    updated = await api.dispatch(
        EDIT,
        {
            "id": created["id"],
            "revision": created["revision"],
            "remark": "updated",
            "selectedCatalog": body["selectedCatalog"],
        },
        "*",
        True,
    )
    assert updated["remark"] == "updated" and updated["tags"] == ["b", "a"]


@pytest.mark.parametrize("path", [CREATE, EDIT])
@pytest.mark.parametrize(
    "change", ["tag", "group", "different_id", "missing", "renamed_id", "wrong_order"]
)
async def test_new_and_existing_profiles_reject_stale_names(api, path, change):
    body = draft()
    if path == EDIT:
        existing = await api.dispatch(CREATE, {"name": "Existing"}, "*", True)
        body.update(id=existing["id"], revision=existing["revision"])
    if change == "tag":
        await api.dispatch("/browserTag/update", {"id": "b", "tagName": "Beta"}, "*")
    elif change == "group":
        await api.dispatch("/group/edit", {"id": "g", "groupName": "Other"}, "*")
    elif change == "different_id":
        body["groupId"] = "default"
    elif change == "missing":
        await api.dispatch("/group/delete", {"id": "g"}, "*")
    elif change == "renamed_id":
        await api.dispatch("/browserTag/delete", {"id": "b"}, "*")
        await api.dispatch(
            "/browserTag/create", {"tagName": "B", "tagColor": "#3366EF"}, "*"
        )
    else:
        body["tags"].reverse()
    before = copy.deepcopy(api.driver.store.data)
    with pytest.raises(Error, match="profile_changed") as conflict:
        await api.dispatch(path, body, "*", True)
    assert conflict.value.status == 409 and before == api.driver.store.data


async def test_legacy_tag_ids_may_be_retained_or_removed_but_not_copied(api):
    old = ["missing label", "a", "a", "b", "c"]
    row = await api.dispatch(CREATE, {"tags": old, "groupId": "g"}, "*")
    for tags in (old, old[:-1], ["a", "missing label"]):
        body = draft(tags)
        with pytest.raises(Error):
            await api.dispatch(CREATE, body, "*", True)
        saved = await api.dispatch(EDIT, dict(body, id=row["id"]), "*", True)
        assert saved["tags"] == tags
    with pytest.raises(Error, match="profile_changed"):
        await api.dispatch(
            EDIT, dict(draft(["other missing"]), id=row["id"]), "*", True
        )


@pytest.mark.parametrize(
    "tags", [["a", "a"], ["a", "b", "c", "d"], ["a", None], [0], [[]], "a", {}]
)
async def test_invalid_tags_fail_before_write(api, tags):
    with pytest.raises(Error, match="invalid_tags"):
        await api.dispatch(CREATE, {**draft(), "tags": tags}, "*", True)
    assert not api.driver.store.data["profiles"]


@pytest.mark.parametrize("scope, admin", [("*", False), (["g"], False), (["g"], True)])
async def test_selection_check_is_not_a_catalog_oracle_for_api_keys(api, scope, admin):
    with pytest.raises(Error, match="forbidden"):
        await api.dispatch(CREATE, draft(), scope, admin)
    saved = await api.dispatch(CREATE, {"name": "Normal", "groupId": "g"}, scope)
    with pytest.raises(Error, match="forbidden"):
        await api.dispatch(EDIT, dict(draft(), id=saved["id"]), scope, admin)
    assert "revision" not in saved and "tagNames" not in saved
