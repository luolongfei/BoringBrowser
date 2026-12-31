# SPDX-License-Identifier: GPL-3.0-only
"""Simulated X11 utilities. Never open the host's display."""

import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from boringbrowser import Error, window_layout, x11_displays
from boringbrowser.api import API
from boringbrowser.window_layout import WindowLayout

XRANDR = """Screen 0: minimum 8 x 8, current 3200 x 1080, maximum 16384 x 16384
HDMI-1 connected 1280x1024+1920+0 left (normal left inverted right x axis y axis)
   1280x1024  60.00  59.94*+
HDMI-2 disconnected (normal left inverted right x axis y axis)
   640x480    30.00*
eDP-1 connected primary 1920x1080+0+0 (normal left inverted right x axis y axis)
   1920x1080  60.00*+  60.05
"""
PROPS = """_NET_CURRENT_DESKTOP = 1
_NET_WORKAREA = 0, 0, 3200, 1080, 0, 24, 3200, 1056
"""
INFO = """screen #0:
  depth of root window:    24 planes
screen #1:
  depth of root window:    30 planes
"""
XVFB = """Screen 0: minimum 1 x 1, current 1280 x 1024, maximum 1280 x 1024
screen connected 1280x1024+0+0 0mm x 0mm
   1280x1024       0.00*
"""


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setenv("DISPLAY", ":99.0")
    monkeypatch.setenv("BB_KEYS", "must-not-be-inherited")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(window_layout, "x11", lambda: True)
    query = AsyncMock(side_effect=[XRANDR, PROPS, INFO])
    monkeypatch.setattr(x11_displays, "_query", query)
    return query


async def test_real_fields_use_only_configured_root_and_active_workarea(local):
    primary, secondary = await WindowLayout().displays([], allow_system=True)
    assert primary["id"] == 1 and primary["source"] == secondary["source"] == "x11"
    assert primary["bounds"] == {"x": 0, "y": 0, "width": 1920, "height": 1080}
    assert primary["workArea"] == {"x": 0, "y": 24, "width": 1920, "height": 1056}
    assert primary["displayFrequency"] == 60 and primary["colorDepth"] == 24
    assert primary["internal"] and primary["depthPerComponent"] == 8
    assert not secondary["internal"] and secondary["rotation"] == 270
    assert secondary["displayFrequency"] == 59.94
    assert secondary["workArea"] == {"x": 1920, "y": 24, "width": 1280, "height": 1000}
    assert [call.args[1] for call in local.await_args_list] == [
        "/usr/bin/xrandr",
        "/usr/bin/xprop",
        "/usr/bin/xdpyinfo",
    ]
    for call in local.await_args_list:
        env = call.args[0]
        assert env["DISPLAY"] == ":99.0" and env["LC_ALL"] == "C"
        assert set(env) <= {"DISPLAY", "HOME", "XAUTHORITY", "LC_ALL"}


async def test_only_local_desktop_owner_can_probe_without_a_window(local):
    driver = SimpleNamespace(
        store=SimpleNamespace(data={"profiles": {}, "groups": {}}),
        running={},
        window_layout=WindowLayout(),
        launch=AsyncMock(),
    )
    api = API(driver, None, desktop=True)
    with pytest.raises(Error, match="no_desktop_window"):
        await api.dispatch("/alldisplays", {}, ["default"])
    with pytest.raises(Error, match="desktop_disabled"):
        await API(driver, None).dispatch("/alldisplays", {}, "*")
    with pytest.raises(Error, match="invalid_request"):
        await api.dispatch("/alldisplays", {"display": ":42"}, "*")
    local.assert_not_awaited()
    assert len(await api.dispatch("/alldisplays", {}, "*")) == 2
    assert local.await_count == 3
    with pytest.raises(Error, match="no_desktop_window"):
        await api.dispatch("/alldisplays", {}, ["default"])
    assert local.await_count == 3
    driver.launch.assert_not_called()


@pytest.mark.parametrize(
    "name", ["server:1", "localhost:10.0", ":1;echo", "", ":1\n", "unix:1/2"]
)
async def test_no_network_display_or_injected_options(local, monkeypatch, name):
    monkeypatch.setenv("DISPLAY", name)
    with pytest.raises(Error, match="x11_required"):
        await WindowLayout().displays([], allow_system=True)
    local.assert_not_awaited()


async def test_wayland_is_never_probed(local, monkeypatch):
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    with pytest.raises(Error, match="x11_required"):
        await WindowLayout().displays([], allow_system=True)
    local.assert_not_awaited()


async def test_no_window_manager_and_second_x_screen(local, monkeypatch):
    monkeypatch.setenv("DISPLAY", "unix:22.1")
    local.side_effect = [XVFB, "_NET_WORKAREA:  no such atom on any window.\n", INFO]
    (display,) = await WindowLayout().displays([], allow_system=True)
    assert display["isPrimary"] and display["colorDepth"] == 30
    assert display["depthPerComponent"] == 10 and not display["monochrome"]
    assert display["bounds"] == display["workArea"] and display["displayFrequency"] == 0


async def test_bookworm_xvfb_without_root_properties(monkeypatch):
    """Replay all three commands from the candidate-check image without X11."""
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.setenv("XAUTHORITY", "/tmp/xvfb-run.fixture/Xauthority")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(window_layout, "x11", lambda: True)
    responses = iter(
        [
            XVFB,
            "_NET_CURRENT_DESKTOP:  no such atom on any window.\n"
            "_NET_WORKAREA:  not found.\n",
            "name of display:    :99\nnumber of screens:    1\n\n"
            "screen #0:\n  dimensions:    1280x1024 pixels (325x260 millimeters)\n"
            "  depth of root window:    24 planes\n  number of visuals:    390\n",
        ]
    )

    async def start(*args, **kwargs):
        env = kwargs["env"]
        assert env["DISPLAY"] == ":99" and env["XAUTHORITY"] == os.environ["XAUTHORITY"]
        return SimpleNamespace(
            stdout=SimpleNamespace(
                read=AsyncMock(side_effect=[next(responses).encode(), b""])
            ),
            wait=AsyncMock(return_value=0),
            returncode=0,
        )

    spawn = AsyncMock(side_effect=start)
    monkeypatch.setattr(x11_displays.asyncio, "create_subprocess_exec", spawn)
    (screen,) = await WindowLayout().displays([], allow_system=True)
    assert [call.args for call in spawn.await_args_list] == [
        ("/usr/bin/xrandr", "--current", "--query"),
        (
            "/usr/bin/xprop",
            "-root",
            "-notype",
            "-len",
            "4096",
            "_NET_CURRENT_DESKTOP",
            "_NET_WORKAREA",
        ),
        ("/usr/bin/xdpyinfo",),
    ]
    assert screen["workArea"] == {"x": 0, "y": 0, "width": 1280, "height": 1024}
    assert screen["label"] == "screen" and screen["colorDepth"] == 24


@pytest.mark.parametrize(
    "name,status,origin",
    [
        ("Virtual panel 0", "connected", "+-1280+-720"),
        ("DVI-I-1-1", "unknown connection", "-1280-720"),
        ("default", "connected", "+-1280-720"),
    ],
)
async def test_active_output_names_and_negative_origins(local, name, status, origin):
    config = (
        "DP-3 connected (normal left inverted right x axis y axis)\n"
        "   1920x1080  60.00*+\n"
        f"{name} {status} primary 1280x720{origin} right (normal right)\n"
        "   1280x720  59.94*+\n"
    )
    local.side_effect = [config, "", INFO]
    (screen,) = await WindowLayout().displays([], allow_system=True)
    assert screen["label"] == name and screen["displayFrequency"] == 59.94
    assert screen["rotation"] == 90 and screen["isPrimary"]
    assert screen["bounds"] == {"x": -1280, "y": -720, "width": 1280, "height": 720}


@pytest.mark.parametrize(
    "outputs",
    [
        [FileNotFoundError("private")],
        ["Screen 0: no outputs", "", INFO],
        [XVFB, "_NET_WORKAREA = 0, 0, 100", INFO],
        [XVFB, "_NET_WORKAREA = x, 0, 100, 200", INFO],
        [XVFB, "", "screen #2:\n depth of root window: 30 planes"],
        [XVFB, "_NET_WORKAREA = 4096, 0, 1, 1", INFO],
        [XVFB + XVFB, "", INFO],
    ],
)
async def test_unavailable_tool_or_malformed_data_fails_closed(local, outputs):
    local.side_effect = outputs
    with pytest.raises(Error, match="^display_unavailable$"):
        await WindowLayout().displays([], allow_system=True)


async def test_cancelled_probe_reaps_its_child(monkeypatch):
    started = asyncio.Event()

    async def hanging_read(size):
        started.set()
        await asyncio.Event().wait()

    process = SimpleNamespace(
        stdout=SimpleNamespace(read=hanging_read),
        returncode=None,
        kill=Mock(),
        communicate=AsyncMock(),
    )
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr(x11_displays.asyncio, "create_subprocess_exec", spawn)
    task = asyncio.create_task(x11_displays._query({}, "/usr/bin/xrandr"))
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    process.kill.assert_called_once()
    process.communicate.assert_awaited_once()


def test_x11_ids_rebind_to_cdp_only_at_matching_scale_and_bounds():
    layout = WindowLayout()
    raw = x11_displays._parse(XRANDR, PROPS, INFO, 0)
    native = layout._identify(raw, "x11")
    cdp = [dict(s, id=f"cdp-{n}", label="Desktop") for n, s in enumerate(reversed(raw))]
    active = layout._identify(cdp, "cdp")
    assert [s["id"] for s in native] == [s["id"] for s in active]
    assert layout._identify(raw, "x11") == native
    # A replacement display with a different Chromium ID must not inherit
    # an old window's ID even when the monitor dimensions happen to match.
    cdp[1]["id"] = "replacement"
    changed = layout._identify(cdp, "cdp")
    assert changed[0]["id"] == native[0]["id"]
    assert changed[1]["id"] not in {s["id"] for s in native}

    scaled = WindowLayout()
    before = scaled._identify(raw, "x11")
    cdp[0]["devicePixelRatio"] = 2
    after = scaled._identify(cdp, "cdp")
    assert not {s["id"] for s in before} & {s["id"] for s in after}


def test_mirrored_layout_does_not_guess_an_ambiguous_identifier():
    screen = x11_displays._parse(XVFB, "", INFO, 0)[0]
    layout = WindowLayout()
    raw = [dict(screen, id=f"x{n}", isPrimary=n == 0) for n in range(3)]
    before = layout._identify(raw, "x11")
    after = layout._identify([dict(s, id=f"c{n}") for n, s in enumerate(raw)], "cdp")
    assert not {s["id"] for s in before} & {s["id"] for s in after}
