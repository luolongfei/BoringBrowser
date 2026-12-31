# SPDX-License-Identifier: GPL-3.0-only
"""Small, paused cache scans. Never start a browser or scan user data."""

import asyncio
import weakref
from types import SimpleNamespace

import pytest

from boringbrowser import Driver, Error, cache
from boringbrowser.api import API
from boringbrowser.driver import Session

_USAGE = "/v1/environments/cache-usage"


@pytest.fixture
async def fixture(tmp_path, monkeypatch):
    state = SimpleNamespace(
        entered=asyncio.Event(),
        release=asyncio.Event(),
        cancelling=asyncio.Event(),
        cleanup=asyncio.Event(),
        calls=[],
        failure=None,
    )
    state.cleanup.set()

    async def scan(root, targets, extensions, storage):
        state.calls.append((tuple(targets), extensions, storage))
        state.entered.set()
        try:
            await state.release.wait()
        except asyncio.CancelledError:
            state.cancelling.set()
            await state.cleanup.wait()
            raise
        if state.failure:
            raise state.failure
        result = {"bytes": 42}
        if storage:
            result["storage"] = {"freeBytes": 456, "totalBytes": 789}
        return result

    monkeypatch.setattr(cache, "usage", scan)
    async with Driver(tmp_path, idle_seconds=60) as driver:
        state.driver = driver
        state.api = API(driver, None)
        state.a = driver.configure()
        driver.store.data["groups"]["other"] = "Other"
        state.b = driver.configure(groupId="other")
        try:
            yield state
        finally:
            state.release.set()
            state.cleanup.set()


async def pair(f, **options):
    tasks = []
    for _ in range(2):
        tasks.append(asyncio.create_task(f.driver.cache_usage(f.a, **options)))
        await asyncio.sleep(0)
    await asyncio.wait_for(f.entered.wait(), 2)
    assert not any(t.done() for t in tasks)
    return tasks


def released(f):
    assert f.driver._cache_measuring is None
    assert f.driver.store._cache_watch is None
    assert not f.driver._opening and f.driver.pw is None


async def test_identical_requests_share_one_scan_and_not_its_result(fixture):
    f = fixture
    one, two = await pair(f, include_storage=True)
    assert f.calls == [((f.a,), False, True)]
    f.release.set()
    first, second = await asyncio.gather(one, two)
    first["storage"]["freeBytes"] = 0
    first["bytes"] = 0
    assert second["bytes"] == 42
    assert second["storage"]["freeBytes"] == 456
    released(f)
    assert await f.driver.cache_usage(f.a, include_storage=True) == second
    assert len(f.calls) == 2


async def test_order_options_and_scope_gate_each_join(fixture):
    f = fixture
    body = {"ids": [f.a, f.b]}
    initial = asyncio.create_task(f.api.dispatch(_USAGE, body, "*"))
    await asyncio.wait_for(f.entered.wait(), 2)
    with pytest.raises(Error, match="^not_found$"):
        await f.api.dispatch(_USAGE, body, ["default"])
    with pytest.raises(Error, match="^profile_changed$"):
        await f.api.dispatch(
            _USAGE, {**body, "revisions": {f.a: "old", f.b: "old"}}, "*", True
        )
    for request in (
        {"ids": [f.b, f.a]},
        {"ids": [f.a]},
        {**body, "includeExtensionCache": True},
        {**body, "includeStorage": True},
    ):
        with pytest.raises(Error, match="^cache_usage_busy$"):
            await f.api.dispatch(_USAGE, request, "*", True)
    joined = asyncio.create_task(f.api.dispatch(_USAGE, body, ["default", "other"]))
    await asyncio.sleep(0)
    assert not joined.done()
    f.release.set()
    assert await asyncio.gather(initial, joined) == [{"bytes": 42}] * 2
    assert f.calls == [((f.a, f.b), False, False)]
    released(f)


@pytest.mark.parametrize("cancelled", [0, 1])
async def test_a_reader_cannot_cancel_someone_elses_scan(fixture, cancelled):
    f = fixture
    pair_tasks = await pair(f)
    abandoned = pair_tasks[cancelled]
    abandoned.cancel()
    with pytest.raises(asyncio.CancelledError):
        await abandoned
    assert not f.cancelling.is_set()
    f.release.set()
    assert await pair_tasks[1 - cancelled] == {"bytes": 42}
    assert len(f.calls) == 1
    released(f)


async def test_last_cancellation_joins_worker_before_unlocking(fixture):
    f = fixture
    f.cleanup.clear()
    first, last = await pair(f)
    first.cancel()
    last.cancel()
    await asyncio.wait_for(f.cancelling.wait(), 2)
    first.cancel()
    last.cancel()
    await asyncio.sleep(0)
    with pytest.raises(Error, match="^cache_usage_busy$"):
        await f.driver.cache_usage(f.a)
    f.cleanup.set()
    results = await asyncio.gather(first, last, return_exceptions=True)
    assert all(isinstance(e, asyncio.CancelledError) for e in results)
    assert len(f.calls) == 1
    released(f)
    f.release.set()
    assert await f.driver.cache_usage(f.a) == {"bytes": 42}
    assert len(f.calls) == 2


async def test_scan_errors_are_isolated_and_retryable(fixture):
    f = fixture
    f.failure = Error("cache_directory_unavailable", 409)
    tasks = await pair(f)
    f.release.set()
    one, two = await asyncio.gather(*tasks, return_exceptions=True)
    assert one is not two and one.code == two.code == f.failure.code
    assert one.status == two.status == 409
    released(f)
    f.failure = None
    assert await f.driver.cache_usage(f.a) == {"bytes": 42}
    assert len(f.calls) == 2


async def test_other_profile_changes_preserve_scan_and_uncommitted_edits_roll_back(
    fixture, monkeypatch
):
    f = fixture
    one = asyncio.create_task(f.driver.cache_usage(f.a))
    await asyncio.wait_for(f.entered.wait(), 2)
    f.driver.configure(f.b, name="Updated elsewhere")

    def fail():
        raise OSError("synthetic")

    with monkeypatch.context() as change:
        change.setattr(f.driver.store, "_encode", fail)
        with pytest.raises(OSError):
            f.driver.configure(f.a, name="Not saved")

    two = asyncio.create_task(f.driver.cache_usage(f.a))
    await asyncio.sleep(0)
    f.release.set()
    assert await asyncio.gather(one, two) == [{"bytes": 42}] * 2
    assert len(f.calls) == 1
    released(f)


async def test_changed_targets_release_old_records_and_reject_stale_reads(fixture):
    class Record(dict):
        pass

    f = fixture
    profiles = f.driver.store.data["profiles"]
    profiles[f.a] = Record(profiles[f.a])
    old = weakref.ref(profiles[f.a])
    pending = asyncio.create_task(f.api.dispatch(_USAGE, {"ids": [f.a]}, ["default"]))
    await asyncio.wait_for(f.entered.wait(), 2)
    joined = asyncio.create_task(f.driver.cache_usage(f.a))
    await asyncio.sleep(0)
    f.driver.configure(f.a, groupId="other")
    assert old() is None
    with pytest.raises(Error, match="^not_found$"):
        await f.api.dispatch(_USAGE, {"ids": [f.a]}, ["default"])
    # Returning to the original values cannot revive an invalidated scan.
    f.driver.configure(f.a, groupId="default")
    with pytest.raises(Error, match="^profile_changed$"):
        await f.driver.cache_usage(f.a)
    f.release.set()
    results = await asyncio.gather(pending, joined, return_exceptions=True)
    assert [e.code for e in results] == ["profile_changed"] * 2
    released(f)


async def test_driver_shutdown_joins_the_single_worker_and_invalidates_readers(fixture):
    f = fixture
    tasks = await pair(f)
    closing = asyncio.create_task(f.driver.close())
    await asyncio.sleep(0)
    assert not closing.done()
    f.release.set()
    results = await asyncio.gather(*tasks, return_exceptions=True)
    assert [e.code for e in results] == ["driver_closed"] * 2
    await closing
    assert len(f.calls) == 1
    released(f)


@pytest.mark.parametrize("operation", ["clear", "launch", "running"])
async def test_cache_writers_revoke_only_overlapping_reads(
    fixture, monkeypatch, operation
):
    f = fixture

    async def fake(*args):
        pass

    monkeypatch.setattr(f.driver, "_ensure_runtime", fake)
    monkeypatch.setattr(Session, "_open", fake)
    monkeypatch.setattr(cache, "discard", fake)
    pending = await pair(f)
    await f.driver.clear_cache(f.b)
    await (await f.driver.launch(f.b)).stop()
    assert f.driver.store._cache_unchanged()
    code = "environment_busy" if operation == "running" else "profile_changed"
    if operation == "clear":
        await f.driver.clear_cache(f.b, f.a)
    else:
        session = await f.driver.launch(f.a)
        if operation == "launch":
            await session.stop()
    with pytest.raises(Error, match=f"^{code}$"):
        await f.driver.cache_usage(f.a)
    f.release.set()
    results = await asyncio.gather(*pending, return_exceptions=True)
    assert [e.code for e in results] == [code] * 2
    assert len(f.calls) == 1
    released(f)


async def test_in_place_group_change_cannot_be_undone_to_restore_access(fixture):
    f = fixture
    pending = await pair(f)
    store = f.driver.store
    for group in ("other", "default"):
        store.data["profiles"][f.a]["groupId"] = group
        store.save()
    f.release.set()
    results = await asyncio.gather(*pending, return_exceptions=True)
    assert [e.code for e in results] == ["profile_changed"] * 2
    released(f)
