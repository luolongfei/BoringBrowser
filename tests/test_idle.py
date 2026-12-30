# SPDX-License-Identifier: GPL-3.0-only
"""Idle release is based on browser ownership, not page or HTTP activity."""

import asyncio
from types import SimpleNamespace

import pytest

from boringbrowser import Driver, Error, Session


async def until(predicate):
    async with asyncio.timeout(3):
        while not predicate():
            await asyncio.sleep(0.002)


@pytest.fixture
def runtime(monkeypatch):
    state = SimpleNamespace(
        starts=0,
        stops=0,
        opened=0,
        fail=False,
        start=asyncio.Event(),
        stop=asyncio.Event(),
        opening=asyncio.Event(),
    )
    state.start.set()
    state.stop.set()
    state.opening.set()

    class Controller:
        async def start(self):
            state.starts += 1
            await state.start.wait()
            if state.fail:
                raise RuntimeError("failed start")
            return self

        async def stop(self):
            state.stops += 1
            await state.stop.wait()

    async def open_session(self, *_):
        state.opened += 1
        assert self.driver.pw is not None
        await state.opening.wait()
        self.phase = "running"

    monkeypatch.setattr("boringbrowser.driver.async_playwright", Controller)
    monkeypatch.setattr(Session, "_open", open_session)
    return state


@pytest.mark.parametrize(
    "invalid", [0, -1, float("nan"), float("inf"), True, "1", 1 << 1024]
)
def test_invalid_idle_period_does_not_take_lock(tmp_path, invalid):
    with pytest.raises(Error, match="invalid_idle_timeout"):
        Driver(tmp_path, idle_seconds=invalid)
    assert not (tmp_path / ".writer.lock").exists()


async def test_embedded_driver_keeps_its_controller(tmp_path, runtime):
    async with Driver(tmp_path) as driver:
        assert runtime.starts == 1
        old = driver.pw
        await (await driver.launch()).stop()
        assert driver._timer is None
        assert driver.pw is old and runtime.stops == 0
    assert runtime.stops == 1


async def test_lazy_reuse_owns_root_even_without_controller(tmp_path, runtime):
    driver = Driver(tmp_path, idle_seconds=0.01)
    with pytest.raises(Error, match="driver_not_started"):
        await driver.launch()
    async with driver:
        env = driver.configure()
        with pytest.raises(Error, match="driver_already_started"):
            await driver.__aenter__()
        assert runtime.starts == 0
        first = await driver.launch(env)
        old = driver.pw
        await first.finish()
        await until(lambda: runtime.stops == 1)
        assert driver.pw is None
        with pytest.raises(Error, match="data_directory_busy"):
            Driver(tmp_path)
        second = await driver.launch(env)
        assert driver.pw is not old
        await second.finish()
    assert runtime.starts == runtime.stops == 2
    async with driver:
        assert driver.pw is None
        await driver.launch(env)
    assert runtime.starts == runtime.stops == 3


async def test_one_start_for_concurrent_sessions_and_cancelled_waiter(
    tmp_path, runtime
):
    runtime.start.clear()
    async with Driver(tmp_path, idle_seconds=0.01) as driver:
        jobs = [asyncio.create_task(driver.launch()) for _ in range(5)]
        await until(lambda: len(driver.running) == 5 and runtime.starts)
        jobs[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await jobs[0]
        runtime.start.set()
        runtime.opening.clear()
        await until(lambda: runtime.opened == 4)
        await asyncio.sleep(0.03)
        assert runtime.starts == 1 and runtime.stops == 0
        runtime.opening.set()
        sessions = await asyncio.gather(*jobs[1:])
        await asyncio.gather(*(s.stop() for s in sessions))
        await until(lambda: runtime.stops == 1)
        assert not driver.running and not list(tmp_path.glob("bb-*"))


async def test_failed_start_and_cancelled_last_request(tmp_path, runtime):
    async with Driver(tmp_path, idle_seconds=0.01) as driver:
        runtime.fail = True
        with pytest.raises(RuntimeError, match="failed start"):
            await driver.launch()
        assert not driver.running
        runtime.fail = False
        runtime.start.clear()
        task = asyncio.create_task(driver.launch())
        await until(lambda: runtime.starts == 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not driver.running
        runtime.start.set()
        await until(lambda: runtime.stops == 1)
        assert runtime.opened == 0
        await driver.launch()
    assert runtime.starts == 3 and runtime.stops == 2


async def test_cancel_wait_and_open_release_last_reservation(tmp_path, runtime):
    async with Driver(tmp_path, idle_seconds=0.01) as driver:
        env = driver.configure(mode="temporary")
        runtime.opening.clear()
        launch = asyncio.create_task(driver.launch(env))
        await until(lambda: runtime.opened)
        waiter = asyncio.create_task(driver.launch(env, wait_ms=1000))
        await until(lambda: driver._waiters)
        for job in (waiter, launch):
            job.cancel()
            with pytest.raises(asyncio.CancelledError):
                await job
        await until(lambda: runtime.stops)
        assert not driver._waiters and not driver.running
        assert not driver._opening and not list(tmp_path.glob("bb-*"))
        runtime.opening.set()
        await driver.launch(env)
    assert runtime.starts == runtime.stops == 2


async def test_resident_paused_and_waiting_launch_hold_runtime(tmp_path, runtime):
    async with Driver(tmp_path, idle_seconds=0.01) as driver:
        env = driver.configure(mode="resident")
        active = await driver.launch(env)
        await active.finish()
        active.phase = "paused"
        await asyncio.sleep(0.03)
        assert runtime.stops == 0
        next_job = asyncio.create_task(driver.launch(env, wait_ms=1000))
        await until(lambda: driver._waiters == 1)
        await active.stop()
        assert driver._timer is None
        replacement = await next_job
        assert runtime.starts == 1 and runtime.stops == 0
        await replacement.stop()
        timer = driver._timer
        await driver.launch(env)
        assert timer.cancelled()
        await asyncio.sleep(0.03)
        assert runtime.stops == 0
    assert runtime.stops == 1


async def test_launch_at_expiry_waits_for_old_controller(tmp_path, runtime):
    async with Driver(tmp_path, idle_seconds=0.01) as driver:
        runtime.stop.clear()
        old = await driver.launch()
        await old.stop()
        await until(lambda: runtime.stops == 1)
        new = asyncio.create_task(driver.launch())
        await until(lambda: len(driver.running) == 1)
        assert not new.done() and runtime.starts == 1
        runtime.stop.set()
        assert (await new).phase == "running"
        assert runtime.starts == 2
    assert runtime.stops == 2


@pytest.mark.parametrize("stage", ["start", "opening"])
async def test_shutdown_during_first_launch_joins_transition(tmp_path, runtime, stage):
    driver = Driver(tmp_path, idle_seconds=0.01)
    await driver.__aenter__()
    gate = getattr(runtime, stage)
    gate.clear()
    launch = asyncio.create_task(driver.launch())
    await until(lambda: runtime.starts if stage == "start" else runtime.opened)
    first = asyncio.create_task(driver.close())
    await until(lambda: driver._closing is not None)
    with pytest.raises(Error, match="data_directory_busy"):
        Driver(tmp_path)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    gate.set()
    await asyncio.wait_for(driver.close(), timeout=3)
    with pytest.raises(Error, match="driver_not_started"):
        await launch
    assert not driver.running and not list(tmp_path.glob("bb-*"))
    assert runtime.starts == runtime.stops == 1
    await Driver(tmp_path).close()


async def test_real_browser_after_idle_reap(tmp_path):
    async with Driver(tmp_path, idle_seconds=0.02) as driver:
        assert driver.pw is None
        async with await driver.launch() as session:
            old = driver.pw
            await session.page.set_content("<p>first</p>")
            assert (await session.page.inner_text("p")) == "first"
        await until(lambda: driver.pw is None and driver._transition is None)
        async with await driver.launch() as session:
            assert driver.pw is not old
            await session.page.set_content("<p>second</p>")
            assert (await session.page.inner_text("p")) == "second"
