# SPDX-License-Identifier: GPL-3.0-only
"""Tab identity and single-flight viewer captures using in-memory pages."""

import asyncio
import gc
import weakref
from base64 import b64decode
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from boringbrowser import Error
from boringbrowser.control import control


class Page:
    def __init__(self, name):
        self.closed = False
        self.viewport_size = {"width": 240, "height": 180}
        self.screenshot = AsyncMock(return_value=name.encode())
        self.mouse = AsyncMock()
        self.keyboard = AsyncMock()

    def is_closed(self):
        return self.closed


class Viewer:
    def __init__(self):
        self.id = "first"
        self.context = SimpleNamespace(pages=[Page("A"), Page("B"), Page("C")])
        self.contexts = {
            "default": self.context,
            "other": SimpleNamespace(pages=[Page("private")]),
        }
        self.control_lock = asyncio.Lock()
        self.control = "lease"
        self.paused_until = asyncio.get_running_loop().time() + 30
        self.phase = "paused"
        self.stopping = False

    @property
    def page(self):
        return self.context.pages[0]

    async def snapshot(self, **fields):
        return await control(self, "snapshot", {"tabs": True, **fields}, 30)

    async def first_two(self):
        first = (await self.snapshot())["tab"]
        second = (await self.snapshot(tabId=first["next"]))["tab"]
        return first, second

    async def send(self, action, **fields):
        return await control(self, action, {"ticket": self.control, **fields}, 30)

    @asynccontextmanager
    async def handoff(self):
        self.control, self.phase, self.ready = None, "running", asyncio.Event()
        await control(self, "request", {}, 30)
        try:
            yield
        finally:
            await self.send("release")


async def test_legacy_handoff_never_follows_a_new_first_page():
    s = Viewer()
    _, second = await s.first_two()
    async with s.handoff():
        # The page disappears before automation acknowledges the request.
        original = weakref.ref(s.context.pages.pop(0))
        await asyncio.sleep(0)
        gc.collect()
        assert original() is None
        s.phase = "paused"
        await s.send("heartbeat")
        assert (await control(s, "snapshot", {}, 30))["image"] == "Qg=="
        with pytest.raises(Error, match="tab_missing") as missing:
            await s.send("text", text="stale")
        assert missing.value.status == 409
        s.page.keyboard.insert_text.assert_not_awaited()
        assert (await s.snapshot(tabId=second["id"]))["tab"]["position"] == 1
        await s.send("key", tabId=second["id"], key="Enter")
        s.page.keyboard.press.assert_awaited_once_with("Enter")
    async with s.handoff():
        s.phase = "paused"
        await s.send("text", text="fresh")
        s.page.keyboard.insert_text.assert_awaited_once_with("fresh")


@pytest.mark.parametrize("change", ["closed", "reordered", "empty"])
async def test_legacy_wheel_revalidates_the_first_page_after_moving(change):
    s = Viewer()
    original = s.page

    async def change_first(*_):
        if change == "closed":
            original.closed = True
        elif change == "empty":
            s.context.pages.clear()
        else:
            s.context.pages.reverse()

    original.mouse.move.side_effect = change_first
    async with s.handoff():
        s.phase = "paused"
        with pytest.raises(Error, match="tab_missing"):
            await s.send("wheel", x=0, y=0, deltaY=1)
        original.mouse.move.assert_awaited_once_with(0, 0)
        original.mouse.wheel.assert_not_awaited()
        with pytest.raises(Error, match="tab_missing"):
            await s.send("click", x=0, y=0)
        original.mouse.click.assert_not_awaited()
        assert all(not page.mouse.wheel.called for page in s.context.pages)


async def test_handoff_during_empty_context_allows_only_explicit_targets():
    s = Viewer()
    s.context.pages.clear()
    async with s.handoff():
        with pytest.raises(Error, match="tab_missing"):
            await control(s, "snapshot", {}, 30)
        s.context.pages.append(Page("new"))
        s.phase = "paused"
        with pytest.raises(Error, match="tab_missing"):
            await s.send("key", key="Enter")
        tab = (await s.snapshot())["tab"]
        await s.send("key", tabId=tab["id"], key="Tab")
        s.page.keyboard.press.assert_awaited_once_with("Tab")


async def test_last_page_disappears_during_legacy_capture():
    s = Viewer()

    async def close(**_):
        s.context.pages.clear()
        raise RuntimeError("target closed")

    s.page.screenshot.side_effect = close
    with pytest.raises(Error, match="tab_missing"):
        await control(s, "snapshot", {}, 30)


async def test_only_the_default_context_is_enumerated_without_switching_pages():
    s = Viewer()
    original = s.page
    legacy = await control(s, "snapshot", {}, 30)
    assert legacy == {"image": "QQ==", "state": "paused"}
    assert not hasattr(s, "_viewer_tabs")
    first, second = await s.first_two()
    third = await s.snapshot(tabId=second["next"])
    assert first == {
        "id": first["id"],
        "position": 1,
        "count": 3,
        "previous": None,
        "next": second["id"],
    }
    assert second == {
        "id": first["next"],
        "position": 2,
        "count": 3,
        "previous": first["id"],
        "next": third["tab"]["id"],
    }
    assert third == {
        "image": "Qw==",
        "state": "paused",
        "tab": {
            "id": second["next"],
            "position": 3,
            "count": 3,
            "previous": second["id"],
            "next": None,
        },
    }
    assert len({first["id"], second["id"], third["tab"]["id"]}) == 3
    assert s.page is original
    s.contexts["other"].pages[0].screenshot.assert_not_awaited()


async def test_input_uses_the_same_page_after_reordering_and_requires_control():
    s = Viewer()
    _, second = await s.first_two()
    key = second["id"]
    a, b, c = s.context.pages
    s.context.pages[:] = [a, c, b]
    assert (await s.snapshot(tabId=key))["tab"]["position"] == 3
    with pytest.raises(Error, match="control_expired"):
        await s.send("text", tabId=key, ticket="wrong", text="denied")
    s.phase = "pause_requested"
    with pytest.raises(Error, match="pause_not_confirmed"):
        await s.send("text", tabId=key, text="denied")
    s.phase = "paused"
    await s.send("click", tabId=key, x=1, y=1)
    await s.send("wheel", tabId=key, x=0.5, y=0.25, deltaY=75)
    await s.send("text", tabId=key, text="yes")
    await s.send("key", tabId=key, key="Tab")
    b.mouse.click.assert_awaited_once_with(239, 179)
    b.mouse.move.assert_awaited_once_with(120, 45)
    b.mouse.wheel.assert_awaited_once_with(0, 75)
    b.keyboard.insert_text.assert_awaited_once_with("yes")
    b.keyboard.press.assert_awaited_once_with("Tab")
    for other in (a, c):
        assert not other.mouse.mock_calls and not other.keyboard.mock_calls


async def test_closed_page_and_previous_generation_never_select_a_replacement():
    s = Viewer()
    first, second = await s.first_two()
    removed = weakref.ref(s.context.pages[1])
    s.context.pages[1] = replacement = Page("new")
    await asyncio.sleep(0)
    gc.collect()
    assert removed() is None
    for invalid in (None, [], "", "unknown", second["id"]):
        with pytest.raises(Error, match="tab_missing") as missing:
            await s.snapshot(tabId=invalid)
        assert missing.value.status == 409
        with pytest.raises(Error, match="tab_missing"):
            await s.send("key", tabId=invalid, key="Enter")
    replacement.screenshot.assert_not_awaited()
    replacement.keyboard.press.assert_not_awaited()
    s.id = "replacement"
    with pytest.raises(Error, match="tab_missing"):
        await s.snapshot(tabId=first["id"])
    assert (await s.snapshot())["tab"]["id"] != first["id"]
    s.context.pages.clear()
    with pytest.raises(Error, match="tab_missing"):
        await s.snapshot()


@pytest.mark.parametrize(
    "change,code",
    [
        ("closed", "tab_missing"),
        ("generation", "instance_changed"),
        ("expired", "control_expired"),
    ],
)
async def test_validate_again_after_pointer_move(change, code):
    s = Viewer()
    key = (await s.snapshot())["tab"]["next"]
    page = s.context.pages[1]

    async def change_state(*_):
        if change == "closed":
            page.closed = True
        elif change == "generation":
            s.id = "replacement"
        else:
            s.paused_until = 0

    page.mouse.move.side_effect = change_state
    with pytest.raises(Error, match=code):
        await s.send("wheel", tabId=key, x=0, y=0, deltaY=1)
    page.mouse.wheel.assert_not_awaited()


async def test_capture_rechecks_membership_and_reports_latest_position():
    s = Viewer()
    first, second = await s.first_two()
    a, b, c = s.context.pages

    async def reorder(**_):
        s.context.pages[:] = [c, a, b]
        return b"B"

    b.screenshot.side_effect = reorder
    response = await s.snapshot(tabId=second["id"])
    assert b64decode(response["image"]) == b"B"
    assert response["tab"]["position"] == 3
    assert response["tab"]["previous"] == first["id"]
    assert response["tab"]["next"] is None

    async def close(**_):
        s.context.pages.pop()
        raise RuntimeError("target closed")

    b.screenshot.side_effect = close
    with pytest.raises(Error, match="tab_missing"):
        await s.snapshot(tabId=second["id"])


async def test_distinct_tabs_take_turns_while_readers_of_one_tab_share_the_frame():
    s = Viewer()
    first, second = await s.first_two()
    ids = [first["id"], second["id"], second["next"]]
    active = peak = 0
    entered, release = asyncio.Event(), asyncio.Event()

    def capture(value):
        async def shot(**_):
            nonlocal active, peak
            active += 1
            peak = max(active, peak)
            entered.set()
            try:
                await release.wait()
                await asyncio.sleep(0)
                return value.encode()
            finally:
                active -= 1

        return shot

    for page, value in zip(s.context.pages, "ABC"):
        page.screenshot.reset_mock()
        page.screenshot.side_effect = capture(value)
    async with asyncio.timeout(2):
        tasks = [asyncio.create_task(s.snapshot(tabId=ident)) for ident in ids * 2]
        try:
            await entered.wait()
            await s.send("heartbeat")
            await s.send("key", tabId=second["id"], key="Enter")
        finally:
            release.set()
        frames = await asyncio.gather(*tasks)
    assert [b64decode(frame["image"]) for frame in frames] == [b"A", b"B", b"C"] * 2
    assert [frame["tab"]["id"] for frame in frames] == ids * 2
    assert peak == 1
    assert all(page.screenshot.await_count == 1 for page in s.context.pages)


@pytest.mark.parametrize("cancel", [False, True])
async def test_waiting_viewer_does_not_own_a_different_tabs_capture(cancel):
    s = Viewer()
    first = (await s.snapshot())["tab"]
    a, b, _ = s.context.pages
    started, draining, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def capture(**_):
        started.set()
        try:
            await finish.wait()
        except asyncio.CancelledError:
            draining.set()
            await finish.wait()
        return b"A"

    a.screenshot.side_effect = capture
    async with asyncio.timeout(2):
        current = asyncio.create_task(s.snapshot(tabId=first["id"]))
        await started.wait()
        waiting = asyncio.create_task(s.snapshot(tabId=first["next"]))
        try:
            await asyncio.sleep(0)
            if cancel:
                current.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await current
                await draining.wait()
            else:
                s.context.pages[1] = Page("replacement")
            b.screenshot.assert_not_awaited()
        finally:
            finish.set()
        if cancel:
            assert b64decode((await waiting)["image"]) == b"B"
        else:
            assert b64decode((await current)["image"]) == b"A"
            with pytest.raises(Error, match="tab_missing"):
                await waiting
            b.screenshot.assert_not_awaited()
            s.context.pages[1].screenshot.assert_not_awaited()


async def test_operator_snapshot_follows_program_claim_and_rejects_input_after_release():
    s = Viewer()
    s.phase, s.control, s.control_source = "running", None, "operator"
    s.connections, s.ready = set(), asyncio.Event()
    s.ready.set()
    pending = await control(s, "request", {"deferUntilHeartbeat": True}, 30)
    frame = await s.snapshot()
    assert frame["operatorOnly"] and frame["pendingControl"]
    assert frame["state"] == "running"
    page = s.page
    key = {"ticket": pending["ticket"], "key": "PageDown", "tabId": frame["tab"]["id"]}
    with pytest.raises(Error, match="pause_not_confirmed"):
        await control(s, "key", key, 30)
    assert (await s.send("heartbeat"))["state"] == "paused"
    await control(s, "key", key, 30)
    page.keyboard.press.assert_awaited_once_with("PageDown")
    await s.send("release")
    with pytest.raises(Error, match="control_expired"):
        await control(s, "key", key, 30)
    assert (await s.snapshot())["operatorOnly"]

    async def attach(**_):
        s.control_source = "automation"
        return b"attached"

    page.screenshot.side_effect = attach
    assert "operatorOnly" not in await s.snapshot()
