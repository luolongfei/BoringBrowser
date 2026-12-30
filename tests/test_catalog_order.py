# SPDX-License-Identifier: GPL-3.0-only
"""Native and compatible callers must see the same group and tag order."""

import pytest

from boringbrowser import Driver, Error
from boringbrowser.api import API
from boringbrowser.settings import Store

RELATION = "/browserTag/updateRelation"


@pytest.fixture
async def api(tmp_path):
    driver = Driver(tmp_path)
    try:
        driver.store.data["tags"] = {
            k: {"id": k, "tagName": k.upper(), "tagColor": "#2255EE"} for k in "abcd"
        }
        yield API(driver, None)
    finally:
        await driver.close()


async def test_order_and_omitted_sort_numbers_across_pages_and_scopes(api):
    store = api.driver.store
    groups = store.data["groups"]
    groups.update({f"g{i}": f"Group {i}" for i in range(107)})
    store.data["groupSort"] = {"g0": 5, "g2": -1, "g3": -1, "g1": 0}
    store.save()
    full = await api.dispatch("/v1/groups", {}, "*")
    assert len(full) == 108
    assert [g["id"] for g in full[:4]] == ["g2", "g3", "default", "g1"]
    assert full[-1] == {"id": "g0", "groupName": "Group 0", "sortNum": 5}
    assert full[2] == {"id": "default", "groupName": groups["default"]}
    assert full[3]["sortNum"] == 0
    pages = [
        await api.dispatch("/group/list", {"all": True, "page": i}, "*") for i in (0, 1)
    ]
    assert len(pages[0]["list"]) == 100
    assert pages[0]["list"] + pages[1]["list"] == full
    assert (await api.dispatch("/v1/console/sync", {}, "*", True))["groups"] == full
    allowed = ["g0", "default", "g3"]
    assert await api.dispatch("/v1/groups", {}, allowed) == [full[1], full[2], full[-1]]
    assert list(groups)[:4] == ["default", "g0", "g1", "g2"]


@pytest.mark.parametrize("console", [True, False])
async def test_append_in_request_order_and_leave_unchanged_profiles_alone(api, console):
    driver = api.driver
    env = driver.configure(tags=["d", "a"])

    async def edit(add, remove):
        fields = {"addTagIds": add, "removeTagIds": remove}
        if not console:
            return await api.dispatch(RELATION, {"browserId": env, **fields}, "*")
        state = await api.dispatch("/v1/console/sync", {}, "*", True)
        row = state["environments"][0]
        return await api.dispatch(
            "/v1/console/organize",
            {
                "items": [{"id": env, "revision": row["revision"]}],
                "catalogRevision": state["catalogRevision"],
                **fields,
            },
            "*",
            True,
        )

    await edit(["c", "d", "c", "b"], ["a"])
    assert Store(driver.store.root).data["profiles"][env]["tags"] == ["d", "c", "b"]
    rev = driver.store.revision
    await edit(["d"], ["a"])
    if not console:
        await edit([], [])
    assert driver.store.revision == rev
    assert driver.store.data["profiles"][env]["tags"] == ["d", "c", "b"]


@pytest.mark.parametrize(
    ("add", "remove"),
    [
        (["a"], ["a"]),
        (["missing"], []),
        ([], ["missing"]),
        (["c", "d"], []),
    ],
)
async def test_invalid_relation_does_not_rewrite_store(api, add, remove):
    store = api.driver.store
    env = api.driver.configure(tags=["b", "a"])
    before = store.revision
    with pytest.raises(Error, match="invalid_tags"):
        await api.dispatch(
            RELATION, {"browserId": env, "addTagIds": add, "removeTagIds": remove}, "*"
        )
    assert store.revision == before
    assert store.data["profiles"][env]["tags"] == ["b", "a"]


async def test_imported_tags_can_be_preserved_or_reduced(api):
    env = api.driver.configure(tags=["d", "unknown", "a", "b", "c"])
    store = api.driver.store
    before = store.revision
    await api.dispatch(RELATION, {"browserId": env, "addTagIds": ["b"]}, "*")
    assert store.revision == before
    await api.dispatch(RELATION, {"browserId": env, "removeTagIds": ["a"]}, "*")
    with pytest.raises(Error, match="invalid_tags"):
        await api.dispatch(RELATION, {"browserId": env, "addTagIds": ["a"]}, "*")
    assert Store(store.root).data["profiles"][env]["tags"] == ["d", "unknown", "b", "c"]
