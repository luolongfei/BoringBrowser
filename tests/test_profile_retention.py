# SPDX-License-Identifier: GPL-3.0-only
"""Bound profile lookups and avoid holding stale settings during a handoff."""

import asyncio
import gc
import weakref
from types import SimpleNamespace

import pytest

from boringbrowser import Error, Session
from boringbrowser.api import API
from boringbrowser.control import control
from boringbrowser.settings import validate_profile

CHECKPOINTS = ("/v1/checkpoint", "/v1/ack-pause")
LIST = "/v1/environments"


class Tracked(dict):
    """Make replaced settings observable through weak references."""


@pytest.fixture
def api():
    profiles = Tracked()
    for seq, (ident, group) in enumerate((("z", "default"), ("a", "other")), 1):
        profiles[ident] = Tracked(
            validate_profile(
                dict(
                    id=ident,
                    seq=seq,
                    name=f"Window {ident}",
                    groupId=group,
                    mode="resident",
                    remark="before",
                )
            )
        )
    db = dict(profiles=profiles, groups={"default": "A", "other": "B"}, tags={})
    store = SimpleNamespace(data=db, save=lambda: None)
    return API(SimpleNamespace(store=store, running={}), None)


@pytest.fixture
async def session(api):
    driver = api.driver
    s = Session(driver, driver.store.data["profiles"]["z"], "resident", "auto", None)
    driver.running[s.env] = s
    s.phase = "running"
    try:
        yield s
    finally:
        await s.stop()


@pytest.mark.parametrize("path", CHECKPOINTS)
@pytest.mark.parametrize("cancel", [False, True])
async def test_pause_drops_replaced_profiles_before_resume(api, session, path, cancel):
    db = api.driver.store.data
    old_map = weakref.ref(db["profiles"])
    old_row = weakref.ref(db["profiles"]["a"])
    ref = {"id": session.env, "instanceId": session.id}
    ticket = await control(session, "request", {}, 60)
    pending = asyncio.create_task(api.dispatch(path, ref, ["default"]))
    try:
        await asyncio.sleep(0)
        assert session.phase == "paused" and not pending.done()
        await api.dispatch(
            "/browser/remark/update", {"ids": ["a"], "remark": "after"}, ["other"]
        )
        assert db["profiles"]["a"]["remark"] == "after"
        gc.collect()
        assert old_map() is None and old_row() is None
        if cancel:
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
            assert session.phase == "paused" and not session.ready.is_set()
    finally:
        await control(session, "release", ticket, 60)
        await asyncio.gather(pending, return_exceptions=True)
    assert session.phase == "running" and session.ready.is_set()
    if not cancel:
        assert pending.result() == session.info()


@pytest.mark.parametrize("path", CHECKPOINTS)
async def test_checkpoint_still_checks_scope_and_instance(api, session, path):
    ref = {"id": session.env, "instanceId": session.id}
    with pytest.raises(Error, match="not_found") as denied:
        await api.dispatch(path, ref, ["other"])
    assert denied.value.status == 404
    for body in ({"id": session.env}, {**ref, "instanceId": "previous"}):
        with pytest.raises(Error, match="instance_changed") as stale:
            await api.dispatch(path, body, ["default"])
        assert stale.value.status == 409


async def test_single_selection_uses_one_lookup_and_honors_filters(api):
    lookups = []

    class Indexed(dict):
        def get(self, key):
            lookups.append(key)
            return super().get(key)

        def __iter__(self):
            pytest.fail("single selection scanned unrelated profiles")

        values = items = keys = __iter__

    db = api.driver.store.data
    detail = LIST + "/detail"
    expected = await api.dispatch(detail, {"id": "z"}, ["default"])
    db["profiles"] = Indexed(db["profiles"])
    query = {"ids": ["z"], "name": "Window z", "groupId": "default"}
    assert await api.dispatch(LIST, query, ["default"]) == [expected]
    assert lookups == ["z"]
    duplicate = {**query, "ids": ["z", "z"]}
    assert await api.dispatch(LIST, duplicate, ["default"]) == [expected]
    assert lookups == ["z", "z"]
    assert await api.dispatch(LIST, {**query, "name": "unknown"}, ["default"]) == []
    assert await api.dispatch(LIST, {**query, "groupId": "other"}, "*") == []
    for ident in ("a", "missing"):
        assert await api.dispatch(LIST, {"ids": [ident]}, ["default"]) == []
        with pytest.raises(Error, match="not_found") as absent:
            await api.dispatch(detail, {"id": ident}, ["default"])
        assert absent.value.status == 404
    with pytest.raises(Error, match="invalid_id"):
        await api.dispatch(LIST, {"ids": ["bad id"]}, "*")


async def test_multiple_ids_keep_store_order_and_scope(api):
    query = {"ids": ["a", "z", "a"]}
    all_rows = await api.dispatch(LIST, query, "*")
    assert [p["id"] for p in all_rows] == ["z", "a"]
    assert await api.dispatch(LIST, query, ["default"]) == all_rows[:1]
    assert await api.dispatch(LIST, {}, "*") == all_rows
    assert await api.dispatch(LIST, {"ids": []}, "*") == []


@pytest.fixture
async def windows(api):
    class Active(dict):
        visited = 0

        def values(self):
            for item in super().values():
                self.visited += 1
                yield item

        def get(self, key):
            lookups.append(key)
            return super().get(key)

    lookups = []
    profiles = api.driver.store.data["profiles"]
    for seq, ident in enumerate("bcdef", 3):
        profiles[ident] = validate_profile(
            dict(
                id=ident,
                seq=seq,
                name="Other" if ident == "c" else f"Window {ident}",
                account={"username": "private-fixture"},
            )
        )
    active = api.driver.running = Active()
    for ident, phase in (
        ("z", "running"),
        ("a", "running"),
        ("b", "paused"),
        ("c", "running"),
        ("d", "stopping"),
        ("e", "starting"),
    ):
        s = Session(api.driver, profiles[ident], "resident", "auto", None)
        s.phase = phase
        active[ident] = s
    try:
        yield active, lookups
    finally:
        for s in list(active.values()):
            await s.stop()


async def test_window_list_only_reads_page_instances_without_opened(api, windows):
    active, lookups = windows
    params = {"sort": "desc", "page": 1, "pageSize": 2, "name": "WINDOW"}
    page = await api.dispatch("/browser/list", params, ["default"])
    assert page["total"] == page["totalNum"] == 5
    assert [(p["id"], p["opened"]) for p in page["list"]] == [("d", False), ("b", True)]
    assert "private-fixture" not in repr(page)
    assert active.visited == 0 and lookups == ["d", "b"]
    all_rows = await api.dispatch("/browser/list", {}, ["default"])
    assert [p["id"] for p in all_rows["list"]] == ["z", "b", "c", "d", "e", "f"]
    assert active.visited == 0


@pytest.mark.parametrize(
    "opened,expected", [(True, ["b", "z"]), (False, ["f", "e", "d"])]
)
async def test_window_list_opened_filter_precedes_paging(
    api, windows, opened, expected
):
    params = {"name": "window", "opened": opened, "sort": "desc", "pageSize": 2}
    page = await api.dispatch("/browser/list", params, ["default"])
    assert page["total"] == len(expected)
    assert [p["id"] for p in page["list"]] == expected[:2]
    assert all(p["opened"] is opened for p in page["list"])


async def test_invalid_opened_does_not_scan_sessions(api, windows):
    active, lookups = windows
    for bad in (0, 1, "false", None, []):
        with pytest.raises(Error, match="invalid_request") as wrong:
            await api.dispatch("/browser/list", {"opened": bad}, ["default"])
        assert wrong.value.status == 400
    assert active.visited == 0 and not lookups
