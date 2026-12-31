# SPDX-License-Identifier: GPL-3.0-only
"""Limit simultaneous cold starts independently of retained browsers."""

import asyncio
import time
from contextlib import asynccontextmanager
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from boringbrowser import Driver, Error, Session
from boringbrowser import driver as driver_module
from boringbrowser.api import API
from boringbrowser.server import handle


@pytest.fixture(autouse=True)
def no_processes(monkeypatch):
    async def ready(_):
        pass

    async def opened(session, *_):
        session.phase = "running"

    monkeypatch.delenv("BB_MAX_INSTANCES", raising=False)
    monkeypatch.delenv("BB_MAX_STARTING", raising=False)
    monkeypatch.setattr(Driver, "_ensure_runtime", ready)
    monkeypatch.setattr(Session, "_open", opened)


async def until(condition):
    async with asyncio.timeout(3):
        while not condition():
            await asyncio.sleep(0)


@asynccontextmanager
async def cold_start(driver, env=None):
    entered, release = asyncio.Event(), asyncio.Event()

    async def hold():
        entered.set()
        await release.wait()

    with patch.object(driver, "_ensure_runtime", hold):
        task = asyncio.create_task(driver.launch(env))
        try:
            async with asyncio.timeout(4):
                await entered.wait()
                yield task, release
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)


async def test_full_start_queue_does_not_block_stopping_another_profile(tmp_path):
    async with Driver(
        tmp_path, max_instances=2, max_starting=1, idle_seconds=60
    ) as driver:
        owner = API(driver, None)
        first = driver.configure(mode="resident")
        other = driver.configure(mode="persistent")
        active = await driver.launch(first)
        async with cold_start(driver, other) as (pending, release):
            assert driver._starting == 1 and len(driver.running) == 2
            closing = asyncio.create_task(
                owner.dispatch(
                    "/browser/close/byseqs", {"seqs": [active.profile["seq"]]}, "*"
                )
            )
            try:
                done, _ = await asyncio.wait({closing}, timeout=2)
                assert done and closing.result() == {"closed": 1}
                assert active.closed.is_set() and not pending.done()
                assert driver._starting == 1 and first not in driver.running
            finally:
                release.set()
                await asyncio.gather(closing, return_exceptions=True)
        assert driver.running == {other: pending.result()}


def test_invalid_starting_limit_precedes_store_creation(tmp_path, monkeypatch):
    for bad in (0, -1, False, 1.5, "2"):
        with pytest.raises(Error, match="invalid_max_starting"):
            Driver(tmp_path, max_starting=bad)
    monkeypatch.setenv("BB_MAX_STARTING", "bad")
    with pytest.raises(Error, match="invalid_max_starting"):
        Driver(tmp_path)
    assert not list(tmp_path.iterdir())


async def test_reservation_precedes_runtime_and_ends_before_resident(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("BB_MAX_STARTING", "1")
    async with Driver(tmp_path, idle_seconds=1) as driver:
        a = driver.configure(mode="resident")
        b = driver.configure(
            mode="persistent",
            startup={"waitMs": 2000, "clearHistory": True},
            startupCookies=[{"cookie": "stage=test", "hostname": "127.0.0.1"}],
        )
        original = deepcopy(driver.store.data)
        async with cold_start(driver, a) as (first, release):
            assert driver._starting == 1 and not driver._opening
            body, status = await handle(
                API(driver, None), "/v1/start", {"id": b, "wait_ms": 0}, "*", False
            )
            assert status == 429 and body["code"] == "startup_limit"
            waiting = asyncio.create_task(driver.launch(b))
            await until(lambda: driver._waiters == 1)
            assert list(driver.running) == [a]
            assert driver.store.data == original
            assert not (tmp_path / "profiles" / b).exists()
            driver.configure(b, name="Changed")
            release.set()
            resident = await first
            with pytest.raises(Error, match="environment_changed"):
                await waiting
        await resident.finish()
        assert driver.running[a] is resident
        assert not driver._starting and not driver._waiters
        assert not (tmp_path / "profiles" / b).exists()
        assert driver.store.data["profiles"][b]["startupCookies"]
        async with await driver.launch(b, wait_ms=0):
            assert len(driver.running) == 2 and not driver._starting


async def test_two_slots_and_cancel_during_runtime_start(tmp_path, monkeypatch):
    monkeypatch.setenv("BB_MAX_STARTING", "1")
    async with Driver(tmp_path, max_starting=2) as driver:
        async with cold_start(driver) as (first, release), asyncio.TaskGroup() as group:
            for _ in range(2):
                group.create_task(driver.launch(wait_ms=3000))
            await until(lambda: driver._waiters == 1)
            assert driver._starting == len(driver.running) == 2
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            await until(lambda: not driver._waiters)
            assert driver._starting == len(driver.running) == 2
            release.set()
        assert not driver._starting and len(driver.running) == 2


async def test_one_deadline_across_profile_and_starting_limits(tmp_path, monkeypatch):
    # Advance only the admission clock, keeping the real event loop timeout.
    now = 10.0
    clock = SimpleNamespace(monotonic=lambda: now, time=time.time)
    monkeypatch.setattr(driver_module, "time", clock)
    async with Driver(tmp_path, max_instances=2, max_starting=1) as driver:
        a = driver.configure(mode="resident", startup={"waitMs": 2000})
        old = await driver.launch(a)
        async with cold_start(driver) as (first, release):
            with pytest.raises(Error, match="environment_busy") as conflict:
                await driver.launch(a, wait_ms=0)
            assert conflict.value.status == 409
            with pytest.raises(Error, match="instance_limit") as full:
                await driver.launch()
            assert full.value.status == 429
            waiting = asyncio.create_task(driver.launch(a))
            await until(lambda: driver._waiters == 1)
            now += 1.5
            await old.stop()
            await until(lambda: driver._waiters == 1 and not driver._capacity.is_set())
            now += 1.0
            release.set()
            await first
            with pytest.raises(Error, match="wait_timeout") as timeout:
                await waiting
            assert timeout.value.status == 408
        assert a not in driver.running and not driver._starting and not driver._waiters


async def test_rollback_holds_starting_slot_until_cleanup(tmp_path, monkeypatch):
    cleaning, release = asyncio.Event(), asyncio.Event()

    async def cleanup():
        cleaning.set()
        await release.wait()

    async def fail_once(session, *_):
        if not cleaning.is_set():
            session.stack.push_async_callback(cleanup)
            raise RuntimeError("failed startup")
        session.phase = "running"

    monkeypatch.setattr(Session, "_open", fail_once)
    async with Driver(tmp_path, max_starting=1) as driver:
        env = driver.configure(mode="temporary")
        first = asyncio.create_task(driver.launch(env))
        try:
            await until(cleaning.is_set)
            waiting = asyncio.create_task(driver.launch(wait_ms=2000))
            await until(lambda: driver._waiters == 1)
            assert driver._starting == 1 and len(driver.running) == 1
            assert len(list(tmp_path.glob("bb-*"))) == 1
        finally:
            release.set()
        with pytest.raises(RuntimeError, match="failed startup"):
            await first
        async with await waiting:
            assert len(list(tmp_path.glob("bb-*"))) == 1
            assert not driver._starting and not driver._waiters
        async with await driver.launch(env):
            assert env in driver.running
    assert not list(tmp_path.glob("bb-*"))


async def test_cancel_and_close_wake_startup_waiters(tmp_path):
    async with Driver(tmp_path, max_starting=1) as driver:
        async with cold_start(driver) as (_, release):
            cancelled, waiting = [
                asyncio.create_task(driver.launch(wait_ms=10000)) for _ in range(2)
            ]
            await until(lambda: driver._waiters == 2)
            cancelled.cancel()
            with pytest.raises(asyncio.CancelledError):
                await cancelled
            assert driver._waiters == 1
            closing = asyncio.create_task(driver.close())
            with pytest.raises(Error, match="driver_not_started"):
                await waiting
            release.set()
            await closing
        assert not driver._starting and not driver._waiters and not driver.running
