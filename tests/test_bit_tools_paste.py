# SPDX-License-Identifier: GPL-3.0-only
"""No test contacts an X server or the system clipboard."""

import asyncio
import json
import os
import subprocess
import sys
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from playwright.async_api import Error as PlaywrightError

from boringbrowser import Driver, Error, window_layout
from boringbrowser import bit_tools_paste as paste
from boringbrowser.api import API
from boringbrowser.bit_tools import BitTools
from boringbrowser.server import handle, unix_app

_PATH = "/autopaste"
_URL = "https://example.test/form?a=1#input"
_DATA = {"browserId": "sample", "url": _URL}


@pytest.fixture
def local(monkeypatch):
    monkeypatch.delenv("BB_BIT_EXCEL_FILES", raising=False)
    monkeypatch.setenv("BB_BIT_PASTE_TARGETS", json.dumps({"sample": [_URL]}))
    monkeypatch.setattr(window_layout, "x11", lambda: True)
    monkeypatch.setattr(paste, "_foreground", Mock(return_value=(":99", "0x11")))
    cdp = SimpleNamespace(
        send=AsyncMock(
            side_effect=[
                {"frameTree": {"frame": {"id": "top"}}},
                {"executionContextId": 25},
                {"result": {"type": "function", "objectId": "ticket"}},
                {"result": {"type": "boolean", "value": True}},
            ]
        ),
        detach=AsyncMock(),
    )
    page = SimpleNamespace(url=_URL, is_closed=lambda: False)
    context = SimpleNamespace(pages=[page], new_cdp_session=AsyncMock(return_value=cdp))
    profile = {"id": "sample", "groupId": "default"}
    driver = SimpleNamespace(
        store=SimpleNamespace(data={"profiles": {"sample": profile}}), running={}
    )
    session = SimpleNamespace(
        driver=driver,
        env="sample",
        id="instance",
        phase="running",
        stopping=False,
        control=None,
        control_lock=asyncio.Lock(),
        headed=True,
        pid=73,
        _pid_start=4,
        browsing={},
        browser=SimpleNamespace(contexts=[context]),
        context=context,
        page=page,
    )
    driver.running["sample"] = session
    return API(driver, None, desktop=True), session, cdp


@pytest.mark.parametrize(
    "value",
    [
        "[]",
        '{"x":["https://example.test/"],"x":["https://example.test/"]}',
        '{"x":[]}',
        '{"x":true}',
        '{"x":["https://person@example.test"]}',
        '{"x":["http://example.test/"]}',
        '{"x":["file:///tmp/example"]}',
    ],
)
def test_allowlist_rejects_ambiguous_or_insecure_targets(monkeypatch, value):
    monkeypatch.delenv("BB_BIT_EXCEL_FILES", raising=False)
    monkeypatch.setenv("BB_BIT_PASTE_TARGETS", value)
    with pytest.raises(Error):
        BitTools()


async def test_approved_paste_returns_only_success(local):
    api, session, cdp = local
    result, status = await handle(api, _PATH, _DATA, "*", False)
    assert status == 200 and result == {"success": True, "data": True}
    assert paste._foreground.call_count == 2
    session.context.new_cdp_session.assert_awaited_once_with(session.page)
    tree, world, prepare, insert = cdp.send.await_args_list
    assert tree.args == ("Page.getFrameTree",)
    assert world.args[0] == "Page.createIsolatedWorld"
    assert world.args[1] == {"frameId": "top", "worldName": "BBLocalPaste"}
    assert prepare.args[0] == "Runtime.evaluate"
    assert prepare.args[1]["userGesture"] is False
    assert prepare.args[1]["contextId"] == 25
    assert prepare.args[1]["returnByValue"] is False
    assert insert.args[0] == "Runtime.callFunctionOn"
    assert insert.args[1]["objectId"] == "ticket" and not insert.args[1]["userGesture"]
    cdp.detach.assert_awaited_once()


@pytest.mark.parametrize(
    "patch",
    [
        {"browserId": "other"},
        {"browserId": []},
        {"url": _URL + "x"},
        {"url": "https://example.test/form?a=1"},
        {"url": {}},
        {"instanceId": "stale"},
        {"text": "not accepted"},
        {"context": "other"},
        {"tabId": "other"},
    ],
)
async def test_denied_request_never_touches_desktop(local, patch):
    api, session, _ = local
    with pytest.raises(Error):
        await api.dispatch(_PATH, {**_DATA, **patch}, "*")
    paste._foreground.assert_not_called()
    session.context.new_cdp_session.assert_not_awaited()


@pytest.mark.parametrize(
    "patch",
    [
        {"phase": "paused"},
        {"phase": "pause_requested"},
        {"phase": "ended"},
        {"stopping": True},
        {"control": "owner"},
        {"headed": False},
        {"browsing": {"blockClipboard": True}},
        {"browsing": {"blockClipboardRead": True}},
    ],
)
async def test_refuse_handoff_or_denied_clipboard(local, patch):
    api, session, _ = local
    vars(session).update(patch)
    with pytest.raises(Error):
        await api.dispatch(_PATH, _DATA, "*")
    paste._foreground.assert_not_called()
    session.context.new_cdp_session.assert_not_awaited()


@pytest.mark.parametrize("what", ["url", "tab", "context", "closed", "lock", "busy"])
async def test_target_cannot_be_ambiguous_or_busy(local, what):
    api, session, _ = local
    if what == "url":
        session.page.url += "/"
    elif what == "tab":
        session.context.pages.append(object())
    elif what == "context":
        session.browser.contexts.append(object())
    elif what == "closed":
        session.page.is_closed = lambda: True
    elif what == "lock":
        await session.control_lock.acquire()
    else:
        await api.bit_tools._pasting.acquire()
    with pytest.raises(Error):
        await api.dispatch(_PATH, _DATA, "*")
    paste._foreground.assert_not_called()
    session.context.new_cdp_session.assert_not_awaited()


@pytest.mark.parametrize(
    "change",
    [
        "handoff",
        "navigation",
        "generation",
        "window",
        "display",
        "replacement",
        "stop",
        "clipboard",
        "closed",
    ],
)
async def test_recheck_after_delayed_permission(local, change):
    api, session, cdp = local
    old = cdp.send.side_effect

    def respond(method, *payload):
        if method == "Runtime.evaluate":
            if change == "handoff":
                session.control = "owner"
            if change == "navigation":
                session.page.url += "#new"
            if change == "generation":
                session.id = "different"
            if change == "window":
                paste._foreground.return_value = (":99", "0x12")
            if change == "display":
                paste._foreground.return_value = (":98", "0x11")
            if change == "replacement":
                session.driver.running["sample"] = object()
            if change == "stop":
                session.stopping = True
            if change == "clipboard":
                session.browsing["blockClipboard"] = True
            if change == "closed":
                session.page.is_closed = lambda: True
        return next(old)

    cdp.send.side_effect = respond
    with pytest.raises(Error):
        await api.dispatch(_PATH, _DATA, "*")
    assert cdp.send.await_count == 3
    cdp.detach.assert_awaited_once()
    assert not session.control_lock.locked()


async def test_disconnect_before_commit_cannot_queue_a_paste(local):
    api, session, cdp = local
    replies = cdp.send.side_effect
    ready, finish = asyncio.Event(), asyncio.Event()

    async def respond(method, *args):
        if method == "Runtime.evaluate":
            ready.set()
            await finish.wait()
        return next(replies)

    cdp.send.side_effect = respond
    app = unix_app(api, {"synthetic": "*"})
    request = SimpleNamespace(
        headers={"X-Internal-Desktop": "1", "X-Api-Key": "synthetic"},
        path=_PATH,
        content_type="application/json",
        json=AsyncMock(return_value=_DATA),
    )
    route = next(iter(app.router.routes()))
    pending = asyncio.create_task(route.handler(request))
    await asyncio.wait_for(ready.wait(), 2)
    pending.cancel()
    await asyncio.sleep(0)
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert cdp.send.await_count == 3
    cdp.detach.assert_awaited_once()
    assert not session.control_lock.locked() and not api.bit_tools._pasting.locked()


@pytest.mark.parametrize("blocked", [1, 2])
async def test_cancelled_probe_finishes_before_releasing_locks(
    local, monkeypatch, blocked
):
    api, session, cdp = local
    loop = asyncio.get_running_loop()
    waiting, finish = asyncio.Event(), threading.Event()
    calls = 0

    def probe(*_):
        nonlocal calls
        calls += 1
        if calls == blocked:
            loop.call_soon_threadsafe(waiting.set)
            assert finish.wait(5)
        return ":99", "0x11"

    monkeypatch.setattr(paste, "_foreground", probe)
    pending = asyncio.create_task(api.dispatch(_PATH, _DATA, "*"))
    try:
        await asyncio.wait_for(waiting.wait(), 2)
        for _ in range(2):
            pending.cancel()
            await asyncio.sleep(0)
        assert session.control_lock.locked() and api.bit_tools._pasting.locked()
        cdp.detach.assert_not_awaited()
        with pytest.raises(Error, match="^too_many_requests$"):
            await api.dispatch(_PATH, _DATA, "*")
    finally:
        finish.set()
        await asyncio.gather(pending, return_exceptions=True)
    assert pending.cancelled() and calls == blocked
    assert cdp.send.await_count == (0 if blocked == 1 else 3)
    assert cdp.detach.await_count == blocked - 1
    assert not session.control_lock.locked() and not api.bit_tools._pasting.locked()


@pytest.mark.parametrize("failed", ["prepare", "insert", "error", "cancel"])
async def test_failure_does_not_expose_results_or_retain_session(local, failed):
    api, session, cdp = local
    old = cdp.send.side_effect
    marker = "synthetic failure marker"

    def respond(method, *payload):
        if method == "Runtime.evaluate":
            if failed == "prepare":
                return {"result": {"type": "boolean", "value": False}}
            if failed == "error":
                raise PlaywrightError(marker)
            if failed == "cancel":
                raise asyncio.CancelledError
        if method == "Runtime.callFunctionOn":
            return {"result": {"type": "string", "value": marker}}
        return next(old)

    cdp.send.side_effect = respond
    if failed == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await api.dispatch(_PATH, _DATA, "*")
    else:
        result, status = await handle(api, _PATH, _DATA, "*", False)
        assert not result["success"] and status == 200 and marker not in str(result)
    cdp.detach.assert_awaited_once()
    assert not session.control_lock.locked() and not api.bit_tools._pasting.locked()


@pytest.mark.parametrize(
    "window,owner,birth",
    [
        (b"0x1", b"73", 4),
        (b"0x1", b"73", 5),
        (b"0x1", b"731", 4),
        (b"0x0", b"73", 4),
        (b"0x1; other", b"73", 4),
        (b"0x1, 0x2", b"73", 4),
    ],
)
def test_x11_checks_identity_with_fixed_read_only_invocations(
    monkeypatch, window, owner, birth
):
    monkeypatch.setattr(paste, "x11", lambda: True)
    monkeypatch.setattr(paste, "process_start", lambda _: birth)
    monkeypatch.setenv("BB_KEYS", "never forward")
    monkeypatch.setenv("DISPLAY", "unix:99.1")
    monkeypatch.setenv("XAUTHORITY", "/tmp/fixture/Xauthority")
    monkeypatch.setenv("HOME", "/tmp/fixture")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    def run(argv, **kwargs):
        assert argv[:3] == ["/usr/bin/xprop", "-len", "32"]
        assert not kwargs.get("shell")
        assert kwargs["env"] == {
            "DISPLAY": "unix:99.1",
            "LC_ALL": "C",
            "HOME": "/tmp/fixture",
            "XAUTHORITY": "/tmp/fixture/Xauthority",
        }
        assert kwargs["timeout"] <= 1 and kwargs["stdin"] == subprocess.DEVNULL
        if argv[3:] == ["-root", "_NET_ACTIVE_WINDOW"]:
            # Both identity reads must use the same validated snapshot.
            monkeypatch.setenv("DISPLAY", "host.invalid:1")
            monkeypatch.setenv("XAUTHORITY", "/tmp/other")
            return SimpleNamespace(
                stdout=b"_NET_ACTIVE_WINDOW(WINDOW): window id # " + window + b"\n"
            )
        assert argv[3:] == ["-id", "0x1", "_NET_WM_PID"]
        return SimpleNamespace(stdout=b"_NET_WM_PID(CARDINAL) = " + owner + b"\n")

    monkeypatch.setattr(subprocess, "run", run)
    if (window, owner, birth) == (b"0x1", b"73", 4):
        assert paste._foreground(73, 4) == ("unix:99.1", "0x1")
    else:
        with pytest.raises(Error):
            paste._foreground(73, 4)


@pytest.mark.parametrize(
    "display",
    ["", "host.invalid:1", "localhost:10.0", ":1\n", "unix:1/2", ":９", ":99"],
)
def test_foreground_refuses_remote_malformed_or_wayland_display(monkeypatch, display):
    monkeypatch.setattr(paste, "x11", lambda: True)
    monkeypatch.setenv("DISPLAY", display)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0" if display == ":99" else "")
    run = Mock()
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(Error, match="x11_required"):
        paste._foreground(73, 4)
    run.assert_not_called()


@pytest.mark.skipif(
    os.getenv("GITHUB_ACTIONS") != "true" or sys.platform != "linux",
    reason="Hosted Linux Chromium only. Local tests use a fake CDP session.",
)
async def test_synthetic_document_focus_and_paste(local, tmp_path, monkeypatch):
    # Pass a lexical navigator stub into the isolated world. No clipboard or
    # browser permissions are read, changed or granted by this test.
    api, session, _ = local
    script = paste._PREPARE

    def synthetic(state="granted", before=""):
        monkeypatch.setattr(
            paste,
            "_PREPARE",
            """
            (navigator => ("""
            + script
            + """))({
                permissions:{query:async()=>({state:"""
            + json.dumps(state)
            + """})},
                clipboard:{readText:async()=>{"""
            + before
            + """;return '测试 example';}}
            })
        """,
        )

    synthetic()
    async with Driver(tmp_path / "synthetic") as driver:
        async with await driver.launch() as actual:
            # Real browser DOM and CDP, synthetic X11 identity and clipboard.
            session.context = actual.context
            session.page = actual.page
            session.browser = actual.browser
            page = actual.page
            await page.route(
                "**/*",
                lambda route: route.fulfill(
                    status=200,
                    content_type="text/html",
                    body='<input id="a"><textarea id="b"></textarea><input id="secret" type="password">',
                ),
            )
            await page.goto(_URL)
            await page.focus("#a")
            assert await api.dispatch(_PATH, _DATA, "*") is True
            assert await page.input_value("#a") == "测试 example"
            await page.focus("#b")
            synthetic("prompt")
            with pytest.raises(Error):
                await api.dispatch(_PATH, _DATA, "*")
            synthetic(before="await new Promise(() => {})")
            with pytest.raises(Error, match="^forbidden$"):
                await api.dispatch(_PATH, _DATA, "*")
            assert await page.input_value("#b") == ""
            synthetic(before="document.querySelector('#a').focus()")
            with pytest.raises(Error):
                await api.dispatch(_PATH, _DATA, "*")
            assert await page.input_value("#b") == ""
            await page.focus("#secret")
            synthetic()
            with pytest.raises(Error):
                await api.dispatch(_PATH, _DATA, "*")
            assert await page.input_value("#secret") == ""
            await page.evaluate("history.replaceState(null,'','/different')")
            with pytest.raises(Error, match="^tab_missing$"):
                await api.dispatch(_PATH, _DATA, "*")
