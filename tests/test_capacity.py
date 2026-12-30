# SPDX-License-Identifier: GPL-3.0-only
"""Reservations include startup, teardown and retained resident instances."""

import asyncio

import pytest

from boringbrowser import Driver, Error, Session
from boringbrowser.api import API
from boringbrowser.server import handle


@pytest.fixture
def stub_processes(monkeypatch):
    async def ready(*_):
        pass

    async def opened(self, *_):
        self.phase = "running"

    monkeypatch.setattr(Driver, "_ensure_runtime", ready)
    monkeypatch.setattr(Session, "_open", opened)


async def queued(driver, n=1):
    async with asyncio.timeout(3):
        while driver._waiters != n:
            await asyncio.sleep(0)


@pytest.mark.parametrize("value", [0, -1, False, 1.5, "2"])
def test_validation_before_allocating_a_profile(tmp_path, value):
    with pytest.raises(Error, match="invalid_max_instances"):
        Driver(tmp_path, max_instances=value)
    assert not list(tmp_path.iterdir())


async def test_capacity_env_and_same_profile_conflicts(
    tmp_path, stub_processes, monkeypatch
):
    monkeypatch.setenv("BB_MAX_INSTANCES", "bad")
    with pytest.raises(Error, match="invalid_max_instances"):
        Driver(tmp_path)
    monkeypatch.setenv("BB_MAX_INSTANCES", "1")
    async with Driver(tmp_path, idle_seconds=3) as driver:
        a, b = driver.configure(mode="resident"), driver.configure()
        session = await driver.launch(a)
        await session.finish()
        with pytest.raises(Error, match="environment_busy"):
            await driver.launch(a)
        body, status = await handle(
            API(driver, None), "/v1/start", {"id": b}, "*", False
        )
        assert status == 429 and body["code"] == "instance_limit"
        with pytest.raises(Error, match="wait_timeout"):
            await driver.launch(b, wait_ms=10)
        waiting = asyncio.create_task(driver.launch(b, wait_ms=2000))
        await queued(driver)
        driver.configure(b, name="Changed")
        await session.stop()
        with pytest.raises(Error, match="environment_changed"):
            await waiting
        assert not driver.running and not driver._waiters


async def test_no_slot_or_directory_leaked_under_contention(tmp_path, stub_processes):
    async with Driver(tmp_path, idle_seconds=1, max_instances=2) as driver:
        peak = 0

        async def task():
            nonlocal peak
            async with await driver.launch(wait_ms=2000) as session:
                peak = max(peak, len(driver.running))
                assert len(list(tmp_path.glob("bb-*"))) <= 2
                await asyncio.sleep(0.002)
                return session.id

        results = await asyncio.gather(*(task() for _ in range(16)))
        assert len(set(results)) == 16
        assert peak == 2 and not driver._waiters and not driver.running
        assert not list(tmp_path.glob("bb-*"))


async def test_close_and_cancel_while_full(tmp_path, stub_processes):
    async with Driver(tmp_path, idle_seconds=5, max_instances=1) as driver:
        await driver.launch()
        cancelled, closing = [
            asyncio.create_task(driver.launch(wait_ms=10000)) for _ in range(2)
        ]
        await queued(driver, 2)
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        await driver.close()
        with pytest.raises(Error, match="driver_not_started"):
            await asyncio.wait_for(closing, 1)
        assert not driver._waiters and not driver.running


async def test_stopping_waits_for_the_last_resource(tmp_path, stub_processes):
    async with Driver(tmp_path, idle_seconds=1, max_instances=1) as driver:
        active = await driver.launch()
        release = asyncio.Event()
        active.stack.push_async_callback(release.wait)
        stopping = asyncio.create_task(active.stop())
        waiting = asyncio.create_task(driver.launch(wait_ms=3000))
        try:
            await queued(driver)
            assert active.stopping and not waiting.done()
        finally:
            release.set()
        await stopping
        assert (await waiting).id != active.id
