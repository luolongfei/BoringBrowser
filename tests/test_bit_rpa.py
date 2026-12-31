# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the driver, task lifecycle and wire contract without a browser."""

import asyncio
import json
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest

from boringbrowser import Driver, Error, Session
from boringbrowser.api import API
from boringbrowser.bit_rpa import _plans, dispatch_rpa
from boringbrowser.control import control
from boringbrowser.server import handle

RUN = "/rpa/run"
STOP = "/rpa/stop"
STATUS = "/v1/rpa/status"
BODY = {"id": "sample"}
URL = "https://qa.example.test/"
SCOPE = ["default"]


def register(monkeypatch, env, *steps):
    definition = {
        "browserId": env,
        "url": URL,
        "steps": steps or [{"waitFor": "ready"}],
    }
    monkeypatch.setenv("BB_RPA_TASKS", json.dumps({"sample": definition}))


@pytest.fixture
async def rig(tmp_path, monkeypatch):
    # Drive real launch reservations, failure rollback, checkpoints and cleanup.
    # Neither Playwright nor a network listener is started.
    async def runtime(self):
        pass

    entered, proceed = asyncio.Event(), asyncio.Event()

    async def wait(**_):
        entered.set()
        await proceed.wait()

    element = SimpleNamespace(click=AsyncMock(), dispose=AsyncMock())
    target = SimpleNamespace(
        wait_for=AsyncMock(side_effect=wait),
        element_handle=AsyncMock(return_value=element),
    )
    page = SimpleNamespace(
        url=URL,
        is_closed=lambda: False,
        wait_for_load_state=AsyncMock(),
        get_by_test_id=Mock(return_value=target),
        title=AsyncMock(return_value="Ready"),
    )

    async def open_page(self, directory, ignore_urls, *_):
        assert not ignore_urls and self.profile["urls"] == [URL]
        self.context = SimpleNamespace(pages=[page])
        self.phase = "running"

    monkeypatch.setattr(Driver, "_ensure_runtime", runtime)
    monkeypatch.setattr(Session, "_open", open_page)
    async with Driver(tmp_path, idle_seconds=1) as driver:
        env = driver.configure(mode="temporary", urls=["https://saved.example.test/"])
        register(monkeypatch, env)
        api = API(driver, None)
        yield SimpleNamespace(
            api=api,
            driver=driver,
            page=page,
            target=target,
            element=element,
            entered=entered,
            proceed=proceed,
            env=env,
        )


async def until(rig, state):
    async with asyncio.timeout(2):
        while (receipt := await rig.api.dispatch(STATUS, BODY, SCOPE))[
            "state"
        ] != state:
            await asyncio.sleep(0)
        return receipt


async def test_run_on_dedicated_page_and_finish_across_api_restart(rig, monkeypatch):
    register(
        monkeypatch,
        rig.env,
        {"waitFor": "ready"},
        {"click": "details"},
        {"waitMs": 1},
        {"assertTitle": "Ready"},
    )
    idle = {"id": "sample", "browserId": rig.env, "state": "idle", "runId": None}
    assert await rig.api.dispatch(STATUS, BODY, SCOPE) == idle
    assert await rig.api.dispatch(STOP, BODY, SCOPE) == idle
    reply, status = await handle(rig.api, RUN, BODY, SCOPE, False)
    s = rig.driver.running[rig.env]
    run_id = reply["data"]["runId"]
    assert re.fullmatch("[0-9a-f]{32}", run_id) and run_id != s.id
    running = {**idle, "state": "running", "runId": run_id, "instanceId": s.id}
    assert status == 200 and reply == {"success": True, "data": running}
    assert rig.driver.store.data["profiles"][rig.env]["urls"] == [
        "https://saved.example.test/"
    ]
    assert rig.driver.store.data["profiles"][rig.env]["mode"] == "temporary"
    # New API object, same driver. A changed process environment cannot retarget the job.
    rig.api = API(rig.driver, None)
    monkeypatch.delenv("BB_RPA_TASKS")
    assert await rig.api.dispatch(STATUS, BODY, SCOPE) == running
    with pytest.raises(Error, match="environment_busy"):
        await rig.api.dispatch(RUN, BODY, SCOPE)
    rig.proceed.set()
    result = await until(rig, "completed")
    assert result == {**running, "state": "completed"}
    assert await rig.api.dispatch(STOP, BODY, SCOPE) == result
    assert not rig.driver.running and s.closed.is_set()
    assert rig.page.get_by_test_id.call_args_list == [call("ready"), call("details")]
    rig.element.click.assert_awaited_once()
    rig.element.dispose.assert_awaited_once()
    rig.page.title.assert_awaited_once()


async def test_stop_cancels_only_the_owned_run_and_allows_restart(rig):
    first = await rig.api.dispatch(RUN, BODY, SCOPE)
    stopped = await asyncio.gather(
        *(rig.api.dispatch(STOP, BODY, SCOPE) for _ in range(2))
    )
    assert stopped == [{**first, "state": "stopped"}] * 2
    assert not rig.driver.running
    second = await rig.api.dispatch(RUN, BODY, SCOPE)
    assert first["instanceId"] != second["instanceId"]
    assert (await rig.api.dispatch(STATUS, BODY, SCOPE)) == second
    await rig.driver.close()
    assert not rig.driver.running and rig.driver._bit_rpa is None
    with pytest.raises(Error, match="driver_closed"):
        await rig.api.dispatch(RUN, BODY, SCOPE)


@pytest.mark.parametrize("path", [RUN, STOP, STATUS])
async def test_visibility_is_scoped_and_request_fields_are_restricted(rig, path):
    await rig.api.dispatch(RUN, BODY, SCOPE)
    for bad in (
        {},
        {"id": 1},
        {"id": "../sample"},
        {**BODY, "browserId": rig.env},
        {**BODY, "url": URL},
        {**BODY, "runId": "a" * 32},
        {**BODY, "script": "test"},
        {**BODY, "steps": []},
    ):
        with pytest.raises(Error, match="invalid_(id|request)"):
            await rig.api.dispatch(path, bad, SCOPE)
    wrong, status = await handle(rig.api, path, BODY, ["other"], False)
    unknown, _ = await handle(rig.api, path, {"id": rig.env}, SCOPE, False)
    assert status == (404 if path == STATUS else 200)
    assert (
        wrong == unknown == {"success": False, "msg": "not_found", "code": "not_found"}
    )
    assert (await rig.api.dispatch(STATUS, BODY, "*"))["state"] == "running"
    assert (await rig.api.dispatch(STOP, BODY, "*"))["state"] == "stopped"


async def test_missing_registration_never_assumes_a_profile_id_is_a_task(
    rig, monkeypatch
):
    monkeypatch.delenv("BB_RPA_TASKS")
    for path in (RUN, STOP, STATUS):
        with pytest.raises(Error, match="not_found"):
            await rig.api.dispatch(path, {"id": rig.env}, "*")
    assert not rig.driver.running


async def test_recheck_authorization_at_the_launch_boundary(rig):
    get = Mock(side_effect=[{"groupId": "default"}, {"groupId": "other"}])
    with pytest.raises(Error, match="not_found"):
        await dispatch_rpa(rig.driver, RUN, BODY, get)
    assert get.call_args_list == [call(rig.env)] * 2
    assert not rig.driver.running
    rig.driver.store.data["groups"]["other"] = "Other"
    rig.driver.configure(rig.env, groupId="other")
    assert (await rig.api.dispatch(STATUS, BODY, ["other"]))["state"] == "idle"
    with pytest.raises(Error, match="not_found"):
        await rig.api.dispatch(STATUS, BODY, SCOPE)


async def test_existing_instance_is_never_adopted_even_if_profile_allows_waits(rig):
    rig.driver.configure(rig.env, startup={"waitMs": 30000})
    s = await rig.driver.launch(rig.env, ignore_urls=True, start_url=URL)
    async with asyncio.timeout(2):
        with pytest.raises(Error, match="environment_busy"):
            await rig.api.dispatch(RUN, BODY, SCOPE)
    assert (await rig.api.dispatch(STOP, BODY, SCOPE))["state"] == "failed"
    assert rig.driver.running[rig.env] is s and not s.stopping


@pytest.mark.parametrize("interrupt", ["stop", "request", "driver"])
async def test_cancel_during_start_releases_the_reservation(
    rig, monkeypatch, interrupt
):
    async def blocked(*_):
        rig.entered.set()
        await rig.proceed.wait()

    monkeypatch.setattr(Session, "_open", blocked)
    async with asyncio.timeout(2):
        job = asyncio.create_task(rig.api.dispatch(RUN, BODY, SCOPE))
        await rig.entered.wait()
        starting = await rig.api.dispatch(STATUS, BODY, SCOPE)
        assert starting["state"] == "starting" and "instanceId" not in starting
        assert re.fullmatch("[0-9a-f]{32}", starting["runId"])
        if interrupt == "request":
            job.cancel()
            with pytest.raises(asyncio.CancelledError):
                await job
        else:
            if interrupt == "driver":
                await rig.driver.close()
            else:
                payload = {**BODY, "ifRunId": starting["runId"]}
                stopped = await rig.api.dispatch(STOP, payload, SCOPE)
                assert stopped == {**starting, "state": "stopped"}
            with pytest.raises(Error, match="task_ended"):
                await job
    assert not rig.driver.running and not rig.driver._opening


@pytest.mark.parametrize("replace", ["object", "generation"])
async def test_late_stop_cannot_close_a_successor(rig, replace):
    await rig.api.dispatch(RUN, BODY, SCOPE)
    session = rig.driver.running[rig.env]
    if replace == "object":
        await session.stop()
        session = await rig.driver.launch(rig.env, ignore_urls=True, start_url=URL)
    else:
        session.id = "new-generation"
    await rig.api.dispatch(STOP, BODY, SCOPE)
    assert rig.driver.running[rig.env] is session and not session.stopping


async def test_resident_session_and_cooperative_pause(rig, monkeypatch):
    register(monkeypatch, rig.env, {"waitFor": "ready"}, {"click": "go"})
    rig.driver.configure(rig.env, mode="resident")
    await rig.api.dispatch(RUN, BODY, SCOPE)
    session = rig.driver.running[rig.env]
    ticket = await control(session, "request", {}, 30)
    rig.proceed.set()
    async with asyncio.timeout(2):
        while session.phase != "paused":
            await asyncio.sleep(0)
    rig.element.click.assert_not_awaited()
    await control(session, "release", ticket, 30)
    await until(rig, "completed")
    rig.element.click.assert_awaited_once()
    assert rig.driver.running[rig.env] is session and not session.stopping


async def test_redirect_during_resolution_cannot_click_a_different_document(
    rig, monkeypatch
):
    register(monkeypatch, rig.env, {"click": "go"})

    async def replace(**_):
        rig.page.url = "https://another.example.test/"
        return rig.element

    rig.target.element_handle.side_effect = replace
    await rig.api.dispatch(RUN, BODY, SCOPE)
    assert (await until(rig, "failed"))["error"] == "window_changed"
    rig.element.click.assert_not_awaited()
    rig.element.dispose.assert_awaited_once()
    assert not rig.driver.running


@pytest.mark.parametrize(
    "failure", [RuntimeError("sensitive diagnostic"), Error("private text", 403)]
)
async def test_failure_after_start_is_redacted_and_releases_the_page(rig, failure):
    rig.target.wait_for.side_effect = failure
    started = await rig.api.dispatch(RUN, BODY, SCOPE)
    assert await until(rig, "failed") == {
        **started,
        "state": "failed",
        "error": "operation_failed",
    }
    assert not rig.driver.running


@pytest.mark.parametrize("mode", ["temporary", "resident"])
async def test_launch_failure_never_returns_a_success_acknowledgment(rig, mode):
    rig.driver.configure(rig.env, mode=mode)
    rig.page.wait_for_load_state.side_effect = RuntimeError("sensitive diagnostic")
    assert await handle(rig.api, RUN, BODY, SCOPE, False) == (
        {"success": False, "code": "operation_failed", "msg": "operation_failed"},
        200,
    )
    assert not rig.driver.running


@pytest.mark.parametrize(
    "value",
    [
        "{",
        "[]",
        "{} " * 30000,
        '{"t": {}, "t": {}}',
        '{"t": {"browserId":"a","browserId":"b","url":"https://qa.example.test/","steps":[{"waitMs":10}]}}',
        {"browserId": "../a"},
        {"browserId": "b", "script": "test"},
        {"url": "file:///not-allowed"},
        {"url": "https://user@example.test/"},
        {"steps": []},
        {"steps": [{"waitMs": 1}] * 33},
        {"steps": [{"waitMs": True}]},
        {"steps": [{"waitMs": 30001}]},
        {"steps": [{"waitFor": "css=button"}]},
        {"steps": [{"click": ""}]},
        {"steps": [{"assertTitle": 12}]},
        {"steps": [{"waitMs": 1, "click": "go"}]},
        {"steps": [{"command": "demo"}]},
    ],
    ids=lambda value: str(value)[:60],
)
def test_bad_registration_fails_closed(monkeypatch, value):
    if isinstance(value, dict):
        value = json.dumps(
            {
                "sample": {
                    "browserId": "b",
                    "url": URL,
                    "steps": [{"waitMs": 1}],
                    **value,
                }
            }
        )
    monkeypatch.setenv("BB_RPA_TASKS", value)
    with pytest.raises(Error, match="invalid_rpa_tasks"):
        _plans()


async def test_guarded_stop_is_idempotent_and_cannot_cancel_a_later_run(rig):
    no_run = {**BODY, "ifRunId": "b" * 32}
    with pytest.raises(Error, match="instance_changed"):
        await rig.api.dispatch(STOP, no_run, SCOPE)
    first = await rig.api.dispatch(RUN, BODY, SCOPE)
    payload = {**BODY, "ifRunId": first["runId"]}
    matching = {**first, "state": "stopped"}
    assert await asyncio.gather(
        *(rig.api.dispatch(STOP, payload, SCOPE) for _ in range(2))
    ) == [matching, matching]
    assert await rig.api.dispatch(STOP, payload, SCOPE) == matching

    second = await rig.api.dispatch(RUN, BODY, SCOPE)
    assert second["runId"] != first["runId"]
    denied, _ = await handle(rig.api, STOP, payload, ["other"], False)
    assert denied["code"] == "not_found"
    stale, status = await handle(rig.api, STOP, payload, SCOPE, False)
    assert status == 200 and stale == {
        "success": False,
        "code": "instance_changed",
        "msg": "instance_changed",
    }
    assert await rig.api.dispatch(STATUS, BODY, SCOPE) == second
    assert not rig.driver.running[rig.env].stopping
    assert await rig.api.dispatch(STOP, BODY, SCOPE) == {**second, "state": "stopped"}


async def test_invalid_run_guards_never_fall_back_to_unconditional_stop(rig):
    current = await rig.api.dispatch(RUN, BODY, SCOPE)
    for bad in (
        None,
        1,
        [],
        {},
        True,
        "",
        "a" * 31,
        "a" * 33,
        "A" * 32,
        "z" * 32,
        "a" * 32 + "\n",
    ):
        with pytest.raises(Error, match="invalid_id"):
            await rig.api.dispatch(STOP, {**BODY, "ifRunId": bad}, SCOPE)
    for path in RUN, STATUS:
        with pytest.raises(Error, match="invalid_request"):
            await rig.api.dispatch(path, {**BODY, "ifRunId": current["runId"]}, SCOPE)
    assert await rig.api.dispatch(STATUS, BODY, SCOPE) == current


async def test_disconnected_stop_preserves_in_flight_cleanup_and_receipt(rig):
    current = await rig.api.dispatch(RUN, BODY, SCOPE)
    payload = {**BODY, "ifRunId": current["runId"]}
    session = rig.driver.running[rig.env]
    entered, release = asyncio.Event(), asyncio.Event()

    async def cleanup():
        entered.set()
        await release.wait()

    session.stack.push_async_callback(cleanup)
    request = asyncio.create_task(rig.api.dispatch(STOP, payload, SCOPE))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        assert await rig.api.dispatch(STATUS, BODY, SCOPE) == {
            **current,
            "state": "stopping",
        }
        with pytest.raises(Error, match="environment_busy"):
            await rig.api.dispatch(RUN, BODY, SCOPE)
        assert not session.closed.is_set()
    finally:
        release.set()
    assert await rig.api.dispatch(STOP, payload, SCOPE) == {
        **current,
        "state": "stopped",
    }
    assert session.closed.is_set() and not rig.driver.running


async def test_stdio_stop_can_release_a_full_queue_and_cancel_joins_startup(
    rig, monkeypatch
):
    from boringbrowser import __main__ as cli

    async def blocked(*_):
        rig.entered.set()
        await rig.proceed.wait()

    monkeypatch.setattr(Session, "_open", blocked)
    monkeypatch.setattr(cli, "_MAX_CALLS", 1)
    reader, replies = asyncio.StreamReader(), asyncio.Queue()

    def send(**frame):
        reader.feed_data(json.dumps(frame).encode() + b"\n")

    async with asyncio.timeout(3):
        worker = asyncio.create_task(
            cli._stdio_requests(rig.api, reader, replies.put_nowait)
        )
        try:
            send(requestId=1, path=RUN, data=BODY)
            await rig.entered.wait()
            run = await rig.api.dispatch(STATUS, BODY, "*")
            send(requestId=2, path=STATUS, data=BODY)
            assert await replies.get() == {
                "requestId": 2,
                "success": False,
                "code": "driver_busy",
            }
            send(requestId=3, path=STOP, data={**BODY, "ifRunId": run["runId"]})
            results = [(await replies.get()) for _ in range(2)]
            by_id = {result["requestId"]: result for result in results}
            assert by_id[1]["code"] == "task_ended"
            assert by_id[3]["data"] == {**run, "state": "stopped"}
            assert not rig.driver.running and not rig.driver._opening

            rig.entered.clear()
            send(requestId=4, path=RUN, data=BODY)
            await rig.entered.wait()
            send(cancel=4)
            cancelled = await until(rig, "stopped")
            assert cancelled["runId"] != run["runId"]
            assert not rig.driver.running and not rig.driver._opening
        finally:
            reader.feed_eof()
            await worker
        assert replies.empty()


async def test_http_disconnects_during_start_and_stop_keep_the_same_run(rig):
    from test_abandoned_starts import gateway
    from test_gateway import unix_service

    from boringbrowser import Client
    from boringbrowser.server import unix_app

    starting, ready, closing, release = (asyncio.Event() for _ in range(4))

    async def loading(*_, **__):
        starting.set()
        await ready.wait()

    async def cleanup():
        closing.set()
        await release.wait()

    async def disconnect(client, path, entered, **options):
        request = asyncio.create_task(client.call(path, **BODY, **options))
        try:
            await entered.wait()
        finally:
            request.cancel()
            await asyncio.gather(request, return_exceptions=True)
        assert request.cancelled()

    rig.page.wait_for_load_state.side_effect = loading
    app = unix_app(rig.api, {"qa": SCOPE})
    async with asyncio.timeout(5), unix_service(app) as sock:
        try:
            async with gateway(sock) as url, Client(url, "qa") as client:
                await disconnect(client, RUN, starting)
            async with gateway(sock) as url, Client(url, "qa") as client:
                launch = await client.call(STATUS, **BODY)
                assert launch["state"] == "starting"
                ready.set()
                await rig.entered.wait()
                session = rig.driver.running[rig.env]
                session.stack.push_async_callback(cleanup)
                run = await client.call(STATUS, **BODY)
                assert run == {**launch, "state": "running"}
                await disconnect(client, STOP, closing, ifRunId=run["runId"])
            async with gateway(sock) as url, Client(url, "qa") as client:
                assert await client.call(STATUS, **BODY) == {**run, "state": "stopping"}
                release.set()
                final = await client.call(STOP, **BODY, ifRunId=run["runId"])
                assert final == {**run, "state": "stopped"}
                assert session.closed.is_set() and not rig.driver.running
        finally:
            ready.set()
            release.set()


async def test_repeat_stop_waits_for_queued_completion_callback():
    from functools import partial

    from boringbrowser import bit_rpa

    run = bit_rpa._Run("default", state="stopping")
    ready = asyncio.get_running_loop().create_future()
    ready.set_result({})
    task = run.task = asyncio.create_task(asyncio.Event().wait())
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # A retry can arrive between task termination and callback delivery.
    task.add_done_callback(partial(bit_rpa._done, run, ready))
    async with asyncio.timeout(1):
        await bit_rpa._stop(run)
    assert run.task is None and run.state == "stopped"
