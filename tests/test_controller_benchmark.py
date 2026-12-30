# SPDX-License-Identifier: GPL-3.0-only
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from tools import controller_benchmark as bench


@pytest.mark.parametrize("flag", ["--rounds", "--count"])
async def test_positive_parameters_required(flag):
    with pytest.raises(SystemExit) as exc:
        await bench.main([flag, "0"])
    assert exc.value.code == 2


@pytest.mark.measure
async def test_real_offline_pair(monkeypatch, capsys):
    monkeypatch.delenv(bench.SWITCH, raising=False)
    monkeypatch.setattr(bench, "REFRESHES", 2)
    monkeypatch.setattr(bench, "JPEG_INTERVAL", 2)
    assert await bench.main(["--rounds", "1"]) == 0
    assert bench.SWITCH not in os.environ
    default, compact = map(json.loads, capsys.readouterr().out.splitlines())
    assert (default["mode"], compact["mode"]) == ("default", "compact")
    for result in (default, compact):
        assert result["attempts"] == result["success"] == result["success_rate"] == 1
        assert result["refreshes"] == 2 and result["screenshots"] == 1
        assert result["chromium"] and result["playwright"]
        assert result["elapsed_ms"] >= result["ready_ms"] + result["work_ms"] > 0
        if sys.platform == "linux":
            assert result["node_cpu_ms"] > 0
            if result["pss_mib"] is not None:
                assert 0 < result["node_pss_mib"] < result["pss_mib"]
        else:
            assert result["pss_mib"] is result["node_pss_mib"] is None
            assert result["node_cpu_ms"] is None


@asynccontextmanager
async def fake_driver(root, *, external_cdp):
    assert external_cdp and Path(root).is_dir()
    yield object()


async def test_alternating_multi_instance_and_scoped_samples(monkeypatch, capsys):
    seen = []
    root = (os.getpid(), 7)
    node = (123, 11)

    def snapshot(roots, memory=False):
        assert roots == [root[0]]
        stage = len(seen) % 3
        seen.append(os.environ.get(bench.SWITCH))
        assert memory == (stage == 2)
        if stage == 0:
            return {root: 10}, None, None, 0
        if stage == 1:
            return {root: 20, node: 3}, None, None, 1
        return {root: 40, node: 12, (124, 12): 6}, 456, 0, 2

    session = SimpleNamespace(page=object(), browser=SimpleNamespace(version="test"))
    exercise = AsyncMock(return_value=None)
    pss = Mock(return_value=90)
    monkeypatch.setenv(bench.SWITCH, "original")
    monkeypatch.setattr(bench, "Driver", fake_driver)
    monkeypatch.setattr(bench, "node_version", lambda: None)
    monkeypatch.setattr(bench, "open_page", AsyncMock(return_value=session))
    monkeypatch.setattr(bench, "exercise", exercise)
    monkeypatch.setattr(bench, "snapshot", snapshot)
    monkeypatch.setattr(bench, "controller_pss", pss)
    monkeypatch.setattr(bench.os, "sysconf", lambda _: 100)
    assert await bench.main(["--rounds", "2", "--count", "4"]) == 0
    assert os.environ[bench.SWITCH] == "original"
    assert seen[::3] == ["original"] * 4
    assert seen[1::3] == seen[2::3] == ["0", "1", "1", "0"]
    assert exercise.await_count == 16
    pss.assert_called_with(node)
    rows = list(map(json.loads, capsys.readouterr().out.splitlines()))
    assert [row["round"] for row in rows] == [1, 1, 2, 2]
    for row in rows:
        assert row["processes"] == 3 and row["pss_mib"] == 456
        assert row["node_pss_mib"] == 90 and row["node_cpu_ms"] == 120
        assert row["attempts"] == row["success"] == 4


async def test_partial_failure_redacted_and_restores_switch(monkeypatch, capsys):
    monkeypatch.setattr(bench, "Driver", fake_driver)
    monkeypatch.setenv(bench.SWITCH, "original")
    monkeypatch.setattr(bench, "node_version", lambda: None)
    session = SimpleNamespace(page=object(), browser=SimpleNamespace(version="test"))
    fail = ValueError("synthetic-secret")
    monkeypatch.setattr(bench, "open_page", AsyncMock(side_effect=[fail, session]))
    monkeypatch.setattr(bench, "exercise", AsyncMock(return_value=None))
    assert await bench.main(["--count", "2"]) == 1
    assert os.environ[bench.SWITCH] == "original"
    captured = capsys.readouterr()
    assert "synthetic-secret" not in captured.out + captured.err
    row = json.loads(captured.out)
    assert row["failures"] == ["ValueError"]
    assert row["success_rate"] == 0.5


def test_node_pss_handles_incomplete_or_reused_proc(tmp_path):
    path = tmp_path / "123"
    path.mkdir()
    identity = (123, 7)
    assert bench.controller_pss(identity, tmp_path) is None
    (path / "stat").write_text(f"123 (test ) node) S {os.getpid()} " + "0 " * 17 + "7")
    (path / "smaps_rollup").write_text("Rss: 4000 kB\nPss: 1536 kB\nPss_Anon: 42 kB\n")
    assert bench.controller_pss(identity, tmp_path) == 1.5
    assert bench.controller_pss((123, 8), tmp_path) is None
