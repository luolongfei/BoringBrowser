# SPDX-License-Identifier: GPL-3.0-only
"""Admin-only resource pages using synthetic sessions and counters."""

import asyncio
import tempfile
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from boringbrowser import Driver, Error, Session, resources
from boringbrowser.api import API
from boringbrowser.server import frontend, supervise
from boringbrowser.settings import new_id

PATH = "/v1/console/resources"
SECRET = "synthetic-private-field"
USAGE = {"processes": 4, "pssMiB": 8.5, "cpuPercent": 0.0, "sampleMs": 503}


def running(api, phase="running"):
    driver = api.driver
    ident = driver.configure(mode="resident", account={"password": SECRET})
    p = driver.store.data["profiles"][ident]
    session = Session(driver, p, "resident", "fixed", None)
    session.phase = phase
    session.pid = 100 + len(driver.running)
    session._pid_start = 42
    driver.running[ident] = session
    return session


def ref(session):
    return {"id": session.env, "instanceId": session.id}


@pytest.fixture
async def api(tmp_path):
    driver = Driver(tmp_path)
    try:
        yield API(driver, None)
    finally:
        await driver.close()


@pytest.fixture(autouse=True)
def probes(monkeypatch):
    calls = []

    async def sample(pid, *_):
        calls.append(pid)
        return {**USAGE, "pid": pid, "ws": SECRET, "account": SECRET}

    monkeypatch.setattr(resources, "sample", sample)
    return calls


@pytest.mark.parametrize(
    "scope,admin", [("*", False), (["default"], False), (["default"], True)]
)
async def test_only_unrestricted_admin(api, probes, scope, admin):
    for payload in ({"items": [ref(running(api))]}, {}):
        with pytest.raises(Error, match="forbidden") as denied:
            await api.dispatch(PATH, payload, scope, admin)
        assert denied.value.status == 403
    assert not probes


async def test_validate_entire_page_before_sampling(api, probes):
    first = ref(running(api))
    other = {"id": new_id(), "instanceId": new_id()}
    invalid = [
        None,
        [],
        {},
        {"items": []},
        {"items": first},
        {"items": [first], "pid": 100},
        {"items": [first, {**first, "instanceId": new_id()}]},
        {
            "items": [
                first,
                *[{"id": new_id(), "instanceId": new_id()} for _ in range(12)],
            ]
        },
    ]
    bad_items = [
        None,
        [],
        {},
        {"id": other["id"]},
        {"instanceId": other["instanceId"]},
        {**other, "extra": SECRET},
    ]
    for key in first:
        bad_items.extend(
            {**other, key: value} for value in (None, 0, [], {}, "", "bad/id", "a" * 65)
        )
    invalid.extend({"items": [first, item]} for item in bad_items)
    for payload in invalid:
        with pytest.raises(Error, match="invalid_request") as rejected:
            await api.dispatch(PATH, payload, "*", True)
        assert rejected.value.status == 400
    assert not probes and api.driver._sampler is None
    items = [first, *[ref(running(api)) for _ in range(11)]]
    assert await api.dispatch(PATH, {"items": items}, "*", True) == [
        {**item, **USAGE} for item in items
    ]
    assert len(set(probes)) == 12


async def test_partial_results_keep_identity_order_and_hide_errors(api, monkeypatch):
    ok, stale, bad, failed, missing, unreadable = [running(api) for _ in range(6)]
    paused = running(api, "paused")
    stopped = running(api)
    await stopped.stop()
    absent = {"id": new_id(), "instanceId": new_id()}
    old = {**ref(stale), "instanceId": new_id()}
    partial = {**USAGE, "pssMiB": None, "cpuPercent": None}

    async def sample(pid, *_):
        if pid == bad.pid:
            raise Error(SECRET, 502)
        if pid == failed.pid:
            raise RuntimeError(SECRET)
        if pid == missing.pid:
            return {"processes": 2}
        if pid == unreadable.pid:
            raise Error("resources_unavailable", 422)
        if pid == paused.pid:
            return partial
        return {**USAGE, "ws": SECRET}

    monkeypatch.setattr(resources, "sample", sample)
    errors = [
        (absent, "not_found"),
        (old, "instance_changed"),
        (ref(stopped), "not_running"),
        (ref(running(api, "starting")), "not_running"),
        (ref(running(api, "stopping")), "not_running"),
        *(
            (ref(s), "resources_unavailable")
            for s in (bad, failed, missing, unreadable)
        ),
    ]
    items = [ref(ok), *(item for item, _ in errors), ref(paused)]
    assert await api.dispatch(PATH, {"items": items}, "*", True) == [
        {**ref(ok), **USAGE},
        *({**item, "code": code} for item, code in errors),
        {**ref(paused), **partial},
    ]


async def test_non_numeric_or_non_finite_counters_are_not_exposed(api, monkeypatch):
    invalid = [
        {"processes": True},
        {"processes": 0},
        {"pssMiB": -1.0},
        {"cpuPercent": False},
        {"sampleMs": -1},
        {"pssMiB": SECRET},
        {"cpuPercent": float("nan")},
        {"cpuPercent": float("inf")},
    ]
    sessions = [running(api) for _ in invalid]
    overrides = {s.pid: fields for s, fields in zip(sessions, invalid)}

    async def sample(pid, *_):
        return {**USAGE, **overrides[pid]}

    monkeypatch.setattr(resources, "sample", sample)
    items = [ref(s) for s in sessions]
    assert await api.dispatch(PATH, {"items": items}, "*", True) == [
        {**item, "code": "resources_unavailable"} for item in items
    ]


@pytest.mark.parametrize("stopped", [True, False])
async def test_recheck_early_result_while_another_reader_is_pending(
    api, monkeypatch, stopped
):
    fast, slow = running(api), running(api)
    first, second = ref(fast), ref(slow)
    started, ready = asyncio.Event(), asyncio.Event()
    original = fast.resources

    async def read():
        result = await original()
        ready.set()
        return result

    async def sample(pid, *_):
        if pid == slow.pid:
            started.set()
            await ready.wait()
            if stopped:
                await fast.stop()
            else:
                fast.id = new_id()
        else:
            await started.wait()
        return USAGE

    monkeypatch.setattr(fast, "resources", read)
    monkeypatch.setattr(resources, "sample", sample)
    async with asyncio.timeout(2):
        rows = await api.dispatch(PATH, {"items": [first, second]}, "*", True)
    assert rows == [
        {**first, "code": "not_running" if stopped else "instance_changed"},
        {**second, **USAGE},
    ]


@pytest.fixture
async def gateways(tmp_path, monkeypatch):
    for variable in ("BB_DESKTOP", "BB_TLS_CERT", "BB_SECURE_COOKIE"):
        monkeypatch.delenv(variable, raising=False)
    with tempfile.TemporaryDirectory(dir="/tmp") as directory:
        root = Path(directory)
        (root / "assets").mkdir()
        socket = root / "run" / "driver.sock"
        async with (
            supervise(tmp_path, socket, {"fixture": "*"}, port=0) as api,
            TestClient(
                TestServer(frontend(socket, root, SECRET)),
                headers={"X-BB-Request": "1"},
            ) as ui,
            TestClient(
                TestServer(frontend(socket)),
                headers={"X-Api-Key": "fixture", "X-Internal-Admin": "1"},
            ) as client,
        ):
            yield api, ui, client


async def test_loopback_gateways_never_grant_console_access_or_cdp(gateways, probes):
    api, ui, client = gateways
    session = running(api)
    item = ref(session)
    body = {"items": [item]}
    path = "/api" + PATH
    assert (await ui.post(path, json=body)).status == 401
    denied = await client.post(PATH, json=body)
    assert denied.status == 403 and (await denied.json())["code"] == "forbidden"
    assert (await ui.post("/api/login", json={"password": SECRET})).status == 200
    malformed = await ui.post(path, json={**body, "admin": True})
    assert (
        malformed.status == 400
        and (await malformed.json())["code"] == "invalid_request"
    )
    assert not probes
    result = await ui.post(path, json=body)
    assert result.status == 200 and result.headers["Cache-Control"] == "no-store"
    assert await result.json() == {"success": True, "data": [{**item, **USAGE}]}
    assert probes == [session.pid]
    assert not api.relay.tickets and not session.attachment_pending
    assert api.driver.pw is None


async def test_abandoned_console_preserves_shared_sdk_sample(gateways, monkeypatch):
    api, ui, client = gateways
    session = running(api)
    item = ref(session)
    started, joined, abandoned, release = (asyncio.Event() for _ in range(4))
    original = session.resources
    calls = []

    async def read():
        if started.is_set():
            joined.set()
        try:
            return await original()
        except asyncio.CancelledError:
            abandoned.set()
            raise

    async def sample(pid, *_):
        calls.append(pid)
        started.set()
        await release.wait()
        return USAGE

    monkeypatch.setattr(session, "resources", read)
    monkeypatch.setattr(resources, "sample", sample)
    assert (await ui.post("/api/login", json={"password": SECRET})).status == 200
    async with asyncio.timeout(5):
        try:
            batch = asyncio.create_task(ui.post("/api" + PATH, json={"items": [item]}))
            await started.wait()
            sdk = asyncio.create_task(client.post("/v1/instances/resources", json=item))
            await joined.wait()
            batch.cancel()
            with pytest.raises(asyncio.CancelledError):
                await batch
            await abandoned.wait()
            assert session._probe and not session._probe.done()
        finally:
            release.set()
        result = await sdk
    assert await result.json() == {"success": True, "data": {**item, **USAGE}}
    assert calls == [session.pid] and session._probe is None
