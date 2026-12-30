# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the JSON contract without making any external requests."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

# The standalone pytest entry point does not add the repository root.
with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from tools import soak


def test_cpu_requires_matching_process_generations(monkeypatch):
    monkeypatch.setattr(soak.os, "sysconf", lambda _: 100)
    before = {(1, 23): 40, (2, 7): 50}
    assert soak.cpu_percent(before, {(1, 23): 60, (2, 7): 70}, 2) == 20
    assert soak.cpu_percent(before, before, 1) == 0
    for after in (None, {}, {(1, 23): 60}, {(1, 23): 60, (2, 8): 70}):
        assert soak.cpu_percent(before, after, 1) is None
    assert soak.cpu_percent(before, before, 0) is None


def test_leftovers_ignore_pid_reuse_and_missing_processes(tmp_path):
    path = tmp_path / "41"
    path.mkdir()
    # proc_stat fields after comm: state, ppid, ..., starttime.
    (path / "stat").write_text("41 (browser) S 1 " + "0 " * 17 + "123")
    assert soak.remaining_processes({(41, 123), (42, 123)}, tmp_path) == 1
    assert soak.remaining_processes({(41, 122)}, tmp_path) == 0
    assert soak.remaining_processes(set(), tmp_path) is None
    (path / "stat").write_text("invalid proc entry")
    assert soak.remaining_processes({(41, 123)}, tmp_path) is None


async def test_sampling_preserves_partial_pss_and_process_churn(monkeypatch):
    values = iter(
        [
            ({(1, 9): 10}, None, 0, 0.0),
            ({(1, 9): 40, (2, 3): 10}, None, 1, 1.0),
            ({(1, 9): 50, (2, 3): 20}, 12.34, 0, 2.0),
        ]
    )
    monkeypatch.setattr(soak, "snapshot", lambda *_, **kwargs: next(values))
    monkeypatch.setattr(soak.os, "sysconf", lambda _: 100)
    observed = set()
    samples = await soak.measure([SimpleNamespace(pid=1)], 2, observed)
    assert observed == {(1, 9), (2, 3)}
    assert samples[0]["pss_mib"] is None and samples[0]["pss_unreadable"] == 1
    assert samples[0]["cpu_percent"] is None
    assert samples[1]["pss_mib"] == 12.34 and samples[1]["cpu_percent"] == 20


async def test_failed_launch_is_sanitized(monkeypatch, capsys):
    async def fail(*args, **kwargs):
        raise ValueError("synthetic-secret")

    monkeypatch.setattr(soak.Driver, "launch", fail)
    assert await soak.main(["--count", "1", "--rounds", "2", "--seconds", "1"]) == 1
    output = capsys.readouterr()
    assert "synthetic-secret" not in output.out + output.err
    assert len(output.out.splitlines()) == 1
    result = json.loads(output.out)
    assert result["failures"] == {"ValueError": 1}
    assert result["attempts"] == 1 and result["success"] == 0
    assert not result["resident"] and result["launch_ms"] is None
    assert result["temporary"][0]["leftovers"]["processes"] is None


@pytest.mark.measure
async def test_live_temporary_cycles_and_resident_reuse(capsys):
    assert await soak.main(["--count", "1", "--rounds", "2", "--seconds", "1"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["attempts"] == result["success"] == 4
    assert result["launches"] == result["closes"] == 3
    assert result["ok"] and not result["failures"]
    assert result["resident_reuses"] == 1
    assert result["launch_ms"]["p95"] > 0 and result["close_ms"]["median"] > 0
    assert "leftovers" not in result["resident"][0]
    for row in result["temporary"] + result["resident"]:
        assert row["extra_contexts"] == 0 and row["success"] == 1
        assert len(row["samples"]) == 1
        if sys.platform != "linux":
            assert row["samples"][0]["pss_mib"] is None
            assert row["samples"][0]["cpu_percent"] is None
    for row in result["temporary"] + result["resident"][-1:]:
        assert row["leftovers"]["instances"] == 0
        assert row["leftovers"]["temporary_dirs"] == 0
        assert row["leftovers"]["processes"] in (None, 0)


@pytest.mark.parametrize("inputs", [(0, 1, 1), (1, 0, 1), (1, 1, -1)])
async def test_invalid_input_before_browser_launch(inputs):
    with pytest.raises(ValueError):
        await soak.run(*inputs)


async def test_partial_launch_and_cleanup_failures_do_not_hide_a_success(monkeypatch):
    browser = SimpleNamespace(contexts=[object()], version="synthetic")
    session = SimpleNamespace(
        pid=1, browser=browser, contexts={"default": None}, stop=AsyncMock()
    )
    monkeypatch.setattr(
        soak.Driver, "launch", AsyncMock(side_effect=[session, TimeoutError()])
    )
    monkeypatch.setattr(soak, "begin", AsyncMock(return_value=session))
    monkeypatch.setattr(soak, "measure", AsyncMock(return_value=[]))
    monkeypatch.setattr(soak, "check", AsyncMock(return_value=2))
    monkeypatch.setattr(soak, "wait_for_exit", AsyncMock(return_value=1))
    result = await soak.run(2, 3, 1)
    assert result["attempts"] == 2 and result["success"] == 1
    assert result["failures"] == {"TimeoutError": 1, "CleanupIncomplete": 1}
    assert not result["ok"] and result["temporary"][0]["leftovers"]["processes"] == 1
    session.stop.assert_awaited_once()
