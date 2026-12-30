# SPDX-License-Identifier: GPL-3.0-only
"""Exercise display accounting using only synthetic proc and lock files."""

from itertools import count
from pathlib import Path
from types import SimpleNamespace

import pytest

from boringbrowser import resources

with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from tools import xvfb_metrics as metrics

MISSING = {"xvfb_pss_mib": None, "xvfb_cpu_percent": None}


def counters(path, ticks, birth=45):
    fields = ["S", "1", *(["0"] * 17), str(birth)]
    fields[11] = str(ticks)
    (path / "stat").write_text("41 (Xvfb) " + " ".join(fields))


@pytest.fixture
def display(tmp_path, monkeypatch):
    linux = SimpleNamespace(platform="linux")
    monkeypatch.setattr(metrics, "sys", linux)
    monkeypatch.setattr(resources, "sys", linux)
    monkeypatch.setattr(resources, "os", SimpleNamespace(sysconf=lambda _: 100))
    monkeypatch.setattr(
        resources, "time", SimpleNamespace(perf_counter=count().__next__)
    )
    monkeypatch.setenv("BB_TEST_DESKTOP", "1")
    monkeypatch.setenv("DISPLAY", ":72")
    monkeypatch.setattr(metrics, "_TMP", tmp_path)
    monkeypatch.setattr(metrics, "_PROC", tmp_path / "proc")
    monkeypatch.setattr(metrics, "_XVFB", tmp_path / "Xvfb")
    metrics._XVFB.touch()
    (tmp_path / ".X72-lock").write_text("        41\n")
    path = metrics._PROC / "41"
    path.mkdir(parents=True)
    (path / "exe").symlink_to(metrics._XVFB)
    (path / "cmdline").write_bytes(b"Xvfb\0:72\0-screen\x000\0")
    (path / "smaps_rollup").write_text("Pss: 1536 kB\n")
    counters(path, 50)
    return path


@pytest.mark.parametrize("missing_pss", [False, True])
def test_only_display_process_is_sampled(display, monkeypatch, missing_pss):
    def unexpected(*_):
        pytest.fail("a full proc scan is not allowed")

    monkeypatch.setattr(Path, "glob", unexpected)
    token = metrics.begin()
    counters(display, 75)
    if missing_pss:
        (display / "smaps_rollup").unlink()
    assert metrics.finish(token) == {
        "xvfb_cpu_percent": 25.0,
        "xvfb_pss_mib": None if missing_pss else 1.5,
    }


@pytest.mark.parametrize("value", ["", "localhost:72", ":72.0", ":72/../72"])
def test_requires_isolated_local_display(display, monkeypatch, value):
    monkeypatch.setenv("DISPLAY", value)
    assert metrics.begin() is None
    monkeypatch.setenv("DISPLAY", ":72")
    monkeypatch.delenv("BB_TEST_DESKTOP")
    assert metrics.begin() is None
    assert metrics.finish(None) == MISSING


@pytest.mark.parametrize(
    "change", ["pid", "start", "exe", "display", "lock", "owner", "invalid", "missing"]
)
def test_reject_changed_or_untrusted_process(display, monkeypatch, change):
    token = metrics.begin()
    assert token
    lock = metrics._TMP / ".X72-lock"
    if change == "pid":
        lock.write_text("51")
    elif change == "start":
        counters(display, 99, birth=46)
    elif change == "exe":
        (display / "exe").unlink()
        (display / "exe").symlink_to(display / "stat")
    elif change == "display":
        (display / "cmdline").write_bytes(b"Xvfb\0:720\0")
    elif change == "lock":
        lock.rename(display / "lock")
        lock.symlink_to(display / "lock")
    elif change == "owner":
        monkeypatch.setattr(metrics.os, "getuid", lambda: -1)
    elif change == "invalid":
        lock.write_text("41 51")
    else:
        lock.unlink()
    assert metrics.finish(token) == MISSING
