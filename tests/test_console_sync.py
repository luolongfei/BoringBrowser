# SPDX-License-Identifier: GPL-3.0-only
"""Admin polling must skip unchanged profiles and still observe live sessions."""

import json
import re

import pytest

from boringbrowser import Driver, Error, Session, settings
from boringbrowser.api import API
from boringbrowser.startup import store_private

SYNC = "/v1/console/sync"


@pytest.fixture
async def api(tmp_path):
    driver = Driver(tmp_path)
    try:
        yield API(driver, None)
    finally:
        await driver.close()


async def snapshot(api, previous=None):
    body = {"revision": previous["revision"]} if previous else {}
    result = await api.dispatch(SYNC, body, "*", True)
    assert set(result) == {
        "revision",
        "profilesRevision",
        "catalogRevision",
        "groups",
        "environments",
    }
    assert re.fullmatch("[0-9a-f]{64}", result["profilesRevision"])
    assert re.fullmatch("[0-9a-f]{64}", result["catalogRevision"])
    assert re.fullmatch("[0-9a-f]{64}", result["revision"])
    assert result["revision"] != body.get("revision")
    for key in ("groups", "environments"):
        assert result[key] == await api.dispatch(f"/v1/{key}", {}, "*", True)
    current = {"revision": result["revision"]}
    assert await api.dispatch(SYNC, current, "*", True) == current
    return result


@pytest.mark.parametrize(
    "scope,admin", [("*", False), (["default"], False), (["default"], True)]
)
async def test_only_unrestricted_admin_may_sync(api, scope, admin):
    token = (await snapshot(api))["revision"]
    for body in ({}, {"revision": token}):
        with pytest.raises(Error) as denied:
            await api.dispatch(SYNC, body, scope, admin)
        assert denied.value.status == 403


@pytest.mark.parametrize(
    "body",
    [
        {"profilesRevision": "a" * 64},
        {"revision": "a" * 64, "profilesRevision": None},
        {"revision": "a" * 64, "profilesRevision": "f" * 63},
        {"revision": None},
        {"revision": ["a" * 64]},
        {"revision": "0" * 63},
        {"revision": "F" * 64},
        {"revision": "z" * 64},
        {"revision": "a" * 64, "name": "extra"},
    ],
)
async def test_reject_invalid_sync_requests(api, body):
    with pytest.raises(Error) as invalid:
        await api.dispatch(SYNC, body, "*", True)
    assert invalid.value.status == 400


async def test_matching_revision_never_enumerates_profiles(api, monkeypatch):
    class NoScan(dict):
        def __iter__(self):
            pytest.fail("Unchanged console poll iterated the profile database")

        keys = items = values = __iter__

    api.driver.configure()
    state = await snapshot(api)
    body = {"revision": state["revision"]}
    db = api.driver.store.data
    monkeypatch.setitem(db, "profiles", NoScan(db["profiles"]))
    assert await api.dispatch(SYNC, body, "*", True) == body


async def test_secrets_stay_hidden_and_edits_invalidate_poll(api):
    state = await snapshot(api)
    account = {
        "username": "synthetic-user",
        "password": "synthetic-account",
        "totpSecret": "synthetic-totp",
    }
    proxy = {
        "server": "http://proxy.test:8080",
        "username": "synthetic-proxy",
        "password": "synthetic-pass",
    }
    cookies = [
        {
            "name": "fixture",
            "value": "synthetic-cookie",
            "domain": "example.test",
            "path": "/",
        }
    ]
    ident = api.driver.configure(account=account, proxy=proxy, startupCookies=cookies)
    state = await snapshot(api, state)
    (env,) = state["environments"]
    assert (
        env["hasAccount"]
        and env["pendingCookieCount"] == 1
        and env["proxy"]["authenticated"]
    )
    assert "synthetic-" not in json.dumps(state)

    # A hidden edit still invalidates optimistic concurrency tokens in open forms.
    await api.dispatch(
        "/v1/environments/edit",
        {"id": ident, "account": {**account, "password": "synthetic-change"}},
        "*",
        True,
    )
    state = await snapshot(api, state)
    assert state["environments"][0]["revision"] != env["revision"]
    assert "synthetic-" not in json.dumps(state)
    store_private(api.driver.store, ident, "startupCookies", [])
    state = await snapshot(api, state)
    assert state["environments"][0]["pendingCookieCount"] == 0
    await api.dispatch("/v1/environments/delete", {"id": ident}, "*")
    assert not (await snapshot(api, state))["environments"]


async def test_group_and_tag_renames_refresh_visible_names(api):
    tag = await api.dispatch(
        "/browserTag/create", {"tagName": "before", "tagColor": "#009900"}, "*"
    )
    api.driver.configure(tags=[tag["id"]])
    state = await snapshot(api)
    await api.dispatch("/browserTag/update", {"id": tag["id"], "tagName": "after"}, "*")
    state = await snapshot(api, state)
    assert state["environments"][0]["tagNames"] == ["after"]
    await api.dispatch("/group/edit", {"id": "default", "groupName": "renamed"}, "*")
    state = await snapshot(api, state)
    assert (
        state["environments"][0]["groupName"]
        == state["groups"][0]["groupName"]
        == "renamed"
    )


async def test_live_changes_and_api_restart_invalidate_old_revision(api):
    driver = api.driver
    ident = driver.configure(mode="resident")
    state = await snapshot(api)
    profile = driver.store.data["profiles"][ident]
    session = Session(driver, profile, "resident", "auto", None)
    driver.running[ident] = session
    for phase in ("starting", "running", "paused"):
        session.phase = phase
        state = await snapshot(api, state)
        assert state["environments"][0]["instance"]["state"] == phase
    session.contexts["test-context"] = object()
    state = await snapshot(api, state)
    assert state["environments"][0]["instance"]["contexts"] == ["test-context"]
    restarted = API(driver, None)
    state = await snapshot(restarted, state)
    assert state["environments"][0]["instance"]["instanceId"] == session.id
    await session.stop()
    assert (await snapshot(restarted, state))["environments"][0]["instance"] is None


async def test_failed_write_keeps_revision_and_previous_data(api, monkeypatch):
    ident = api.driver.configure(name="original")
    state = await snapshot(api)

    def fail(*args):
        raise OSError("simulated write failure")

    monkeypatch.setattr(settings, "atomic", fail)
    with pytest.raises(OSError, match="simulated"):
        await api.dispatch(
            "/v1/environments/edit", {"id": ident, "name": "rejected"}, "*"
        )
    assert await snapshot(api) == state


def incremental(state):
    return {k: state[k] for k in ("revision", "profilesRevision")}


async def test_session_updates_never_enumerate_saved_profiles(api, monkeypatch):
    class NoScan(dict):
        def __iter__(self):
            pytest.fail("A live update scanned saved profiles")

        keys = items = values = __iter__

    driver = api.driver
    ident = driver.configure(
        mode="resident",
        account={"username": "synthetic-secret"},
        proxy={
            "server": "http://proxy.test:8080",
            "username": "synthetic-secret",
            "password": "synthetic-secret",
        },
    )
    driver.configure(name="unrelated profile")
    db = driver.store.data
    body = incremental(await snapshot(api))
    monkeypatch.setitem(db, "profiles", NoScan(db["profiles"]))
    session = Session(driver, db["profiles"][ident], "resident", "auto", None)
    driver.running[ident] = session

    async def read(expected):
        update = await api.dispatch(SYNC, body, "*", True)
        assert set(update) == {"revision", "instances"}
        assert update["instances"] == expected
        assert "synthetic-secret" not in json.dumps(update)
        assert body["revision"] != update["revision"]
        body["revision"] = update["revision"]
        assert await api.dispatch(SYNC, body, "*", True) == {
            "revision": update["revision"]
        }

    try:
        for phase in ("starting", "running", "paused", "running"):
            session.phase = phase
            await read([session.info()])
        session.contexts["synthetic-context"] = object()
        await read([session.info()])
        del session.contexts["synthetic-context"]
        await read([session.info()])
    finally:
        await session.stop()
    await read([])


async def test_live_sync_resets_after_hidden_edits_or_restart(api):
    driver = api.driver
    ident = driver.configure(name="before")
    previous = incremental(await snapshot(api))
    await api.dispatch(
        "/v1/environments/edit",
        {"id": ident, "account": {"username": "synthetic-hidden"}},
        "*",
        True,
    )
    current = await api.dispatch(SYNC, previous, "*", True)
    assert current["environments"][0]["hasAccount"]
    assert "synthetic-hidden" not in json.dumps(current)
    assert current["profilesRevision"] != previous["profilesRevision"]
    # A mismatched pair must repair the client's base even when live state matches.
    mixed = {**previous, "revision": current["revision"]}
    assert await api.dispatch(SYNC, mixed, "*", True) == current
    restarted = await API(driver, None).dispatch(SYNC, incremental(current), "*", True)
    assert restarted["profilesRevision"] != current["profilesRevision"]
    assert restarted["environments"][0]["name"] == "before"
    for scope, admin in (("*", False), (["default"], True)):
        with pytest.raises(Error) as denied:
            await api.dispatch(SYNC, incremental(current), scope, admin)
        assert denied.value.status == 403


async def test_unsaved_driver_sessions_stay_out_of_both_snapshots(api):
    driver = api.driver
    ident = driver.configure()
    saved = driver.store.data["profiles"][ident]
    base = await snapshot(api)

    class Probe:
        def info(self):
            pytest.fail("Console exposed an unsaved connection probe")

    driver.running["unsaved"] = Probe()
    try:
        assert await api.dispatch(SYNC, {}, "*", True) == base
        body = incremental(base)
        assert await api.dispatch(SYNC, body, "*", True) == {
            "revision": base["revision"]
        }
        session = Session(driver, saved, "temporary", "auto", None)
        driver.running[ident] = session
        try:
            live = await api.dispatch(SYNC, body, "*", True)
            assert live["instances"] == [session.info()]
            legacy = await api.dispatch(SYNC, {"revision": body["revision"]}, "*", True)
            assert legacy["environments"][0]["instance"] == session.info()
        finally:
            await session.stop()
    finally:
        del driver.running["unsaved"]
