# SPDX-License-Identifier: GPL-3.0-only
"""A retained page or context must not keep an old driver alive."""

import asyncio
import gc
import weakref
from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from boringbrowser.startup import TabSnapshot


class Events:
    def __init__(self, **values):
        self.__dict__.update(values)
        self.events = defaultdict(list)

    def on(self, name, callback):
        self.events[name].append((callback, False))

    def once(self, name, callback):
        self.events[name].append((callback, True))

    def remove_listener(self, name, callback):
        self.events[name] = [h for h in self.events[name] if h[0] != callback]

    def emit(self, name, payload):
        for callback, once in tuple(self.events[name]):
            if once:
                self.remove_listener(name, callback)
            callback(payload)


class Owner:
    def schedule(self, job):
        return asyncio.create_task(job)


def sample():
    main = Events(url="https://page.test/first?discard=yes")
    browser = SimpleNamespace(is_connected=lambda: True)
    context = Events(pages=[main], browser=browser)
    return main, context


@pytest.mark.parametrize("close_event", [True, False])
async def test_finished_snapshot_releases_owner_and_only_its_listeners(close_event):
    page, context = sample()
    external = Mock()
    page.on("framenavigated", external)
    owner = Owner()
    snapshot = TabSnapshot(context, owner.schedule)
    second = Events(url="https://page.test/second#discard")
    context.pages.append(second)
    context.emit("page", second)
    page.url = "https://page.test/changed"
    page.emit("framenavigated", SimpleNamespace(parent_frame=None))
    external.assert_called_once()
    if close_event:
        context.emit("close", context)
        page.url = "https://page.test/late"
    assert snapshot.finish() == [
        "https://page.test/changed",
        "https://page.test/second",
    ]
    held, callback = weakref.ref(owner), weakref.ref(snapshot)
    del owner, snapshot
    gc.collect()
    assert held() is callback() is None
    assert not any(context.events.values()) and not any(second.events.values())
    assert not page.events["close"]
    page.emit("framenavigated", SimpleNamespace(parent_frame=None))
    assert external.call_count == 2


@pytest.mark.parametrize("started", [False, True])
async def test_closed_page_and_late_probe_cannot_rearm_a_finished_snapshot(started):
    page, context = sample()
    removed = Events(url="https://page.test/removed")
    context.pages.append(removed)
    pending = asyncio.get_running_loop().create_future()
    entered = asyncio.Event()

    async def connect():
        entered.set()
        return await pending

    context.browser.new_browser_cdp_session = AsyncMock(side_effect=connect)
    snapshot = TabSnapshot(context, Owner().schedule)
    context.pages.remove(removed)
    removed.emit("close", removed)
    observer = snapshot._probe
    try:
        if started:
            await asyncio.wait_for(entered.wait(), 2)
        assert snapshot.finish() == ["https://page.test/first"]
        page.url = "https://page.test/no-longer-owned"
        assert not any(removed.events.values())
    finally:
        if not pending.done():
            pending.set_result(object())
        await asyncio.wait_for(observer, 2)
    assert context.browser.new_browser_cdp_session.await_count == int(started)
    assert snapshot._cdp is snapshot._timer is snapshot._probe is None
    assert snapshot.finish() == ["https://page.test/first"]
