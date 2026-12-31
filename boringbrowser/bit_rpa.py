# SPDX-License-Identifier: GPL-3.0-only
"""Driver-owned browser checks. Requests supply task and optional run IDs."""

import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from ._lifecycle import protected, rollback
from ._wire_codes import PUBLIC_CODES
from .settings import Error, check, key_id, new_id, validate_start_url


@dataclass(slots=True)
class _Run:
    group: str
    id: str = field(default_factory=new_id)
    state: str = "starting"
    instance: str | None = None
    error: str | None = None
    task: asyncio.Task | None = None
    settled: asyncio.Event | None = None


@dataclass(slots=True, repr=False)
class _Plan:
    browser: str
    url: str
    steps: tuple
    latest: _Run | None = None


def _unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs))
    return obj


def _step(step):
    check(isinstance(step, dict) and len(step) == 1)
    action, value = next(iter(step.items()))
    if action in ("waitFor", "click"):
        key_id(value)  # A literal data-testid. Never accept selector expressions.
    elif action == "waitMs":
        check(type(value) is int and 1 <= value <= 30_000)
    elif action == "assertTitle":
        check(isinstance(value, str) and len(value) <= 256 and value.isprintable())
    else:
        raise Error("unsupported_field")
    return action, value


def _plans():
    raw = os.getenv("BB_RPA_TASKS") or "{}"
    try:
        check(len(raw.encode()) <= 65_536)
        definitions = json.loads(raw, object_pairs_hook=_unique)
        check(isinstance(definitions, dict) and len(definitions) <= 64)
        plans = {}
        for ident, item in definitions.items():
            check(
                isinstance(item, dict) and item.keys() == {"browserId", "url", "steps"}
            )
            url, steps = item["url"], item["steps"]
            validate_start_url(url)
            check(isinstance(steps, list) and 1 <= len(steps) <= 32)
            parts = urlsplit(url)
            if not parts.path:
                url = parts._replace(path="/").geturl()
            plans[key_id(ident)] = _Plan(
                key_id(item["browserId"]), url, tuple(map(_step, steps))
            )
        return plans
    except (Error, ValueError, RecursionError):
        raise Error("invalid_rpa_tasks", 503) from None


def _receipt(ident, plan, run):
    data = {"id": ident, "browserId": plan.browser, "state": "idle", "runId": None}
    if run is not None:
        data["runId"] = run.id
        data["state"] = run.state
        if run.instance is not None:
            data["instanceId"] = run.instance
        if run.error is not None:
            data["error"] = run.error
    return data


async def _step_on_page(page, session, current, action, value):
    if action == "waitFor":
        await page.get_by_test_id(value).wait_for(state="visible", timeout=30_000)
    elif action == "click":
        # An auto-retrying locator could resolve on a replacement document.
        element = await page.get_by_test_id(value).element_handle(timeout=30_000)
        try:
            current()
            await element.click(timeout=30_000)
        finally:
            await element.dispose()
    elif action == "assertTitle":
        check(await page.title() == value, "operation_failed", 409)
    else:
        try:
            await asyncio.wait_for(session.closed.wait(), value / 1000)
        except TimeoutError:
            return
        raise Error("task_ended", 409)


async def _execute(driver, ident, plan, run, get, ready):
    # Scope might have changed between acceptance and the first task turn.
    # Drop the request closure before any wait. Driver.launch reserves the
    # profile synchronously or rejects contention without joining a queue.
    check(get(plan.browser)["groupId"] == run.group, "not_found", 404)
    del get
    session = None

    def owned():
        return (
            driver.running.get(plan.browser) is session and session.id == run.instance
        )

    async def finish():
        # The protected cleanup runs in a fresh task. Recheck ownership there.
        if owned():
            if (
                not ready.done()
                and not session.connections
                and session.phase != "paused"
            ):
                # Even a resident launch has no caller yet if DOM readiness failed.
                await session.stop()
            else:
                await session.finish()

    def current():
        check(owned() and not session.stopping, "task_ended", 409)
        check(not page.is_closed() and page.url == plan.url, "window_changed", 409)

    try:
        async with asyncio.timeout(120):
            session = await driver.launch(
                plan.browser, ignore_urls=True, start_url=plan.url, wait_ms=0
            )
            run.instance = session.id
            page = session.page
            await page.wait_for_load_state("domcontentloaded", timeout=30_000)
            current()

        run.state = "running"
        ready.set_result(_receipt(ident, plan, run))
        for action, value in plan.steps:
            current()
            await session.checkpoint()
            current()
            async with asyncio.timeout(31):
                await _step_on_page(page, session, current, action, value)
            current()
    finally:
        if session is not None:
            await protected(finish())


def _failure(exc):
    # Never retain a traceback, page title, locator or user-supplied string.
    if (
        isinstance(exc, Error)
        and isinstance(exc.code, str)
        and exc.code in PUBLIC_CODES
        and type(exc.status) is int
        and 400 <= exc.status <= 599
    ):
        return Error(exc.code, exc.status)
    if isinstance(exc, TimeoutError):
        return Error("wait_timeout", 408)
    return Error("operation_failed", 502)


def _done(run, ready, task):
    # A stop can also cancel the task before its coroutine starts.
    run.task = None
    if task.cancelled():
        run.state = "stopped"
        error = Error("task_ended", 409)
    elif (failure := task.exception()) is not None:
        run.state = "failed"
        error = _failure(failure)
        run.error = error.code
    else:
        run.state = "completed"
        error = None
    if error is not None and not ready.done():
        ready.set_result(error)
    if run.settled is not None:
        run.settled.set()
        run.settled = None


async def _stop(run):
    task = run.task
    if task is not None:
        if not task.done() and run.state != "stopping":
            run.state = "stopping"
            task.cancel()
        # A completed task can still have _done queued. Join publication of
        # the final receipt, even on a retry. Cancelling a waiter cannot cancel
        # cleanup or target a later run with the same task ID.
        if run.settled is None:
            run.settled = asyncio.Event()
        await run.settled.wait()


async def dispatch_rpa(driver, path, data, get):
    check(path in ("/rpa/run", "/rpa/stop", "/v1/rpa/status"))
    check(isinstance(data, dict))
    if "ifRunId" in data:
        check(path == "/rpa/stop" and data.keys() == {"id", "ifRunId"})
        expected = data["ifRunId"]
        check(
            isinstance(expected, str) and re.fullmatch("[0-9a-f]{32}", expected),
            "invalid_id",
        )
    else:
        check(data.keys() == {"id"})
        expected = None
    ident = key_id(data["id"])
    check(getattr(driver, "_closing", None) is None, "driver_closed", 409)
    if getattr(driver, "_bit_rpa", None) is None:
        driver._bit_rpa = _plans()
    plan = driver._bit_rpa.get(ident)
    check(plan is not None, "not_found", 404)
    group = get(plan.browser)["groupId"]
    run = plan.latest
    if run is not None and run.group != group:
        check(run.task is None, "not_found", 404)
        run = None  # A moved profile doesn't carry its old group's receipt.

    if path != "/rpa/run":
        if expected is not None:
            check(run is not None and expected == run.id, "instance_changed", 409)
        if path == "/rpa/stop" and run is not None:
            await _stop(run)
        return _receipt(ident, plan, run)

    check(run is None or run.task is None, "environment_busy", 409)
    ready = asyncio.get_running_loop().create_future()
    run = _Run(group)
    plan.latest = run
    run.task = asyncio.create_task(_execute(driver, ident, plan, run, get, ready))
    run.task.add_done_callback(lambda task: _done(run, ready, task))
    try:
        result = await asyncio.shield(ready)
    except asyncio.CancelledError as exc:
        await rollback(_stop(run), exc)
        raise
    if isinstance(result, Error):
        raise result
    return result


async def close_rpa(driver):
    """Drain all jobs before Driver._shutdown tears down the controller."""
    plans = getattr(driver, "_bit_rpa", None)
    if plans:
        await asyncio.gather(*(_stop(p.latest) for p in plans.values() if p.latest))
    driver._bit_rpa = None
