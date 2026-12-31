# SPDX-License-Identifier: GPL-3.0-only
"""Delay a real local browser reply until after another operation ended its owner."""

import asyncio
import gc
import os
import weakref
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from boringbrowser import Driver, Error, Session, resources
from boringbrowser._lifecycle import acquire_context
from boringbrowser.control import control, resume_resident
from boringbrowser.driver import _wait_browser_exit


@asynccontextmanager
async def _held_replies(release):
    """Always unblock late replies before driver shutdown joins their owners."""
    pending = []

    def spawn(operation):
        task = asyncio.create_task(operation)
        pending.append(task)
        return task

    try:
        yield spawn
    except BaseException:
        for task in pending:
            task.cancel()
        raise
    finally:
        release.set()
        await asyncio.gather(*pending, return_exceptions=True)


async def _wait_for_reply(task, acquired):
    # Surface a failed launch instead of waiting until the test deadline.
    task.add_done_callback(lambda _: acquired.set())
    await acquired.wait()
    if task.done():
        await task
        pytest.fail("The delayed operation returned before release")


@pytest.mark.parametrize("failure", ["timeout", "assertion", "launch"])
async def test_held_replies_release_on_early_failure(tmp_path, monkeypatch, failure):
    started, release, acquired = asyncio.Event(), asyncio.Event(), asyncio.Event()
    context = SimpleNamespace(close=AsyncMock())

    async def late_reply():
        if failure == "launch":
            raise RuntimeError("synthetic launch")
        started.set()
        # The browser reply can arrive after the timeout cancels its caller.
        await asyncio.wait_for(release.wait(), 2)
        return context

    async def open_session(session, *_):
        reply = await acquire_context(late_reply())
        session.stack.push_async_callback(reply.close)

    monkeypatch.setattr(Driver, "_ensure_runtime", AsyncMock())
    monkeypatch.setattr(Session, "_open", open_session)
    expected = {
        "timeout": TimeoutError,
        "assertion": AssertionError,
        "launch": RuntimeError,
    }
    async with Driver(tmp_path, idle_seconds=60) as driver:
        with pytest.raises(expected[failure]):
            async with asyncio.timeout(3) as deadline, _held_replies(release) as spawn:
                task = spawn(driver.launch())
                if failure != "launch":
                    await started.wait()
                    if failure == "assertion":
                        raise AssertionError("synthetic assertion")
                    deadline.reschedule(asyncio.get_running_loop().time())
                await _wait_for_reply(task, acquired)
        assert release.is_set() and task.done()
        assert not driver.running and not driver._opening
        if failure == "launch":
            context.close.assert_not_awaited()
        else:
            assert task.cancelled()
            context.close.assert_awaited_once()
    assert not list(tmp_path.glob("bb-*"))


@pytest.mark.parametrize("mode", ["temporary", "persistent"])
async def test_stop_during_launch_waits_for_browser_before_releasing_slot(
    tmp_path, monkeypatch, mode
):
    async with Driver(tmp_path, max_instances=1) as driver, asyncio.timeout(20):
        ident = driver.configure(mode=mode)
        acquired = asyncio.Event()
        release = asyncio.Event()
        contexts = []
        launch = driver.pw.chromium.launch_persistent_context

        async def hold(directory, **kwargs):
            context = await launch(directory, **kwargs)
            contexts.append((Path(directory), context))
            acquired.set()
            await release.wait()
            return context

        monkeypatch.setattr(driver.pw.chromium, "launch_persistent_context", hold)
        async with _held_replies(release) as spawn:
            startup = spawn(driver.launch(ident))
            await _wait_for_reply(startup, acquired)
            session = driver.running[ident]
            directory, context = contexts[0]
            first = spawn(session.stop())
            second = spawn(session.stop())
            await asyncio.sleep(0)
            assert session.stopping
            first.cancel("first")
            await asyncio.sleep(0)
            first.cancel("again")
            await asyncio.sleep(0)
            assert not session.closed.is_set() and not second.done()
            assert directory.is_dir() and context.browser.is_connected()
            with pytest.raises(Error, match="environment_busy"):
                await driver.launch(ident)
            with pytest.raises(Error, match="instance_limit"):
                await driver.launch()
        with pytest.raises(Error, match="^task_ended$"):
            await startup
        assert first.cancelled()
        assert await second is None
        assert session.closed.is_set() and session.phase == "stopped"
        assert not context.browser.is_connected()
        assert directory.exists() == (mode == "persistent")
        assert not driver.running and not driver._opening
        async with await driver.launch(ident) as replacement:
            assert replacement.id != session.id


@pytest.mark.parametrize("end", ["context", "session", "lease"])
async def test_late_context_is_not_returned_or_registered(tmp_path, monkeypatch, end):
    async with Driver(tmp_path) as driver, asyncio.timeout(20):
        session = await driver.launch(driver.configure(mode="resident"))
        acquired = asyncio.Event()
        release = asyncio.Event()
        contexts = []
        create = session.browser.new_context

        async def hold(**kwargs):
            context = await create(**kwargs)
            contexts.append(context)
            acquired.set()
            await release.wait()
            return context

        monkeypatch.setattr(session.browser, "new_context", hold)
        async with _held_replies(release) as spawn:
            job = spawn(
                session.new_context(
                    {
                        "server": "socks5://127.0.0.1:1",
                        "username": "test",
                        "password": "test",
                    }
                )
            )
            await _wait_for_reply(job, acquired)
            context = contexts[0]
            (route,) = session.routes.values()
            assert route.server.is_serving()
            if end == "context":
                await context.close()
            elif end == "session":
                await control(session, "request", {}, 60)
                timer = session.timeout_task
                await asyncio.gather(session.stop(), session.stop())
                assert timer.cancelled() and session.timeout_task is None
                assert session.control is None and session.paused_until is None
            else:
                await control(session, "request", {}, 60)
                waiting = spawn(session.checkpoint())
                await asyncio.sleep(0)
                session.paused_until = 0
                with pytest.raises(Error, match="control_expired"):
                    await control(session, "heartbeat", {}, 60)
                with pytest.raises(Error, match="task_ended"):
                    await waiting
                resume_resident(session)
        with pytest.raises(Error, match="task_ended"):
            await job
        assert context.is_closed() and context not in session.contexts.values()
        assert not session.routes and not route.server.is_serving()
        if end != "session":
            assert session.browser.contexts == [session.context]
            assert await session.page.evaluate("1 + 1") == 2


async def test_closed_context_does_not_retain_session_or_driver(tmp_path):
    async def run():
        async with Driver(tmp_path) as driver:
            session = await driver.launch(driver.configure(mode="resident"))
            child = await session.new_context()
            await child.close()
            assert session.contexts == {"default": session.context}
            await session.stop()
        return child, weakref.ref(session), weakref.ref(driver)

    # An SDK caller can keep the closed child after the driver has shut down.
    child, owner, runtime = await run()
    gc.collect()
    assert child.is_closed()
    assert owner() is None and runtime() is None


@pytest.fixture
def controllers(monkeypatch):
    children = []
    spawn = asyncio.create_subprocess_exec

    async def capture(*args, **kwargs):
        child = await spawn(*args, **kwargs)
        if args[-1:] == ("run-driver",):
            children.append((child, Path(args[-2]).parent))
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", capture)
    # Keep Chromium's Unix socket path short and collect artifacts if Node dies.
    with TemporaryDirectory(prefix="bb-node-", dir="/tmp") as temporary:
        monkeypatch.setenv("TMPDIR", temporary)
        yield children


@pytest.mark.parametrize("private", [False, True])
async def test_idle_controller_exit_retires_timer_and_copy(
    tmp_path, controllers, private
):
    async with (
        Driver(tmp_path, external_cdp=private, idle_seconds=60) as driver,
        asyncio.timeout(20),
    ):
        async with await driver.launch():
            pass
        timer = driver._timer
        assert timer and not driver.running
        ((child, entry),) = controllers
        # No browser remains. Terminate only the Node process started by this test.
        child.terminate()
        await child.wait()
        async with asyncio.timeout(3):
            while driver.pw is not None or driver._transition is not None:
                await asyncio.sleep(0.005)
        assert timer.cancelled() and driver._timer is None
        if private:
            assert not entry.exists()
        with pytest.raises(Error, match="data_directory_busy"):
            Driver(tmp_path)
        assert len(controllers) == 1
        first, second = await asyncio.gather(driver.launch(), driver.launch())
        assert first.pid != second.pid and len(controllers) == 2
    assert all(node.returncode is not None for node, _ in controllers)
    if private:
        assert not any(copy.exists() for _, copy in controllers)
    await Driver(tmp_path).close()


@pytest.mark.parametrize("private", [False, True])
@pytest.mark.parametrize("forced", [False, True])
async def test_controller_exit_releases_only_its_generation(
    tmp_path, controllers, private, forced
):
    async with Driver(tmp_path, external_cdp=private) as driver, asyncio.timeout(20):
        env = driver.configure(mode="resident")
        old = await driver.launch(env)
        retired = driver.pw
        ((child, entry),) = controllers
        started = asyncio.Event()
        release = asyncio.Event()

        async def hold():
            started.set()
            await release.wait()

        old.stack.push_async_callback(hold)
        async with _held_replies(release) as spawn:
            if forced:
                child.kill()  # Only the controller created in this test.
            else:
                await retired.stop()
            await asyncio.wait_for(started.wait(), 8)
            assert child.returncode is not None
            if private:
                assert not entry.exists()
            if old._pid_start is not None:
                assert resources.process_start(old.pid) != old._pid_start
            elif os.name == "posix":
                with pytest.raises(ProcessLookupError):
                    os.kill(old.pid, 0)
            assert not old.closed.is_set() and driver.running[env] is old
            replacement = spawn(driver.launch())
            await asyncio.sleep(0)
            assert len(driver.running) == 2
            assert len(controllers) == 1 and not replacement.done()
        new = await replacement
        assert old.closed.is_set() and env not in driver.running
        assert len(controllers) == 2 and driver.pw is not retired
        driver._controller_exited(retired)
        assert await new.page.evaluate("1 + 1") == 2
        assert driver.running == {new.env: new}
        active = await driver.launch(env)
        assert active.id != old.id and len(controllers) == 2
    assert not list(tmp_path.glob("bb-*"))
    assert all(node.returncode is not None for node, _ in controllers)
    await Driver(tmp_path).close()


@pytest.mark.parametrize("state", ["Z", "X", "x"])
def test_dead_process_no_longer_owns_profile(tmp_path, monkeypatch, state):
    monkeypatch.setattr(resources, "sys", SimpleNamespace(platform="linux"))
    folder = tmp_path / "42"
    folder.mkdir()
    (folder / "stat").write_text(f"42 (browser) {state} 1 " + "0 " * 17 + "123")
    assert resources.process_start(42, tmp_path) is None


@pytest.mark.skipif(os.name != "posix", reason="Chromium process checks require POSIX")
async def test_exit_wait_is_bounded_and_ignores_reused_pid(monkeypatch):
    readings = iter([123, 124])
    monkeypatch.setattr(resources, "process_start", lambda pid: next(readings))
    async with asyncio.timeout(1):
        await _wait_browser_exit(42, 123)
        assert next(readings, None) is None
        monkeypatch.setattr(resources, "process_start", lambda pid: 123)
        await _wait_browser_exit(42, 123, timeout=0.02)
