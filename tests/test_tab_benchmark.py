# SPDX-License-Identifier: GPL-3.0-only
"""A page reporting itself visible is not proof of the active X11 tab."""

import ctypes as c
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from tools import tab_benchmark as tabs


@pytest.mark.parametrize(
    "titles,expected",
    [
        ([b"BB-TAB-7-END - Chromium"], 7),
        ([b"BB-TAB-7-END"], 7),
        ([b"BB-TAB-0-END"], None),
        ([b"BB-TAB-1-END", b"BB-TAB-1-END"], None),
        ([b"wrong-title"], None),
        ([], None),
    ],
)
def test_x11_active_tab_accepts_one_matching_probe_only(monkeypatch, titles, expected):
    freed = []
    buffers = [c.create_string_buffer(text) for text in titles]

    class X11:
        def XInternAtom(self, display, name, only_if_exists):
            assert only_if_exists and name == b"_NET_WM_NAME"
            return 4

        def XGetWindowProperty(
            self,
            display,
            window,
            atom,
            offset,
            length,
            delete,
            kind,
            actual,
            fmt,
            count,
            tail,
            data,
        ):
            assert atom.value == 4 and length.value == 16 and offset.value == 0
            assert not delete
            fmt._obj.value = 8
            count._obj.value = len(titles[window])
            data._obj.value = c.addressof(buffers[window])
            return 0

        def XFree(self, ptr):
            freed.append(ptr.value)

    def mapped(roots, *, on_mapped):
        assert roots == [777]
        for index in range(len(titles)):
            on_mapped(X11(), None, index)
        return set(roots)

    monkeypatch.setattr(tabs.bench, "mapped_windows", mapped)
    if expected:
        assert tabs.active_tab(777) == expected
    else:
        with pytest.raises(tabs.bench.MeasurementError) as exc:
            tabs.active_tab(777)
        assert "wrong-title" not in str(exc.value)
    assert freed == [c.addressof(b) for b in buffers]


@pytest.mark.parametrize("foreground,windows", [(2, [7, 7]), (1, [7, 7]), (2, [7, 8])])
async def test_x11_overrides_document_visibility(monkeypatch, foreground, windows):
    pages = [object(), object()]
    session = SimpleNamespace(context=SimpleNamespace(pages=pages), pid=777)
    readings = [
        (window, dict(visible=True, size=[1280, 720], rows=200, ticks=1))
        for window in windows
    ]
    monkeypatch.setattr(tabs, "tab_state", AsyncMock(side_effect=readings))
    monkeypatch.setattr(tabs, "active_tab", lambda pid: foreground)
    row = {}
    if foreground != 2 or len(set(windows)) != 1:
        with pytest.raises(
            tabs.bench.MeasurementError, match="foreground_tab_mismatch"
        ):
            await tabs.verify_tabs(session, pages, row)
        return
    assert await tabs.verify_tabs(session, pages, row) == (7, [1, 1])
    assert row["visible_tabs"] == 1 and row["document_visible_tabs"] == 2
    assert row["x11_active_tab"] == 2


@pytest.mark.parametrize(
    "after,passes", [([4, 51], True), ([5, 51], False), ([4, 50], False)]
)
async def test_only_foreground_page_updates(monkeypatch, after, passes):
    pages = [AsyncMock(), AsyncMock()]
    row = {}
    monkeypatch.setattr(tabs.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(
        tabs, "verify_tabs", AsyncMock(side_effect=[(42, [4, 1]), (42, after)])
    )
    monkeypatch.setattr(tabs, "begin_sample", lambda: None)
    monkeypatch.setattr(tabs, "end_sample", lambda *_: None)
    monkeypatch.setattr(tabs.bench, "exercise", AsyncMock(return_value=[[49, 5050]]))
    if passes:
        assert await tabs.measure(None, pages, row, 5) == 42
        assert row["updates_at_deadline"] == 49 and row["updates"] == 50
        assert row["background_updates"] == 0
    else:
        with pytest.raises(tabs.bench.MeasurementError, match="tab_workload_mismatch"):
            await tabs.measure(None, pages, row, 5)


@pytest.mark.parametrize("values", [("2",), ("1", "1"), ("1", "5", "2"), ("0", "1")])
async def test_tab_counts_begin_at_one_and_increase(values):
    with pytest.raises(SystemExit) as error:
        await tabs.main(["--counts", *values])
    assert error.value.code == 2


@pytest.fixture
def desktop(monkeypatch):
    driver = AsyncMock()
    driver.__aenter__.return_value = SimpleNamespace(executable=__file__)
    session = SimpleNamespace(browser=SimpleNamespace(version="test"))
    monkeypatch.setattr(tabs, "Driver", Mock(return_value=driver))
    monkeypatch.setattr(tabs.bench, "check_desktop", Mock(return_value=None))
    monkeypatch.setattr(tabs.xvfb_metrics, "begin", Mock(return_value=object()))
    monkeypatch.setattr(
        tabs.bench, "open_page", AsyncMock(return_value=(session, 10, 20))
    )
    monkeypatch.setattr(tabs, "add_tabs", AsyncMock())
    monkeypatch.setattr(tabs, "measure", AsyncMock(return_value=42))
    return driver


@pytest.mark.parametrize(
    "case,stage,reason",
    [
        ("display", "xvfb", "RuntimeError"),
        ("lock", "xvfb", "isolated_xvfb_required"),
        ("open", "launch", "OSError"),
        ("bounds", "launch", "invalid_window_bounds"),
    ],
)
async def test_setup_failure_is_one_safe_record(desktop, capsys, case, stage, reason):
    if case == "display":
        tabs.bench.check_desktop.side_effect = RuntimeError("private-display")
    elif case == "lock":
        tabs.xvfb_metrics.begin.return_value = None
    elif case == "open":
        tabs.bench.open_page.side_effect = OSError("private-launch-details")
    else:
        tabs.bench.open_page.side_effect = tabs.bench.MeasurementError(
            "invalid_window_bounds"
        )
    assert await tabs.main(["--rounds", "2", "--seconds", "3"]) == 1
    output = capsys.readouterr()
    assert not output.err and "private-" not in output.out
    row = json.loads(output.out)
    assert row["round"] == row["tabs"] == row["attempts"] == 1
    assert row["mode"] == "headed" and row["target_seconds"] == 3
    assert row["success"] == row["success_rate"] == 0
    assert row["failure_stage"] == stage and row["failures"] == [reason]
    assert row["metrics_complete"] is False
    assert "windows" not in row and "chromium" not in row
    if stage == "xvfb":
        tabs.Driver.assert_not_called()
    else:
        desktop.__aexit__.assert_awaited_once()
    tabs.measure.assert_not_awaited()


@pytest.mark.parametrize("failure", [None, "measure", "cleanup"])
async def test_round_emits_one_result_per_attempt(desktop, capsys, failure):
    if failure == "measure":
        tabs.measure.side_effect = [42, tabs.bench.MeasurementError("unexpected_tab")]
    elif failure == "cleanup":
        desktop.__aexit__.side_effect = RuntimeError("private-teardown")
    assert await tabs.main(["--rounds", "1"]) == int(failure is not None)
    output = capsys.readouterr()
    assert not output.err and "private-" not in output.out
    rows = [json.loads(line) for line in output.out.splitlines()]
    assert [r["tabs"] for r in rows] == ([1, 5] if failure == "measure" else [1, 5, 10])
    assert rows[0]["launch_ms"] == 10 and rows[0]["first_ready_ms"] == 20
    assert all("launch_ms" not in row for row in rows[1:])
    assert all(row["success"] == 1 and not row["failures"] for row in rows[:-1])
    if failure:
        assert rows[-1]["failure_stage"] == failure and rows[-1]["success"] == 0
    else:
        assert rows[-1]["success"] == 1 and not rows[-1]["failures"]
