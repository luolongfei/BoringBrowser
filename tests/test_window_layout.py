# SPDX-License-Identifier: GPL-3.0-only
"""Geometry, scope and cleanup without a real desktop."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from playwright.async_api import Error as PlaywrightError

from boringbrowser import Error, window_layout
from boringbrowser.window_layout import WindowLayout

BOX = dict(type="box", width=500, height=200, col=2)
SCREEN = dict(
    id="9007199254740993",
    isPrimary=True,
    label="Desk",
    isInternal=False,
    left=0,
    top=0,
    width=1280,
    height=840,
    availLeft=0,
    availTop=40,
    availWidth=1280,
    availHeight=800,
    devicePixelRatio=1,
    colorDepth=24,
)
ORIGINAL = dict(left=50, top=50, width=820, height=600)


class CDP:
    def __init__(self):
        self.screens = [SCREEN.copy()]
        self.bounds = ORIGINAL.copy()
        self.state = "normal"
        self.writes = []
        self.failures = 0
        self.detach = AsyncMock()

    async def send(self, method, args=None):
        if method == "Emulation.getScreenInfos":
            return {"screenInfos": self.screens}
        if method == "Browser.getWindowForTarget":
            return {"windowId": 1, "bounds": dict(self.bounds, windowState=self.state)}
        assert args["windowId"] == 1
        if method == "Browser.getWindowBounds":
            return {"bounds": dict(self.bounds, windowState=self.state)}
        assert method == "Browser.setWindowBounds"
        self.writes.append(args["bounds"])
        self.bounds = args["bounds"]
        if self.failures:
            self.failures -= 1
            raise PlaywrightError("internal details")


@pytest.fixture
def sessions(monkeypatch):
    monkeypatch.setattr(window_layout, "x11", lambda: True)
    driver = SimpleNamespace(running={})
    for i, env in enumerate(("one", "two", "three"), 1):
        cdp, page = CDP(), object()
        context = SimpleNamespace(
            pages=[page], new_cdp_session=AsyncMock(return_value=cdp)
        )
        driver.running[env] = SimpleNamespace(
            id=f"run{i}",
            env=env,
            profile={"seq": i},
            headed=True,
            phase="running",
            stopping=False,
            driver=driver,
            page=page,
            context=context,
            cdp=cdp,
        )
    return list(driver.running.values())


async def test_display_ids_and_secondary_origin(sessions):
    layout = WindowLayout()
    a = sessions[0]
    secondary = dict(
        SCREEN, id="9007199254740992", left=-1280, availLeft=-1280, isPrimary=False
    )
    a.cdp.screens.insert(0, secondary)
    first, second = await layout.displays([a])
    assert (first["id"], second["id"]) == (1, 2)
    assert first["size"] == {"width": 1280, "height": 840}
    assert first["workArea"] == {"x": 0, "y": 40, "width": 1280, "height": 800}
    assert second["bounds"]["x"] == -1280
    result = await layout.arrange([a], dict(BOX, screenId=second["id"]))
    assert result["windows"][0]["left"] == -1280
    a.cdp.screens[0] = dict(secondary, id="100")
    with pytest.raises(Error, match="display_unavailable"):
        await layout.arrange([a], dict(BOX, screenId=second["id"]))
    assert a.cdp.detach.await_count == 3


async def test_grid_and_id_priority(sessions):
    a, b, c = sessions
    result = await WindowLayout().arrange(
        sessions,
        dict(
            BOX,
            ids=["two", "one", "three"],
            seqlist=[999],
            startX=5,
            startY=3,
            spaceX=10,
            spaceY=4,
            orderBy="desc",
        ),
    )
    assert [w["id"] for w in result["windows"]] == ["three", "two", "one"]
    assert [w.cdp.bounds for w in (c, b, a)] == [
        dict(left=x, top=y, width=500, height=200)
        for x, y in [(5, 43), (515, 43), (5, 247)]
    ]
    for s in sessions:
        s.context.new_cdp_session.assert_awaited_once_with(s.page)
        s.cdp.detach.assert_awaited_once()


async def test_diagonal_and_subset(sessions):
    result = await WindowLayout().arrange(
        sessions,
        dict(
            BOX,
            type="diagonal",
            offsetX=-80,
            offsetY=24,
            startX=85,
            seqlist=[3, 1],
        ),
    )
    assert [w["left"] for w in result["windows"]] == [85, 5]
    assert [w["top"] for w in result["windows"]] == [40, 64]
    sessions[1].context.new_cdp_session.assert_not_awaited()


async def test_flexible_fits_all_and_no_overlap(sessions):
    result = await WindowLayout().arrange(sessions, {"seqlist": []}, flexible=True)
    windows = result["windows"]
    assert len(windows) == 3
    assert {(w["left"], w["top"]) for w in windows} == {(0, 40), (640, 40), (0, 440)}
    assert all(w["width"] == 640 and w["height"] == 400 for w in windows)
    sessions[0].cdp.screens[0]["availWidth"] = 480
    with pytest.raises(Error, match="layout_does_not_fit"):
        await WindowLayout().arrange(sessions, {}, flexible=True)


@pytest.mark.parametrize(
    "invalid",
    [
        {"windowId": 1},
        {"type": "tile"},
        {"col": 0},
        {"col": True},
        {"width": 499},
        {"width": 500.1},
        {"height": 199},
        {"startY": 2**31},
        {"orderBy": "random"},
        {"spaceX": -1},
        {"screenId": True},
        {"type": "diagonal"},
        {"ids": []},
        {"seqlist": [True]},
        {"ids": ["one", "foreign"]},
        {"seqlist": [1, 44]},
    ],
)
async def test_reject_entire_request_before_cdp(sessions, invalid):
    with pytest.raises(Error):
        await WindowLayout().arrange(sessions, BOX | invalid)
    for s in sessions:
        s.context.new_cdp_session.assert_not_awaited()


async def test_authorization_is_not_inferred(sessions, monkeypatch):
    a, b, c = sessions
    layout = WindowLayout()
    with pytest.raises(Error, match="no_desktop_window"):
        await layout.displays([])
    a.headed = False
    with pytest.raises(Error, match="no_desktop_window"):
        await layout.arrange(sessions, BOX)
    b.driver.running[b.env] = object()
    with pytest.raises(Error, match="instance_busy"):
        await layout.arrange([b], BOX)
    monkeypatch.setattr(window_layout, "x11", lambda: False)
    with pytest.raises(Error, match="x11_required"):
        await layout.displays([c])
    for s in sessions:
        s.context.new_cdp_session.assert_not_awaited()


@pytest.mark.parametrize(
    "condition", ["fullscreen", "minimized", "maximized", "different_screen", "outside"]
)
async def test_preflight_every_window(sessions, condition):
    data = BOX
    if condition == "different_screen":
        sessions[-1].cdp.screens[0]["id"] = "different"
    elif condition == "outside":
        data = dict(BOX, startX=281)
    else:
        sessions[-1].cdp.state = condition
    with pytest.raises(Error):
        await WindowLayout().arrange(sessions, data)
    assert all(not s.cdp.writes for s in sessions)
    assert all(
        s.cdp.detach.await_count == s.context.new_cdp_session.await_count
        for s in sessions
    )


@pytest.mark.parametrize(
    "failures,code", [(1, "layout_unavailable"), (2, "layout_restore_failed")]
)
async def test_partial_error_restores_previous_windows(sessions, failures, code):
    a, b, c = sessions
    b.cdp.failures = failures
    with pytest.raises(Error, match=code):
        await WindowLayout().arrange(sessions, BOX)
    assert a.cdp.bounds == b.cdp.bounds == ORIGINAL
    assert len(a.cdp.writes) == len(b.cdp.writes) == 2
    assert not c.cdp.writes
    for s in sessions:
        s.cdp.detach.assert_awaited_once()


async def test_cancelled_after_write_restores_and_detaches(sessions):
    a = sessions[0]
    changed = asyncio.Event()
    send = a.cdp.send

    async def stall(method, args=None):
        result = await send(method, args)
        if method == "Browser.setWindowBounds" and not changed.is_set():
            changed.set()
            await asyncio.Event().wait()
        return result

    a.cdp.send = stall
    job = asyncio.create_task(WindowLayout().arrange([a], BOX))
    await asyncio.wait_for(changed.wait(), 2)
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    assert a.cdp.bounds == ORIGINAL
    a.cdp.detach.assert_awaited_once()


@pytest.mark.parametrize("takeover", [False, True])
async def test_operation_rechecks_ownership_before_writes_and_restore(
    sessions, takeover
):
    a, b, c = sessions
    send = a.cdp.send

    async def change(method, args=None):
        result = await send(method, args)
        if method == "Browser.setWindowBounds":
            b.id = "replacement"
            if takeover:
                a.phase = "paused"
        return result

    a.cdp.send = change
    code = "layout_restore_failed" if takeover else "instance_changed"
    with pytest.raises(Error, match=code):
        await WindowLayout().arrange(sessions, BOX)
    assert not b.cdp.writes and not c.cdp.writes
    assert len(a.cdp.writes) == (1 if takeover else 2)


async def test_window_manager_must_apply_requested_geometry(sessions):
    a = sessions[0]
    send = a.cdp.send

    async def clamp(method, args=None):
        result = await send(method, args)
        if method == "Browser.setWindowBounds" and args["bounds"] != ORIGINAL:
            a.cdp.bounds = dict(args["bounds"], left=25)
        return result

    a.cdp.send = clamp
    with pytest.raises(Error, match="layout_unavailable"):
        await WindowLayout().arrange([a], BOX)
    assert a.cdp.bounds == ORIGINAL


@pytest.mark.parametrize(
    "w,h,expected", [(1280, 1024, (1279, 1024)), (500, 300, (500, 299))]
)
async def test_flexible_single_keeps_a_normal_window(sessions, w, h, expected):
    s = sessions[0]
    s.cdp.screens[0].update(availWidth=w, availHeight=h)
    result = await WindowLayout().arrange([s], {}, flexible=True)
    first = result["windows"][0]
    assert (first["width"], first["height"]) == expected


async def test_secondary_absolute_and_relative_starts(sessions):
    screen = dict(
        SCREEN,
        id="left",
        isPrimary=False,
        left=-1280,
        top=-840,
        availLeft=-1280,
        availTop=-800,
        orientation={"angle": 270},
        colorDepth=30,
    )
    for s in sessions:
        s.cdp.screens.append(screen.copy())
    layout = WindowLayout()
    primary, other = await layout.displays(sessions)
    assert primary["source"] == "cdp" and primary["isPrimary"] is True
    assert other["rotation"] == 270 and other["depthPerComponent"] == 10
    assert other["displayFrequency"] == 0 and other["colorSpace"] == "unknown"
    assert other["touchSupport"] == other["accelerometerSupport"] == "unknown"
    grid = dict(BOX, screenId=other["id"], spaceX=12, spaceY=4)
    absolute = await layout.arrange(sessions, dict(grid, startX=-1275, startY=-793))
    relative = await layout.arrange(sessions, dict(grid, startX=5, startY=7))
    assert absolute == relative
    assert [(r["left"], r["top"]) for r in relative["windows"]] == [
        (-1275, -793),
        (-763, -793),
        (-1275, -589),
    ]
    assert all(len(s.cdp.writes) == 1 for s in sessions)
    fit = await layout.arrange(sessions, {"screenId": other["id"]}, flexible=True)
    assert all(r["left"] < 0 and r["top"] < 0 for r in fit["windows"])


async def test_later_move_never_overwrites_prior_manual_adjustment(sessions):
    a, b, c = sessions
    external = dict(ORIGINAL, left=123)
    send = c.cdp.send

    async def move_earlier(method, args=None):
        result = await send(method, args)
        if method == "Browser.setWindowBounds":
            a.cdp.bounds = external
        return result

    c.cdp.send = move_earlier
    with pytest.raises(Error, match="layout_restore_failed"):
        await WindowLayout().arrange(sessions, BOX)
    assert a.cdp.bounds == external and len(a.cdp.writes) == 1
    assert b.cdp.bounds == c.cdp.bounds == ORIGINAL
    for s in sessions:
        s.cdp.detach.assert_awaited_once()


async def test_last_window_readback_checks_generation(sessions):
    a, b, c = sessions
    send = c.cdp.send

    async def replace_last(method, args=None):
        result = await send(method, args)
        if method == "Browser.setWindowBounds":
            c.id = "replacement"
        return result

    c.cdp.send = replace_last
    with pytest.raises(Error, match="layout_restore_failed"):
        await WindowLayout().arrange(sessions, BOX)
    assert len(c.cdp.writes) == 1
    assert a.cdp.bounds == b.cdp.bounds == ORIGINAL


async def test_display_disappears_during_arrangement(sessions):
    a = sessions[0]
    send = a.cdp.send

    async def unplug(method, args=None):
        result = await send(method, args)
        if method == "Browser.setWindowBounds":
            a.cdp.screens[0]["id"] = "replacement"
        return result

    a.cdp.send = unplug
    with pytest.raises(Error, match="display_changed"):
        await WindowLayout().arrange(sessions, BOX)
    assert all(s.cdp.bounds == ORIGINAL for s in sessions)


@pytest.mark.parametrize(
    "broken",
    [
        {"id": 9007199254740993},
        {"orientation": None},
        {"orientation": {"angle": 45}},
        {"devicePixelRatio": float("inf")},
        {"devicePixelRatio": True},
        {"colorDepth": 0},
        {"availWidth": -1},
        {"left": 2**31 - 1},
    ],
)
async def test_invalid_screen_never_moves_a_window(sessions, broken):
    s = sessions[0]
    s.cdp.screens[0].update(broken)
    with pytest.raises(Error, match="display_unavailable"):
        await WindowLayout().arrange([s], BOX)
    s.cdp.detach.assert_awaited_once()
    assert not s.cdp.writes
