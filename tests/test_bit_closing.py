# SPDX-License-Identifier: GPL-3.0-only
"""Scoped close and recovery against synthetic sessions and process identities."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from boringbrowser import Driver, Error, Session, _closing, compat, resources
from boringbrowser.api import API
from boringbrowser.server import handle
from boringbrowser.settings import validate_profile

ALL = "/browser/close/all"
RESET = "/browser/closing/reset"
BODY = {"id": "one"}
SCOPE = ["default"]


@pytest.fixture
def api():
    driver = SimpleNamespace(
        store=SimpleNamespace(data={"profiles": {}, "groups": {}, "tags": {}}),
        running={},
        _opening={},
        _capacity=asyncio.Event(),
    )
    return API(driver, None)


def occupy(api, ident="one", group="default"):
    driver = api.driver
    profiles = driver.store.data["profiles"]
    p = validate_profile({"id": ident, "seq": len(profiles) + 1, "groupId": group})
    profiles[ident] = p
    s = Session(driver, p, "temporary", "auto", None)
    s.phase = "running"
    s.browser = SimpleNamespace(is_connected=Mock(return_value=False))
    s.pid, s._pid_start = 715, 8
    driver.running[ident] = s
    return s


@pytest.fixture
def probe(monkeypatch):
    # No real PID lookup or signal is allowed in these tests.
    kill = Mock()
    stat = Mock(return_value=(1, 8, 0))
    monkeypatch.setattr(_closing, "os", SimpleNamespace(name="posix", kill=kill))
    monkeypatch.setattr(_closing, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(resources, "proc_stat", stat)
    return SimpleNamespace(kill=kill, stat=stat)


async def test_reset_rejects_conflicting_targets_before_probing(api, probe):
    s = occupy(api)
    assert await api.dispatch(ALL, {}, ["other"]) == {"closed": 0}
    for d in [
        {},
        {"ids": ["one"]},
        {**BODY, "force": True},
        {**BODY, "browserId": "two"},
    ]:
        with pytest.raises(Error, match="invalid_request"):
            await api.dispatch(RESET, d, SCOPE)
    with pytest.raises(Error, match="not_found"):
        await api.dispatch(RESET, BODY, ["other"])
    s.profile["groupId"] = "other"
    with pytest.raises(Error, match="not_found"):
        await api.dispatch(RESET, BODY, SCOPE)
    probe.kill.assert_not_called()
    assert not s.stopping


@pytest.mark.parametrize(
    "kind",
    [
        "connected",
        "same-birth",
        "unknown-birth",
        "denied",
        "invalid-pid",
        "hidden",
        "non-posix",
    ],
)
async def test_reset_needs_both_disconnect_and_proof_of_exit(api, probe, kind):
    s = occupy(api)
    if kind == "connected":
        s.browser.is_connected.return_value = True
    elif kind == "unknown-birth":
        s._pid_start = None
        probe.stat.return_value = (1, 9, 0)
    elif kind == "denied":
        probe.kill.side_effect = PermissionError()
    elif kind == "invalid-pid":
        s.pid = -9
    elif kind == "hidden":
        probe.stat.side_effect = FileNotFoundError()
    elif kind == "non-posix":
        _closing.os.name = "nt"
    with pytest.raises(Error, match="environment_busy"):
        await api.dispatch(RESET, BODY, SCOPE)
    if kind in ("connected", "invalid-pid", "non-posix"):
        probe.kill.assert_not_called()
    else:
        probe.kill.assert_called_once_with(715, 0)
    assert api.driver.running["one"] is s and not s.stopping


@pytest.mark.parametrize("kind", ["exited", "reused", "zombie", "already-cleaned"])
async def test_reset_releases_only_attested_stale_resources(api, probe, kind):
    s = occupy(api)
    stack_closed = Mock()
    if kind == "already-cleaned":
        s.stopping = True
        s.phase = "stopped"
        s.closed.set()
    else:
        s.stack.callback(stack_closed)
    if kind == "reused":
        probe.stat.return_value = (1, 9, 0)
    elif kind == "zombie":
        probe.stat.side_effect = ProcessLookupError()
    else:
        probe.kill.side_effect = ProcessLookupError()
    assert await api.dispatch(RESET, BODY, SCOPE) == {}
    assert await api.dispatch(RESET, BODY, SCOPE) == {}
    assert (
        not api.driver.running and s.closed.is_set() and api.driver._capacity.is_set()
    )
    probe.kill.assert_called_once_with(715, 0)
    assert stack_closed.call_count == int(kind != "already-cleaned")


async def test_reset_does_not_skip_unfinished_open_or_cleanup(api, probe):
    s = occupy(api)
    probe.kill.side_effect = ProcessLookupError()
    s.phase = "starting"
    api.driver._opening[s] = asyncio.current_task()
    with pytest.raises(Error, match="closing"):
        await api.dispatch(RESET, BODY, SCOPE)
    del api.driver._opening[s]
    s.phase = "running"
    ready, finish = asyncio.Event(), asyncio.Event()

    async def block():
        ready.set()
        await finish.wait()

    s.stack.push_async_callback(block)
    closing = asyncio.create_task(s.stop())
    try:
        await asyncio.wait_for(ready.wait(), 2)
        with pytest.raises(Error, match="closing"):
            await api.dispatch(RESET, BODY, SCOPE)
        assert api.driver.running["one"] is s
        probe.kill.assert_not_called()
    finally:
        finish.set()
        await closing


async def test_old_session_cleanup_cannot_unregister_a_replacement(api, probe):
    s = occupy(api)
    probe.kill.side_effect = ProcessLookupError()
    s.stack.callback(occupy, api)
    with pytest.raises(Error, match="instance_changed"):
        await api.dispatch(RESET, BODY, SCOPE)
    current = api.driver.running["one"]
    assert s.closed.is_set() and current is not s and not current.stopping


async def test_close_all_stops_starting_and_waits_for_prior_cleanup_in_scope(api):
    opening = occupy(api, "opening")
    opening.phase = "starting"
    opener = asyncio.create_task(asyncio.Event().wait())
    api.driver._opening[opening] = opener
    active = occupy(api)
    hidden = occupy(api, "hidden", "other")
    closing = occupy(api, "closing")
    entered, release = asyncio.Event(), asyncio.Event()

    async def block():
        entered.set()
        await release.wait()

    closing.stack.push_async_callback(block)
    prior = asyncio.create_task(closing.stop())
    await asyncio.wait_for(entered.wait(), 2)
    task = asyncio.create_task(api.dispatch(ALL, {}, SCOPE))
    try:
        await asyncio.wait_for(opening.closed.wait(), 2)
        await asyncio.wait_for(active.closed.wait(), 2)
        assert opener.cancelled() and not task.done()
        assert not hidden.stopping
    finally:
        release.set()
        opener.cancel()
        await prior
        await asyncio.gather(opener, return_exceptions=True)
    assert await task == {"closed": 2}
    assert api.driver.running == {"hidden": hidden}
    assert await api.dispatch(ALL, {}, SCOPE) == {"closed": 0}
    assert await api.dispatch(ALL, {}, "*") == {"closed": 1}


async def test_close_all_drains_a_stopping_phase_without_a_cleanup_owner(api):
    session = occupy(api)
    session.phase = "stopping"
    released = Mock()
    session.stack.callback(released)
    closing = asyncio.create_task(api.dispatch(ALL, {}, SCOPE))
    try:
        done, _ = await asyncio.wait({closing}, timeout=2)
        assert done and closing.result() == {"closed": 1}
        assert session.closed.is_set() and not api.driver.running
        released.assert_called_once_with()
    finally:
        # Even the regression must not strand a protected waiter in teardown.
        await session.stop()
        await asyncio.gather(closing, return_exceptions=True)


async def test_native_stop_all_still_excludes_unopened_sessions(api):
    opening = occupy(api)
    opening.phase = "starting"
    assert await api.dispatch("/v1/stop-all", {}, SCOPE) == {"closed": 0}
    assert not opening.stopping


async def test_snapshot_drops_replacements_and_rechecks_scope_before_each_stop(api):
    api.driver.max_starting = 1
    first = occupy(api)
    old = occupy(api, "old")
    rotated = occupy(api, "rotated")
    moved = occupy(api, "moved")

    def change():
        occupy(api, "old")
        occupy(api, "new")
        rotated.id = "later"
        api.driver.store.data["profiles"]["moved"]["groupId"] = "outside"

    first.stack.callback(change)
    assert await api.dispatch(ALL, {}, SCOPE) == {"closed": 1}
    assert not old.stopping and not moved.stopping
    assert set(api.driver.running) == {"old", "new", "rotated", "moved"}
    assert not any(s.stopping for s in api.driver.running.values())


@pytest.mark.parametrize(
    "failure", [RuntimeError("private cleanup"), asyncio.CancelledError()]
)
@pytest.mark.parametrize("path", [ALL, "/browser/close/byseqs", "/v1/stop-all"])
async def test_batch_is_bounded_and_reports_failure_after_every_target(
    api, failure, path
):
    api.driver.max_starting = 2
    active, peak = 0, 0
    reached, release = asyncio.Event(), asyncio.Event()

    async def blocked():
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        if active == 2:
            reached.set()
        await release.wait()
        active -= 1

    def broken():
        raise failure

    rows = [occupy(api, str(i)) for i in range(5)]
    rows[0].stack.callback(broken)
    for item in rows[1:]:
        item.stack.push_async_callback(blocked)
    body = {"seqs": [1, 2, 3, 4, 5]} if path == "/browser/close/byseqs" else {}
    task = asyncio.create_task(handle(api, path, body, SCOPE, False))
    try:
        await asyncio.wait_for(reached.wait(), 2)
        assert rows[0].closed.is_set() and not task.done()
        assert not rows[-1].stopping
    finally:
        release.set()
    assert await task == (
        {"success": False, "code": "operation_failed", "msg": "operation_failed"},
        502 if path.startswith("/v1/") else 200,
    )
    assert peak == 2 and not api.driver.running
    assert all(s.closed.is_set() for s in rows)


async def test_cancelling_committed_batch_does_not_abandon_pending_windows(api):
    api.driver.max_starting = 1
    one, two = occupy(api), occupy(api, "two")
    entered, release = asyncio.Event(), asyncio.Event()

    async def blocked():
        entered.set()
        await release.wait()

    one.stack.push_async_callback(blocked)
    job = asyncio.create_task(api.dispatch(ALL, {}, SCOPE))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        job.cancel()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await job
    assert not api.driver.running and two.closed.is_set()


@pytest.mark.parametrize("shutdown", [False, True])
async def test_prior_stop_waiting_for_queued_session_does_not_hold_a_worker(
    tmp_path, shutdown
):
    async with Driver(tmp_path, idle_seconds=1, max_starting=1) as driver:
        api = API(driver, None)
        prior = occupy(api, "prior")
        later = occupy(api, "later")
        entered = asyncio.Event()

        async def wait_for_later():
            entered.set()
            await later.closed.wait()

        prior.stack.push_async_callback(wait_for_later)
        first = asyncio.create_task(prior.stop())
        await asyncio.wait_for(entered.wait(), 2)
        work = asyncio.create_task(
            driver.close() if shutdown else api.dispatch(ALL, {}, SCOPE)
        )
        try:
            # Bound the observation rather than cancelling an in-progress cleanup.
            await asyncio.wait_for(later.closed.wait(), 2)
        finally:
            if not later.closed.is_set():
                await later.stop()
            await first
            result = await work
        assert result == (None if shutdown else {"closed": 1})
        assert prior.closed.is_set() and not driver.running


async def test_native_shutdown_frees_the_root_after_failed_and_delayed_cleanup(
    tmp_path,
):
    driver = Driver(tmp_path, idle_seconds=1, max_starting=1)
    api = API(driver, None)
    failed = occupy(api, "first")
    second = occupy(api, "second")
    last = occupy(api, "third")
    entered, release = asyncio.Event(), asyncio.Event()

    def fail():
        raise RuntimeError("private cleanup")

    async def block():
        entered.set()
        await release.wait()

    failed.stack.callback(fail)
    second.stack.push_async_callback(block)
    stop = asyncio.create_task(driver.close())
    try:
        await asyncio.wait_for(entered.wait(), 2)
        assert failed.closed.is_set() and not last.stopping and not stop.done()
        with pytest.raises(Error, match="data_directory_busy"):
            Driver(tmp_path)
    finally:
        release.set()
        await stop
    assert not driver.running and last.closed.is_set()
    await Driver(tmp_path).close()


@pytest.mark.parametrize("path", [ALL, "/browser/close/byseqs", "/v1/stop-all"])
async def test_released_capacity_wakes_waiter_without_closing_its_successor(
    tmp_path, monkeypatch, path
):
    async def runtime(self):
        pass

    async def fake_open(self, *_):
        self.phase = "running"

    monkeypatch.setattr(Driver, "_ensure_runtime", runtime)
    monkeypatch.setattr(Session, "_open", fake_open)
    async with Driver(tmp_path, idle_seconds=1, max_instances=1) as driver:
        api = API(driver, None)
        env = driver.configure(mode="temporary")
        first = await driver.launch(env)
        follow = asyncio.create_task(driver.launch(env, wait_ms=2000))
        async with asyncio.timeout(1):
            while not driver._waiters:
                await asyncio.sleep(0)
        params = {"seqs": [1]} if path == "/browser/close/byseqs" else {}
        assert await api.dispatch(path, params, SCOPE) == {"closed": 1}
        successor = await follow
        assert first.closed.is_set() and first.id != successor.id
        assert driver.running[env] is successor and not successor.stopping


@pytest.mark.parametrize("birth", [8, 9, None])
async def test_alive_uses_recorded_process_identity(api, monkeypatch, birth):
    session = occupy(api)
    session.browser.is_connected.return_value = True
    lookup = Mock(return_value=birth)
    monkeypatch.setattr(resources, "process_start", lookup)
    check_pid = Mock()
    monkeypatch.setattr(compat, "os", SimpleNamespace(kill=check_pid))
    expected = {"one": 715} if birth == 8 else {}
    assert await api.dispatch("/browser/pids/all", {}, SCOPE) == expected
    assert (
        await api.dispatch("/browser/pids/alive", {"ids": ["one"]}, SCOPE) == expected
    )
    assert lookup.call_count == 2
    check_pid.assert_not_called()


@pytest.mark.parametrize("mode", ["persistent", "resident", "temporary"])
async def test_unconfirmed_process_after_controller_loss_blocks_only_saved_files(
    tmp_path, monkeypatch, probe, mode
):
    from unittest.mock import AsyncMock

    from boringbrowser import driver as driver_module
    from boringbrowser.profile_files import stage_change

    real_wait = driver_module._wait_browser_exit

    async def fast_wait(pid, birth):
        await real_wait(pid, birth, timeout=0.015)

    async def runtime(self):
        pass

    async def fake_open(self, *_):
        self.phase = "running"

    monkeypatch.setattr(driver_module, "_wait_browser_exit", fast_wait)
    monkeypatch.setattr(resources, "process_start", lambda pid: 8)
    monkeypatch.setattr(Driver, "_ensure_runtime", runtime)
    monkeypatch.setattr(Session, "_open", fake_open)
    driver = Driver(tmp_path, idle_seconds=1, max_instances=1)
    async with driver:
        env = driver.configure(mode=mode)
        original = await driver.launch(env)
        original.pid, original._pid_start = 715, 8
        original.browser = SimpleNamespace(is_connected=lambda: False)
        controller = driver.pw = SimpleNamespace(stop=AsyncMock())
        driver._controller_exited(controller)
        await asyncio.wait_for(driver._transition, 2)
        controller.stop.assert_awaited_once()
        assert original.closed.is_set() and not driver.running and not driver.pw
        if mode == "temporary":
            assert not driver._retiring
            return
        assert driver._retiring == {env: (715, 8)}
        driver._retiring["removed"] = (716, 9)

    # Reusing the Driver must keep the guard until the old process is gone.
    async with driver:
        assert driver._retiring == {env: (715, 8)}
        api = API(driver, None)
        payload = {"id": env}
        with pytest.raises(Error, match="environment_busy"):
            await driver.launch(env, wait_ms=1000)
        assert not driver.running and not driver._waiters
        for operation in (driver.cache_usage, driver.clear_cache):
            with pytest.raises(Error, match="environment_busy"):
                await operation(env)
        for path in (RESET, "/browser/delete"):
            with pytest.raises(Error, match="environment_busy"):
                await api.dispatch(path, payload, SCOPE)
        commit = Mock()
        with pytest.raises(Error, match="environment_busy"):
            stage_change(driver, [env], commit, cookies=True)
        commit.assert_not_called()
        async with await driver.launch(env, mode="temporary"):
            assert driver._retiring == {env: (715, 8)}
        if mode == "resident":
            probe.kill.side_effect = ProcessLookupError()
            assert await api.dispatch(RESET, payload, SCOPE) == {}
        else:
            probe.stat.return_value = (1, 9, 0)
        successor = await driver.launch(env)
        assert driver.running[env] is successor and not driver._retiring
        assert all(call.args == (715, 0) for call in probe.kill.call_args_list)


@pytest.mark.parametrize("prior", [False, True])
async def test_batch_never_claims_success_for_a_process_still_flushing(
    api, probe, prior
):
    api.driver.max_starting = 1
    api.driver._retiring = {}
    stuck = occupy(api)
    stuck.mode = "persistent"
    later = occupy(api, "later")
    entered, release = asyncio.Event(), asyncio.Event()

    async def unconfirmed():
        entered.set()
        await release.wait()
        api.driver._retiring[stuck.env] = (stuck.pid, stuck._pid_start)

    stuck.stack.push_async_callback(unconfirmed)
    pending = asyncio.create_task(stuck.stop()) if prior else None
    if prior:
        await asyncio.wait_for(entered.wait(), 2)
    work = asyncio.create_task(api.dispatch(ALL, {}, SCOPE))
    try:
        if prior:
            await asyncio.wait_for(later.closed.wait(), 2)
        else:
            await asyncio.wait_for(entered.wait(), 2)
        assert not work.done()
    finally:
        release.set()
        if pending:
            await pending
    with pytest.raises(Error, match="operation_failed"):
        await work
    assert later.closed.is_set() and not api.driver.running
    probe.kill.assert_called_once_with(715, 0)
