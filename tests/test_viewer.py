"""Cooperative input on a local document and single-flight, session-scoped frames."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from playwright.async_api import expect

from boringbrowser import Driver, Error
from boringbrowser.api import API
from boringbrowser.control import control


async def test_nested_wheel_and_page_keys_require_confirmed_handoff(tmp_path):
    async with Driver(tmp_path) as driver:
        env = driver.configure(size=[800, 600])
        s = await driver.launch(env)
        api = API(driver, None)
        await s.page.set_content("""
            <style>*{margin:0} section{width:300px;height:200px;overflow:auto}</style>
            <section><div style="height:300px"></div><p>Inner</p></section>
            <div style="height:500px"></div><p>Outer</p>
            <div style="height:420px"></div><p>Lower</p>
            <div style="height:800px"></div>
        """)
        inner, outer, lower = (
            s.page.get_by_text(name) for name in ("Inner", "Outer", "Lower")
        )
        motion = {"id": env, "instanceId": s.id, "x": 0.2, "y": 0.2, "deltaY": 180}
        with pytest.raises(Error, match="forbidden"):
            await api.dispatch("/v1/window/wheel", motion, "*")
        with pytest.raises(Error, match="control_expired"):
            await control(s, "wheel", motion, 30)
        ticket = await control(s, "request", {}, 30)
        motion.update(ticket)
        with pytest.raises(Error, match="pause_not_confirmed"):
            await control(s, "wheel", motion, 30)
        job = asyncio.create_task(s.checkpoint())
        await asyncio.sleep(0)
        try:
            with pytest.raises(Error, match="control_expired"):
                await control(s, "wheel", {**motion, "ticket": "other"}, 30)
            await expect(inner).not_to_be_in_viewport()
            await api.dispatch("/v1/window/wheel", motion, "*", admin=True)
            await expect(inner).to_be_in_viewport()
            await expect(outer).not_to_be_in_viewport()
            await control(s, "wheel", {**motion, "x": 0.8}, 30)
            await expect(outer).to_be_in_viewport()
            await expect(lower).not_to_be_in_viewport()
            await control(s, "key", {**ticket, "key": "PageDown"}, 30)
            await expect(lower).to_be_in_viewport()
            await control(s, "key", {**ticket, "key": "PageUp"}, 30)
            await expect(lower).not_to_be_in_viewport()
        finally:
            await control(s, "release", ticket, 30)
            await asyncio.wait_for(job, 2)
        with pytest.raises(Error, match="control_expired"):
            await control(s, "wheel", motion, 30)


def paused_session():
    return SimpleNamespace(
        id="session",
        control_lock=asyncio.Lock(),
        phase="paused",
        control="test",
        paused_until=asyncio.get_running_loop().time() + 30,
        stopping=False,
        page=SimpleNamespace(
            viewport_size={"width": 800, "height": 600},
            mouse=AsyncMock(),
            keyboard=AsyncMock(),
            screenshot=AsyncMock(),
        ),
    )


async def test_reject_unbounded_inputs_before_moving_pointer():
    s = paused_session()
    data = {"ticket": s.control, "x": 1, "y": 1, "deltaY": 1}
    for invalid in (
        {"x": False},
        {"y": -0.1},
        {"x": 1.1},
        {"deltaY": 0},
        {"deltaY": True},
        {"deltaX": "1"},
        {"deltaY": float("nan")},
        {"deltaX": float("inf")},
        {"deltaX": 1201},
        {"deltaY": -1201},
    ):
        with pytest.raises(Error, match="invalid_request"):
            await control(s, "wheel", {**data, **invalid}, 30)
    for key in ("Control+A", "F12", "PageDown+Enter", None):
        with pytest.raises(Error, match="invalid_request"):
            await control(s, "key", {**data, "key": key}, 30)
    s.page.keyboard.press.assert_not_awaited()
    s.page.mouse.move.assert_not_awaited()
    s.page.mouse.wheel.assert_not_awaited()
    await control(s, "wheel", {**data, "deltaX": -1200, "deltaY": 0.5}, 30)
    s.page.mouse.move.assert_awaited_once_with(799, 599)
    s.page.mouse.wheel.assert_awaited_once_with(-1200, 0.5)
    s.page.viewport_size = None
    with pytest.raises(Error, match="no_viewport"):
        await control(s, "wheel", data, 30)


async def test_expiry_while_positioning_drops_wheel():
    s = paused_session()

    async def expire(*_):
        s.paused_until = 0

    s.page.mouse.move.side_effect = expire
    with pytest.raises(Error, match="control_expired"):
        await control(
            s, "wheel", {"ticket": s.control, "x": 0, "y": 0, "deltaY": 5}, 30
        )
    s.page.mouse.wheel.assert_not_awaited()


async def test_concurrent_viewers_share_only_current_frame():
    s = paused_session()
    started, finish = asyncio.Event(), asyncio.Event()

    async def capture(**_):
        started.set()
        await finish.wait()
        return b"jpeg"

    s.page.screenshot.side_effect = capture
    first = asyncio.create_task(control(s, "snapshot", {}, 30))
    await asyncio.wait_for(started.wait(), 2)
    second = asyncio.create_task(control(s, "snapshot", {}, 30))
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    await asyncio.wait_for(control(s, "heartbeat", {"ticket": s.control}, 30), 1)
    other = paused_session()
    other.page.screenshot.return_value = b"other"
    assert (await control(other, "snapshot", {}, 30))["image"] == "b3RoZXI="
    finish.set()
    assert (await second)["image"] == "anBlZw=="
    s.page.screenshot.assert_awaited_once_with(
        type="jpeg", quality=68, scale="css", timeout=4000
    )
    await control(s, "snapshot", {}, 30)
    assert s.page.screenshot.await_count == 2


async def test_stale_or_failed_frame_is_never_replayed():
    s = paused_session()

    async def stale(**_):
        s.id = "next"
        return b"previous"

    s.page.screenshot.side_effect = stale
    with pytest.raises(Error, match="instance_changed"):
        await control(s, "snapshot", {}, 30)
    s.page.screenshot.side_effect = [TimeoutError(), b"new"]
    with pytest.raises(TimeoutError):
        await control(s, "snapshot", {}, 30)
    assert (await control(s, "snapshot", {}, 30))["image"] == "bmV3"
