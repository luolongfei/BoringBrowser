# SPDX-License-Identifier: GPL-3.0-only
"""A console save may reach the driver even when its response is lost."""

import asyncio
from copy import deepcopy

import pytest

from boringbrowser import Driver, Error
from boringbrowser.api import API

CREATE = "/v1/environments/create"
EDITOR = "/v1/editor"


@pytest.fixture
async def api(tmp_path):
    driver = Driver(tmp_path, idle_seconds=60)
    try:
        yield API(driver, None)
    finally:
        await driver.close()


async def issue(api):
    data = await api.dispatch(EDITOR, {"newProfile": True}, "*", True)
    return {"name": "fixture", "createToken": data["createToken"]}


async def test_repeated_save_returns_original_receipt_without_storing_user_input(api):
    assert "createToken" not in await api.dispatch(EDITOR, {}, "*", True)
    payload = await issue(api)
    payload["account"] = {"username": "fixture-name", "password": "fixture-only"}
    snapshot = deepcopy(payload)
    saved, replay = await asyncio.gather(
        api.dispatch(CREATE, payload, "*", True),
        api.dispatch(CREATE, dict(reversed(list(payload.items()))), "*", True),
    )
    assert saved == replay and "createToken" not in saved and saved["hasAccount"]
    assert api.driver.store.data["seq"] == 1
    assert "fixture-only" not in repr(api._creates)
    assert "createToken" not in repr(api.driver.store.data)
    assert payload == snapshot
    changed = deepcopy(payload)
    changed["account"]["password"] = "changed"
    with pytest.raises(Error, match="create_conflict"):
        await api.dispatch(CREATE, changed, "*", True)
    assert (await api.dispatch(CREATE, await issue(api), "*", True))["seq"] == 2


@pytest.mark.parametrize("change", ["modified", "deleted", "restarted", "evicted"])
async def test_stale_receipt_never_recreates_an_environment(api, change):
    payload = await issue(api)
    env = await api.dispatch(CREATE, payload, "*", True)
    if change == "modified":
        await api.dispatch(
            "/v1/environments/edit", {"id": env["id"], "name": "other"}, "*"
        )
    elif change == "deleted":
        await api.dispatch("/v1/environments/delete", {"id": env["id"]}, "*")
    elif change == "evicted":
        for _ in range(256):
            api._new_create_token()
        assert len(api._creates) == 256
    else:
        api = API(api.driver, None)
    with pytest.raises(Error, match="create_conflict"):
        await api.dispatch(CREATE, payload, "*", True)
    assert api.driver.store.data["seq"] == 1


async def test_receipts_are_admin_only_and_never_claim_failed_writes(api, monkeypatch):
    payload = await issue(api)
    for scope, admin in (("*", False), (["default"], True)):
        for route, data in ((EDITOR, {"newProfile": True}), (CREATE, payload)):
            with pytest.raises(Error, match="forbidden"):
                await api.dispatch(route, data, scope, admin)
    with pytest.raises(Error, match="create_conflict"):
        await api.dispatch(CREATE, {**payload, "createToken": None}, "*", True)
    with monkeypatch.context() as m:

        def fail():
            raise OSError

        m.setattr(api.driver.store, "save", fail)
        with pytest.raises(OSError):
            await api.dispatch(CREATE, payload, "*", True)
    assert (await api.dispatch(CREATE, payload, "*", True))["seq"] == 1
