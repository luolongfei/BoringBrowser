# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic proc trees and a real, isolated loopback session."""

import asyncio
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestServer

from boringbrowser import Client, Driver, Error, Session, resources
from boringbrowser.api import API
from boringbrowser.server import frontend, supervise

ROUTE = "/v1/instances/resources"


def process(root, pid, parent, birth, kb):
    path = root / str(pid)
    path.mkdir(exist_ok=True)
    (path / "stat").write_text(
        f"{pid} (test ) tree) S {parent} " + "0 " * 17 + str(birth)
    )
    if kb is not None:
        (path / "smaps_rollup").write_text(
            f"Rss: 4096 kB\nPss: {kb} kB\nPss_Anon: 55 kB\n"
        )


def test_tree_is_scoped_and_never_returns_partial_pss(tmp_path, monkeypatch):
    monkeypatch.setattr(resources, "sys", SimpleNamespace(platform="linux"))
    process(tmp_path, 1, 0, 9, 2048)
    process(tmp_path, 3, 1, 11, 4096)
    process(tmp_path, 4, 1, 46, 1024)
    process(tmp_path, 5, 4, 51, 256)
    process(tmp_path, 7, 5, 52, 128)
    assert resources.process_start(4, tmp_path) == 46
    assert resources.process_start(22, tmp_path) is None
    before, pss, missing, _ = resources.snapshot([4], True, tmp_path, expected=(4, 46))
    assert before == {(4, 46): 0, (5, 51): 0, (7, 52): 0}
    assert pss == 1.38 and missing == 0
    process(tmp_path, 8, 5, 59, None)
    after, pss, missing, _ = resources.snapshot([4], True, tmp_path)
    assert pss is None and missing == 1
    assert resources.cpu_percent(before, after, 1) is None
    process(tmp_path, 4, 1, 60, 99)
    assert resources.snapshot([4], True, tmp_path, expected=(4, 46))[:3] == (
        None,
        None,
        None,
    )
    assert resources.snapshot([9], True, tmp_path)[:3] == (None, None, None)


@pytest.mark.parametrize("reading", [4, 5])
def test_root_replaced_during_memory_read(tmp_path, monkeypatch, reading):
    monkeypatch.setattr(resources, "sys", SimpleNamespace(platform="linux"))
    process(tmp_path, 4, 1, 46, 1024)
    process(tmp_path, 5, 4, 51, 256)
    read = Path.read_bytes

    def replace_root(path):
        data = read(path)
        if path == tmp_path / str(reading) / "smaps_rollup":
            process(tmp_path, 4, 1, 60, 99)
        return data

    monkeypatch.setattr(Path, "read_bytes", replace_root)
    result = resources.snapshot([4], True, tmp_path, expected=(4, 46))
    assert result[:3] == (None, None, None)


def test_cpu_percent_is_per_core(monkeypatch):
    monkeypatch.setattr(resources.os, "sysconf", lambda _: 100)
    key = 7, 100
    assert resources.cpu_percent({key: 44}, {key: 104}, 0.5) == 120
    assert resources.cpu_percent({key: 44}, {key: 44}, 0.5) == 0
    assert resources.cpu_percent({key: 44}, {key: 104}, 0) is None
    assert resources.cpu_percent({key: 44}, {key: 2}, 0.5) is None


async def test_unavailable_or_replaced_before_sample(monkeypatch):
    closed = asyncio.Event()
    with pytest.raises(Error, match="resources_unavailable") as exc:
        await resources.sample(4, None, closed)
    assert exc.value.status == 422
    monkeypatch.setattr(
        resources, "snapshot", lambda *args, **kw: ({(4, 3): 1}, None, 0, 1)
    )
    with pytest.raises(Error, match="resources_unavailable"):
        await resources.sample(4, 2, closed)
    closed.set()
    with pytest.raises(Error, match="not_running"):
        await resources.sample(4, 3, closed)


@pytest.fixture
async def measured(tmp_path, monkeypatch):
    async def ready(*_):
        pass

    async def opened(self, *_):
        self.pid = 41
        self._pid_start = 5
        self.phase = "running"

    monkeypatch.setattr(Driver, "_ensure_runtime", ready)
    monkeypatch.setattr(Session, "_open", opened)
    async with Driver(tmp_path, idle_seconds=3) as driver:
        api = API(driver, None)
        session = await driver.launch(driver.configure(mode="resident"))
        yield api, session, {"id": session.env, "instanceId": session.id}


async def test_scoped_sample_and_coalescing(measured, monkeypatch):
    api, session, ref = measured
    release = asyncio.Event()
    entered = asyncio.Event()
    calls = []

    async def sample(pid, birth, closed):
        calls.append((pid, birth))
        entered.set()
        await release.wait()
        return {"pssMiB": 12.5, "processes": 4, "sampleMs": 502, "cpuPercent": 0.0}

    monkeypatch.setattr(resources, "sample", sample)
    await api.dispatch("/v1/instances", {}, "*")
    await api.dispatch("/v1/environments/detail", {"id": session.env}, "*")
    for payload, scope, error in [
        (ref, ["private"], "not_found"),
        ({"id": session.env}, "*", "invalid_request"),
        ({**ref, "pid": 41}, "*", "invalid_request"),
        ({**ref, "instanceId": "stale"}, "*", "instance_changed"),
    ]:
        with pytest.raises(Error, match=error):
            await api.dispatch(ROUTE, payload, scope)
    assert not calls
    first = asyncio.create_task(session.resources())
    await asyncio.wait_for(entered.wait(), 2)
    second = asyncio.create_task(api.dispatch(ROUTE, ref, ["default"]))
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    result = await second
    assert result == {
        **ref,
        "processes": 4,
        "pssMiB": 12.5,
        "sampleMs": 502,
        "cpuPercent": 0.0,
    }
    assert calls == [(41, 5)]
    assert await session.resources() == result
    assert len(calls) == 2
    assert session._probe is session._probe_id is None


async def test_failed_probe_releases_request_context(measured):
    api, session, ref = measured
    session._pid_start = None
    with pytest.raises(Error, match="resources_unavailable"):
        await api.dispatch(ROUTE, ref, "*")
    assert session._probe is session._probe_id is None


async def test_cancelled_reader_does_not_clear_next_probe(measured, monkeypatch):
    _, session, _ = measured
    started = asyncio.Queue()

    async def sample(*_):
        release = asyncio.Event()
        started.put_nowait((asyncio.current_task(), release))
        await asyncio.wait_for(release.wait(), 2)
        return {}

    monkeypatch.setattr(resources, "sample", sample)
    first = asyncio.create_task(session.resources())
    old, release_old = await asyncio.wait_for(started.get(), 2)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    session.id = "next"
    second = asyncio.create_task(session.resources())
    new, release_new = await asyncio.wait_for(started.get(), 2)
    try:
        release_old.set()
        await old
        assert session._probe is new and session._probe_id == "next"
    finally:
        release_new.set()
        await second
    assert session._probe is session._probe_id is None


@pytest.mark.parametrize("close", [False, True])
async def test_drop_sample_after_task_expires(measured, monkeypatch, close):
    api, session, ref = measured

    async def replace(*_):
        if close:
            await session.stop()
        else:
            session.id = "another-task"
        return {}

    monkeypatch.setattr(resources, "sample", replace)
    with pytest.raises(Error, match="not_running" if close else "instance_changed"):
        await api.dispatch(ROUTE, ref, "*")


async def test_remote_sampler_without_web(tmp_path):
    with tempfile.TemporaryDirectory(prefix="bb-measure-", dir="/tmp") as folder:
        sock = Path(folder) / "driver.sock"
        async with (
            supervise(tmp_path, sock, {"test": "*"}, port=0),
            TestServer(frontend(sock)) as server,
            Client(server.make_url("/"), "test") as client,
        ):
            env = await client.create(mode="temporary")
            async with client.task(env["id"]) as session:
                await session.page.set_content("<h1>test</h1>")
                if sys.platform == "linux":
                    data = await session.resources()
                    assert data["instanceId"] == session.info["instanceId"]
                    assert data["id"] == env["id"]
                    assert data["processes"] >= 1 and data["sampleMs"] >= 490
                    assert data["pssMiB"] is None or data["pssMiB"] > 0
                    assert data["cpuPercent"] is None or data["cpuPercent"] >= 0
                else:
                    with pytest.raises(Error, match="resources_unavailable") as exc:
                        await session.resources()
                    assert exc.value.status == 422
                assert await session.page.inner_text("h1") == "test"
            with pytest.raises(Error, match="not_running"):
                await client.resources(session.info)
