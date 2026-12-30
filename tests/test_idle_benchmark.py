# SPDX-License-Identifier: GPL-3.0-only
import json
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from tools import idle_benchmark as bench


@pytest.mark.parametrize(
    "rounds,seconds", [(0, 1), (1, 0), (1, float("nan")), (1, float("inf"))]
)
async def test_reject_invalid_parameters(rounds, seconds):
    with pytest.raises(ValueError):
        await bench.run(rounds, seconds)


@pytest.mark.measure
async def test_real_release_and_relaunch(capsys):
    assert await bench.main(["--rounds", "1", "--idle-seconds", "0.1"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] and result["success"] == 1
    (row,) = result["samples"]
    assert row["running"]["ready_ms"] > 0 and row["restarted"]["ready_ms"] > 0
    assert row["elapsed_ms"] > row["idle_wait_ms"] >= 90
    assert row["cpu_ms"] >= 0
    if sys.platform == "linux":
        assert row["closed"]["processes"] > row["idle"]["processes"]
    else:
        assert row["released_mib"] is result["released_mib"] is None


@pytest.mark.parametrize("remaining", [0, 1, None])
async def test_checks_controller_exit_and_paired_pss(monkeypatch, remaining):
    snapshots = iter([20, 300, 120.5, 20.1, 301, 20, 300, None, 20, 300])
    pid = os.getpid()

    def snapshot(roots, memory):
        assert roots == [pid] and memory
        pss = next(snapshots)
        tree = {(pid, 1): 0}
        if pss is None or pss > 21:
            tree[43, 7] = 0
        return tree, pss, int(pss is None), 0

    async def launch(driver, row, stage):
        bench.sample(row, stage)
        if stage == "running":
            driver.pw = object()
            bench.asyncio.get_running_loop().call_soon(setattr, driver, "pw", None)
        return "synthetic"

    monkeypatch.setattr(bench, "snapshot", snapshot)
    monkeypatch.setattr(bench, "load", launch)
    exited = AsyncMock(return_value=remaining)
    monkeypatch.setattr(bench, "wait_for_exit", exited)
    result = await bench.run(rounds=2)
    exited.assert_awaited_with({(43, 7)})
    if remaining != 0:
        assert result["failure"] == "ChildProcessError" and not result["ok"]
        assert "restarted" not in result["samples"][0]
        return
    first, second = result["samples"]
    assert first["released_mib"] == 100.4
    assert second["closed"]["pss_unreadable"] == 1
    assert second["released_mib"] is None
    assert result["released_mib"] == {"median": 100.4, "p95": 100.4}


async def test_failed_launch_stops_and_redacts(monkeypatch, capsys):
    fail = AsyncMock(side_effect=ValueError("synthetic-secret"))
    monkeypatch.setattr(bench.Driver, "launch", fail)
    assert await bench.main([]) == 1
    output = capsys.readouterr()
    assert "synthetic-secret" not in output.out + output.err
    result = json.loads(output.out)
    assert result["failure"] == "ValueError" and not result["ok"]
    assert result["success"] == 0 and result["rounds"] == 3
    fail.assert_awaited_once()
