# SPDX-License-Identifier: GPL-3.0-only
"""Offline controls for the full Chromium desktop comparison."""

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from tools import headed_benchmark as benchmark


def test_desktop_requires_explicit_local_x11(monkeypatch):
    monkeypatch.setattr(benchmark, "x11", lambda: True)
    for flag, display in (("0", ":99"), ("1", "server:9")):
        monkeypatch.setenv("BB_TEST_DESKTOP", flag)
        monkeypatch.setenv("DISPLAY", display)
        with pytest.raises(RuntimeError, match="isolated Linux"):
            benchmark.check_desktop()


@pytest.mark.parametrize(
    "headed,argument,binary",
    [
        (True, "--headless", "chrome"),
        (True, "--headless=new", "chrome"),
        (True, "--ozone-platform=headless", "chrome"),
        (False, "--other", "chrome"),
        (False, "--headless", "chrome-headless-shell"),
    ],
)
async def test_wrong_mode_fails_before_cdp(
    monkeypatch, tmp_path, headed, argument, binary
):
    monkeypatch.setattr(benchmark, "PROC", tmp_path)
    proc = tmp_path / "50"
    proc.mkdir()
    executable = tmp_path / binary
    executable.touch()
    (proc / "exe").symlink_to(executable)
    (proc / "cmdline").write_bytes(f"chrome\0{argument}\0".encode())
    session = SimpleNamespace(
        pid=50,
        headed=headed,
        page=SimpleNamespace(viewport_size=None if headed else {}),
    )
    with pytest.raises(benchmark.MeasurementError, match="browser_mode_mismatch"):
        await benchmark.verify(session, executable, headed)


async def test_content_area_includes_frame_correction(monkeypatch, tmp_path):
    monkeypatch.setattr(benchmark, "PROC", tmp_path)
    proc = tmp_path / "50"
    proc.mkdir()
    executable = proc / "exe"
    executable.touch()
    (proc / "cmdline").write_bytes(b"chrome\0--enable-automation\0")
    page = AsyncMock()
    page.viewport_size = None
    page.evaluate.return_value = [1270, 600]
    cdp = AsyncMock()
    cdp.send.return_value = {
        "windowId": 42,
        "bounds": {"windowState": "normal", "width": 1280, "height": 720},
    }
    context = AsyncMock()
    context.new_cdp_session.return_value = cdp
    session = SimpleNamespace(pid=50, headed=True, context=context, page=page)
    await benchmark.verify(session, executable, True)
    cdp.send.assert_awaited_with(
        "Browser.setWindowBounds",
        {"windowId": 42, "bounds": {"width": 1290, "height": 840}},
    )
    assert page.wait_for_function.await_args.kwargs["arg"] == [1280, 720]
    cdp.detach.assert_awaited_once()


def test_browser_and_driver_pss_exclude_unrelated_siblings(monkeypatch, tmp_path):
    monkeypatch.setattr(benchmark, "PROC", tmp_path)
    base = os.getpid()
    for i, parent in enumerate((-1, 0, 1, 2, 1, -1)):
        proc = tmp_path / str(base + i)
        proc.mkdir()
        (proc / "stat").write_text(
            f"{base + i} (fixture) S {base + parent} " + "0 " * 17 + str(i)
        )
        (proc / "smaps_rollup").write_text(f"Pss: {1024 << i} kB\n")
    sessions = [SimpleNamespace(pid=base + i, _pid_start=i) for i in (2, 4)]

    def sample():
        return benchmark.trees(benchmark.resources._scan(tmp_path), sessions, True)

    browser, total = sample()
    assert browser[1:] == (28, 0)
    assert total[1:] == (31, 0)
    assert len(browser[0]) == 3 and len(total[0]) == 5
    (tmp_path / str(base + 3) / "smaps_rollup").unlink()
    assert all(item[1:] == (None, 1) for item in sample())
    sessions[0]._pid_start = 999
    with pytest.raises(benchmark.MeasurementError, match="browser_process_changed"):
        sample()


@pytest.mark.parametrize("headed", [True, False])
async def test_window_mismatch_in_either_direction(monkeypatch, tmp_path, headed):
    session = SimpleNamespace(pid=12, browser=SimpleNamespace(version="test"))
    monkeypatch.setattr(
        benchmark, "open_page", AsyncMock(return_value=(session, 10, 20))
    )
    monkeypatch.setattr(benchmark.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(
        benchmark, "mapped_windows", lambda roots: set() if headed else set(roots)
    )
    driver = SimpleNamespace(executable=str(tmp_path))
    with pytest.raises(benchmark.MeasurementError, match="x11_window_mismatch"):
        await benchmark.measure(driver, {}, 1, 5, headed, False)


async def test_stalled_page_and_missing_metrics_are_not_success(monkeypatch, tmp_path):
    session = SimpleNamespace(
        pid=12, browser=SimpleNamespace(version="test"), page=AsyncMock()
    )
    session.page.evaluate.return_value = [1, 21]
    monkeypatch.setattr(
        benchmark, "open_page", AsyncMock(return_value=(session, 10, 20))
    )
    monkeypatch.setattr(benchmark.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(benchmark, "mapped_windows", set)
    monkeypatch.setattr(benchmark.xvfb_metrics, "begin", lambda: None)
    samples = iter([0, 5])
    monkeypatch.setattr(
        benchmark.resources, "_scan", lambda _: (None, None, next(samples))
    )
    monkeypatch.setattr(benchmark, "trees", lambda *args: [({}, None, 1)] * 2)
    monkeypatch.setattr(benchmark, "check_page", AsyncMock(return_value=1))
    row = {}
    await benchmark.measure(
        SimpleNamespace(executable=str(tmp_path)), row, 1, 5, True, True
    )
    assert row["updates_min"] == 1 and row["updates_target"] == 50
    assert row["success"] == 0 and row["failures"] == ["missed_updates"]
    assert row["metrics_complete"] is False
    assert row["updates_ontime_sum"] == row["updates_sum"] == 1
    session.page.evaluate.assert_awaited_once_with(benchmark.START, 5)


@pytest.mark.parametrize(
    "pss,cpu,complete", [(None, 0, False), (1, None, False), (1, 0, True)]
)
def test_incomplete_display_reading(monkeypatch, pss, cpu, complete):
    row = {"xvfb_pss_mib": pss, "xvfb_cpu_percent": cpu}
    sample = ({(7, 56): 9}, 25, 0)
    monkeypatch.setattr(benchmark, "trees", lambda *args: (sample, sample))
    benchmark.record_resources(row, [], (None, None, 0), (None, None, 1))
    assert row["metrics_complete"] is complete
    assert row["driver_tree_pss_mib"] == 25
    assert row["cpu_percent"] == 0
