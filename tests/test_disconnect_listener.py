# SPDX-License-Identifier: GPL-3.0-only
"""Exercise session listener ownership without a browser or OS process."""

import asyncio
import gc
import weakref
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from test_tab_snapshot_lifetime import Events

from boringbrowser import Driver, Error


@pytest.fixture
async def local(tmp_path, monkeypatch):
    cdp = SimpleNamespace(
        send=AsyncMock(return_value={"processInfo": [{"type": "browser", "id": 17}]}),
        detach=AsyncMock(),
    )
    browser = Events(
        is_connected=Mock(return_value=True),
        new_browser_cdp_session=AsyncMock(return_value=cdp),
    )
    external = Mock()
    browser.on("disconnected", external)
    context = SimpleNamespace(browser=browser, pages=[object()], close=AsyncMock())
    chromium = SimpleNamespace(
        launch_persistent_context=AsyncMock(return_value=context)
    )
    monkeypatch.setattr("boringbrowser.resources.process_start", lambda _: 1)
    monkeypatch.setattr("boringbrowser.driver._wait_browser_exit", AsyncMock())
    monkeypatch.setattr(
        "boringbrowser.driver._debug_endpoint", AsyncMock(return_value="")
    )
    async with Driver(tmp_path, idle_seconds=60) as driver:
        driver.pw = SimpleNamespace(chromium=chromium, stop=AsyncMock())
        driver.schedule = Mock(wraps=driver.schedule)
        yield driver, context, external


async def test_explicit_stop_unsubscribes_before_close_and_ignores_late_events(local):
    driver, context, external = local
    browser = context.browser
    session = await driver.launch()
    late, once = browser.events["disconnected"][-1]
    assert once

    async def close():
        assert browser.events["disconnected"] == [(external, False)]
        # An event emitter may already have copied its list of callbacks.
        late(browser)
        browser.emit("disconnected", browser)

    context.close.side_effect = close
    await session.stop()
    late(browser)
    driver.schedule.assert_not_called()
    external.assert_called_once_with(browser)
    context.close.assert_awaited_once()
    assert session.closed.is_set() and not driver.running


async def test_external_disconnect_still_drains_the_session(local):
    driver, context, external = local
    session = await driver.launch()
    context.browser.emit("disconnected", context.browser)
    await asyncio.wait_for(session.closed.wait(), 2)
    driver.schedule.assert_called_once()
    external.assert_called_once_with(context.browser)
    context.close.assert_awaited_once()
    assert not driver.running


async def test_launch_rollback_unregisters_listener(local):
    driver, context, external = local
    context.browser.is_connected.return_value = False
    with pytest.raises(Error, match="^browser_disconnected$"):
        await driver.launch()
    assert context.browser.events["disconnected"] == [(external, False)]
    context.close.assert_awaited_once()
    driver.schedule.assert_not_called()
    assert not driver.running


async def test_pipe_loss_without_disconnect_releases_session(local):
    driver, context, external = local
    session = await driver.launch()
    held = weakref.ref(session)
    driver._controller_exited(driver.pw)
    await asyncio.wait_for(driver._transition, 2)
    assert session.closed.is_set() and not driver.running
    context.close.assert_awaited_once()
    external.assert_not_called()
    del session
    gc.collect()
    assert held() is None
    assert context.browser.events["disconnected"] == [(external, False)]
