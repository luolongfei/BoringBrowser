# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic stopped profiles. No browser or real cookie store is required."""

import asyncio
import weakref

import pytest

from boringbrowser import Driver, Error, cache, profile_files
from boringbrowser.api import API
from boringbrowser.server import handle

CLEAR = "/browser/cookies/clear"
ITEM = {"name": "fixture", "value": "test", "domain": "site.test", "path": "/"}


@pytest.fixture
async def api(tmp_path):
    async with Driver(tmp_path, idle_seconds=60) as driver:
        yield API(driver, None)
        assert driver.pw is None


def database(root, ident):
    path = root / "profiles" / ident / "Default" / "Cookies"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"original")
    return path


@pytest.mark.parametrize("kind", ["queue", "files", "noop", "rejected"])
async def test_only_committed_changes_invalidate_cache_estimates(
    kind, api, tmp_path, monkeypatch
):
    ready, finish = asyncio.Event(), asyncio.Event()

    async def scan(*args):
        ready.set()
        await finish.wait()
        return {"bytes": 9}

    monkeypatch.setattr(cache, "usage", scan)
    driver = api.driver
    queued = kind in ("queue", "rejected")
    ident = driver.configure(startupCookies=[ITEM] if queued else [])
    profile = driver.store.data["profiles"][ident]
    reviewed = {"ids": [ident], "revisions": {ident: api._revision(profile)}}
    if kind in ("files", "rejected"):
        database(tmp_path, ident)
    pending = asyncio.create_task(
        api.dispatch("/v1/environments/cache-usage", reviewed, "*", True)
    )
    await asyncio.wait_for(ready.wait(), timeout=2)
    try:
        if kind == "rejected":

            def failed_save():
                raise OSError(str(tmp_path))

            monkeypatch.setattr(driver.store, "save", failed_save)
            body, status = await handle(api, CLEAR, {"id": ident}, "*", False)
            assert body["code"] == "operation_failed" and status == 502
            assert str(tmp_path) not in repr(body)
            assert profile["startupCookies"] == [ITEM]
        else:
            assert await api.dispatch(CLEAR, {"id": ident}, "*") == {}
    finally:
        finish.set()
    if kind in ("queue", "files"):
        with pytest.raises(Error, match="^profile_changed$"):
            await pending
    else:
        assert await pending == {"bytes": 9}
    assert driver.store._cache_watch is None and driver._cache_measuring is None


@pytest.mark.parametrize("delete", [False, True])
@pytest.mark.parametrize("conflict", ["occupied", "replaced"])
async def test_incomplete_rollback_does_not_mix_files_or_hide_a_failure(
    api, tmp_path, monkeypatch, delete, conflict
):
    driver = api.driver
    ident = driver.configure(startupCookies=[ITEM])
    cookie = database(tmp_path, ident)
    if delete:
        second = driver.configure()
        survivor = database(tmp_path, second)
        original = cookie.parent.parent
        operation, params = "/browser/delete/ids", {"ids": [ident, second]}
        prefix = "bb-delete-"
    else:
        survivor = cookie.with_name("Cookies-wal")
        survivor.write_bytes(b"original")
        original = cookie
        operation, params = CLEAR, {"browserId": ident}
        prefix = "bb-cookies-"

    def fail():
        first = next(tmp_path.glob(prefix + "*")) / "0"
        if conflict == "replaced":
            first.rename(first.parent / "retained")
            destination = first
        else:
            destination = original
        if delete:
            destination.mkdir()
            destination /= "changed"
        destination.write_bytes(b"new")
        raise OSError(str(tmp_path))

    monkeypatch.setattr(driver.store, "save", fail)
    body, status = await handle(api, operation, params, ["default"], False)
    assert status == 200 and body["code"] == "cache_cleanup_failed"
    assert str(tmp_path) not in repr(body)
    assert driver.store.data["profiles"][ident]["startupCookies"] == [ITEM]
    assert survivor.read_bytes() == b"original"
    stage = next(tmp_path.glob(prefix + "*"))
    if conflict == "replaced":
        assert not original.exists()
        retained, replacement = stage / "retained", stage / "0"
    else:
        retained, replacement = stage / "0", original
    if delete:
        retained /= "Default/Cookies"
        replacement /= "changed"
    assert retained.read_bytes() == b"original"
    assert replacement.read_bytes() == b"new"


async def test_cancelled_cleanup_releases_old_profile_and_joins_the_worker(
    api, tmp_path, monkeypatch
):
    class Record(dict):
        pass

    driver = api.driver
    ident = driver.configure(startupCookies=[ITEM])
    database(tmp_path, ident)
    profiles = driver.store.data["profiles"]
    profiles[ident] = Record(profiles[ident])
    old = weakref.ref(profiles[ident])
    ready, finish = asyncio.Event(), asyncio.Event()
    submit = asyncio.to_thread

    async def hold(operation, *args):
        ready.set()
        await finish.wait()
        return await submit(operation, *args)

    monkeypatch.setattr(profile_files.asyncio, "to_thread", hold)
    request = asyncio.create_task(api.dispatch(CLEAR, {"id": ident}, ["default"]))
    await asyncio.wait_for(ready.wait(), timeout=2)
    try:
        driver.configure(ident, name="Replacement")
        assert old() is None
        for _ in range(2):
            request.cancel()
            await asyncio.sleep(0)
            assert not request.done()
    finally:
        finish.set()
        await asyncio.gather(request, return_exceptions=True)
    assert request.cancelled()
    assert not list(tmp_path.glob("bb-cookies-*"))
