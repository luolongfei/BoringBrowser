# SPDX-License-Identifier: GPL-3.0-only
"""Offline resident reuse, measurement boundaries and sanitized failures."""

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from tools import resident_benchmark as bench


@pytest.mark.parametrize(
    "args",
    [
        ["--count", "0"],
        ["--count", "5"],
        ["--cycles", "-1"],
        ["--iterations", "0"],
        ["--interval", "nan"],
        ["--interval", "inf"],
        ["--interval", "-1"],
        ["--cycles", "1000", "--iterations", "60", "--interval", "1"],
    ],
)
async def test_reject_unbounded_work_before_launch(monkeypatch, args):
    driver = Mock()
    monkeypatch.setattr(bench, "Driver", driver)
    with pytest.raises(SystemExit) as error:
        await bench.main(args)
    assert error.value.code == 2
    driver.assert_not_called()


@pytest.mark.measure
async def test_live_offline_reuse(monkeypatch, capsys):
    monkeypatch.setenv(bench.SWITCH, "1")
    args = ["--count", "2", "--cycles", "2", "--iterations", "2", "--interval", "0"]
    assert await bench.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["mode"] == "compact" and os.environ[bench.SWITCH] == "1"
    assert result["ok"] and not result["failures"]
    assert result["attempts"] == result["success"] == 4
    assert result["refreshes"] == 8 and result["screenshots"] == 4
    assert result["success_rate"] == 1 and result["chromium"]
    assert result["leftovers"]["instances"] == 0
    assert result["leftovers"]["processes"] in (0, None)
    assert [sample["cycle"] for sample in result["samples"]] == [1, 2]
    for row in result["samples"]:
        assert row["roundtrip_ms"]["p95"] >= row["roundtrip_ms"]["median"] >= 0
        assert row["active"]["sample_seconds"] > 0
        if sys.platform != "linux":
            assert not result["metrics_complete"]
            assert row["active"]["cpu_percent"] is None
            assert row["active"]["node_cpu_percent"] is None
            assert row["retained"]["pss_mib"] is row["retained"]["node_pss_mib"] is None


@pytest.mark.measure
async def test_partial_run_closes_resident_and_redacts_errors(monkeypatch, capsys):
    launch = bench.launch
    owners = []
    roots = []

    async def capture(driver, index):
        roots.append(driver.store.root)
        session, identity = await launch(driver, index)
        owners.append(session)
        return session, identity

    monkeypatch.setattr(bench, "launch", capture)
    monkeypatch.setattr(
        bench, "exercise", AsyncMock(side_effect=[[0.5], ValueError("private-data")])
    )
    args = ["--cycles", "3", "--iterations", "1", "--interval", "0"]
    assert await bench.main(args) == 1
    output = capsys.readouterr()
    assert "private-data" not in output.out + output.err
    result = json.loads(output.out)
    assert not result["ok"] and not result["metrics_complete"]
    assert result["attempts"] == 2 and result["success"] == 1
    assert result["failures"] == [{"stage": "cycle_2", "reason": "ValueError"}]
    assert len(result["samples"]) == 1
    (owner,) = owners
    assert owner.closed.is_set() and not owner.routes
    assert not roots[0].exists()


@pytest.mark.parametrize(
    "failure",
    ["ResidentChanged", "UnreleasedContext", "UnreleasedRoute", "UnreleasedListener"],
)
async def test_retention_invariants(failure):
    page = SimpleNamespace(content=AsyncMock(return_value="original"))
    context = SimpleNamespace(pages=[page])
    session = SimpleNamespace(
        env="local",
        id="resident",
        pid=41,
        page=page,
        context=context,
        contexts={"default": context},
        browser=SimpleNamespace(contexts=[context]),
        routes={},
        closed=asyncio.Event(),
        finish=AsyncMock(),
    )
    driver = SimpleNamespace(running={"local": session}, tasks=set())
    listener = Mock()
    listener.is_serving.return_value = failure == "UnreleasedListener"
    if failure == "ResidentChanged":
        page.content.return_value = "changed"
    elif failure == "UnreleasedContext":
        session.browser.contexts.append(object())
    elif failure == "UnreleasedRoute":
        session.routes["stale"] = object()
    owners = [(session, ("resident", 41, page, "original"))]
    with pytest.raises(bench.CheckFailed, match=failure):
        await bench.verify(driver, owners, [listener])


async def test_reject_bad_render_or_image():
    page = AsyncMock()
    page.evaluate.return_value = []
    with pytest.raises(bench.CheckFailed, match="UnexpectedDOM"):
        await bench.exercise(page, 1, 0)
    page.evaluate.return_value = [f"Row {i} | {(i + 1) % 100}" for i in range(200)]
    page.screenshot.return_value = b"not an image"
    with pytest.raises(bench.CheckFailed, match="InvalidJPEG"):
        await bench.exercise(page, 1, 0)


def test_browser_tree_separate_from_node_and_pid_reuse(monkeypatch):
    node = (22, 2)
    session = SimpleNamespace(pid=33, _pid_start=3)
    tree = {(33, 3): 10, (44, 4): 5}
    observed = set()
    sample = Mock(return_value=(tree, 21.5, 0, 1.5))
    stat = Mock(return_value=(os.getpid(), 2, 8))
    monkeypatch.setattr(bench, "snapshot", sample)
    monkeypatch.setattr(bench.os, "sysconf", lambda _: 100)
    monkeypatch.setattr(bench, "proc_stat", stat)
    monkeypatch.setattr(bench, "controller_pss", lambda identity: 4.0)
    ticks, row = bench.read([session], node, observed)
    sample.assert_called_once_with([33], memory=True)
    assert ticks == (tree, {node: 8}, 1.5)
    assert row["pss_mib"] == 21.5 and row["node_pss_mib"] == 4.0
    assert row["processes"] == 2 and observed == set(tree)
    assert row["node_cpu_ms"] == 80
    # Both PIDs now belong to different process generations.
    stat.return_value = (os.getpid(), 9, 25)
    sample.return_value = ({(33, 99): 5}, 90, 0, 2.5)
    ticks, row = bench.read([session], node, observed)
    assert ticks == (None, None, 2.5)
    assert all(value is None for value in row.values())
    assert observed == set(tree)


@pytest.mark.parametrize("missing,left", [(0, 0), (1, 0), (0, 1)])
async def test_linux_cpu_windows_and_cleanup_status(monkeypatch, missing, left):
    root, node, browser = (os.getpid(), 1), (22, 2), (33, 3)
    proc = Mock(
        side_effect=[
            ({root: 0}, None, None, 0),
            ({root: 1, node: 0}, None, None, 1),
            ({browser: 1}, 12, 0, 2),
            ({browser: 2}, None, 0, 3),
            ({browser: 32}, None if missing else 20, missing, 4),
            ({browser: 33}, 15, 0, 5),
        ]
    )
    driver = AsyncMock()
    driver.running = {}
    driver.executable = None
    session = AsyncMock()
    session.pid, session._pid_start = browser
    session.browser.version = "test"
    session.routes = {"child": Mock()}
    shutdown = AsyncMock(return_value=left)
    monkeypatch.setattr(bench, "Driver", lambda *args, **kwargs: driver)
    monkeypatch.setattr(bench, "node_version", lambda: "test")
    monkeypatch.setattr(bench, "launch", AsyncMock(return_value=(session, None)))
    monkeypatch.setattr(bench, "verify", AsyncMock())
    monkeypatch.setattr(bench, "exercise", AsyncMock(return_value=[2.0]))
    monkeypatch.setattr(bench, "snapshot", proc)
    monkeypatch.setattr(bench, "controller_pss", lambda _: 5)
    monkeypatch.setattr(bench.os, "sysconf", lambda _: 100)
    monkeypatch.setattr(
        bench, "controller_ticks", Mock(side_effect=[{node: n} for n in (1, 2, 9, 10)])
    )
    monkeypatch.setattr(bench, "wait_for_exit", shutdown)
    result = await bench.run(cycles=1, iterations=1)
    shutdown.assert_awaited_once_with({node, browser})
    active = result["samples"][0]["active"]
    assert active["cpu_percent"] == 30
    assert active["node_cpu_percent"] == 7
    assert active["pss_unreadable"] == missing
    assert result["ok"] == (left == 0)
    assert result["metrics_complete"] == (not missing and not left)
    if left:
        assert result["failures"] == [
            {"stage": "cleanup", "reason": "CleanupIncomplete"}
        ]
