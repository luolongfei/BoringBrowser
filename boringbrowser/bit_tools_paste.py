# SPDX-License-Identifier: GPL-3.0-only
"""Paste only into a pre-authorized, foreground, editable desktop target."""

import asyncio
import json
import re
import subprocess

from playwright.async_api import Error as PlaywrightError

from ._lifecycle import protected
from .resources import process_start
from .settings import Error, check
from .window_layout import _detach, x11
from .x11_displays import local_environment

# A normal keyboard shortcut can cross a navigation between checking the URL
# and dispatching input. Bind a one-shot operation to this document instead.
# No clipboard value crosses the browser boundary, even on a failed check.
_PREPARE = """
async url => {
    const target = document.activeElement;
    const limit = 2000;
    const deadline = performance.now() + limit;
    let timer, frame;
    const ready = () => {
        if (performance.now() >= deadline || !isSecureContext ||
            location.href !== url || !document.hasFocus() ||
            document.visibilityState !== 'visible' || target !== document.activeElement ||
            !(target instanceof HTMLTextAreaElement ||
              (target instanceof HTMLInputElement &&
               ['text', 'search', 'tel', 'url', 'email'].includes(target.type))) ||
            target.readOnly || target.matches(':disabled') ||
            !target.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) {
            return false;
        }
        const rect = target.getBoundingClientRect();
        return document.elementFromPoint(rect.x + rect.width/2, rect.y + rect.height/2) === target;
    };
    try {
        if (!ready()) return false;
        // A hidden tab can defer both timers and animation frames. Check the
        // monotonic deadline again before the one read and before insertion.
        const timeout = new Promise(resolve => { timer = setTimeout(resolve, limit); });
        const permission = await Promise.race([
            navigator.permissions.query({name: 'clipboard-read'}), timeout
        ]);
        if (permission?.state !== 'granted' || !ready()) return false;
        const painted = await Promise.race([
            new Promise(resolve => { frame = requestAnimationFrame(() => resolve(true)); }),
            timeout
        ]);
        if (!painted || !ready() || permission.state !== 'granted') return false;
        const text = await Promise.race([navigator.clipboard.readText(), timeout]);
        if (typeof text !== 'string' || !text || text.length > 16384 || !ready()) return false;
        return () => {
            try {
                return permission.state === 'granted' && ready() &&
                    document.execCommand('insertText', false, text);
            } catch { return false; }
        };
    } catch { return false; }
    finally {
        if (timer !== undefined) clearTimeout(timer);
        if (frame !== undefined) cancelAnimationFrame(frame);
    }
}
"""


def _property(env, *args):
    # Only the two numeric EWMH properties below. No shell, user paths or titles.
    return subprocess.run(
        ["/usr/bin/xprop", "-len", "32", *args],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=0.5,
    ).stdout.strip()


def _foreground(pid, birth):
    check(x11() and birth is not None, "x11_required", 422)
    env, _ = local_environment()
    try:
        active = re.fullmatch(
            rb"_NET_ACTIVE_WINDOW\(WINDOW\): window id # (0x[0-9a-fA-F]{1,8})",
            _property(env, "-root", "_NET_ACTIVE_WINDOW"),
        )
        check(active and int(active[1], 16) > 0, "no_desktop_window", 409)
        window = active[1].decode("ascii")
        owner = _property(env, "-id", window, "_NET_WM_PID")
    except (OSError, subprocess.SubprocessError):
        raise Error("display_unavailable", 409) from None
    check(
        owner == f"_NET_WM_PID(CARDINAL) = {pid}".encode()
        and process_start(pid) == birth,
        "window_changed",
        409,
    )
    return env["DISPLAY"], window


def _current(session, generation, url):
    check(session.id == generation, "instance_changed", 409)
    check(
        session.driver.running.get(session.env) is session
        and session.phase == "running"
        and not session.stopping,
        "instance_busy",
        409,
    )
    check(not session.control, "control_busy", 409)
    check(session.headed, "no_desktop_window", 409)
    check(
        not session.browsing.get("blockClipboard")
        and not session.browsing.get("blockClipboardRead"),
        "forbidden",
        403,
    )
    # Playwright can report active focus even on background tabs. Fail
    # closed for multiple pages/contexts rather than selecting an arbitrary one.
    check(
        session.browser.contexts == [session.context]
        and len(session.context.pages) == 1,
        "no_desktop_window",
        409,
    )
    page = session.page
    check(not page.is_closed() and page.url == url, "tab_missing", 409)
    return page


async def _attempt(session, url):
    generation = session.id
    page = _current(session, generation, url)

    def verify():
        check(_current(session, generation, url) is page, "window_changed", 409)

    async def focus():
        active = await protected(
            asyncio.to_thread(_foreground, session.pid, session._pid_start)
        )
        verify()
        return active

    window = await focus()
    cdp = await protected(session.context.new_cdp_session(page), _detach)
    try:
        tree = await cdp.send("Page.getFrameTree")
        world = await cdp.send(
            "Page.createIsolatedWorld",
            {"frameId": tree["frameTree"]["frame"]["id"], "worldName": "BBLocalPaste"},
        )
        verify()
        # The temporary function and its closed-over string stay in Chromium.
        # A timeout while waiting for the read cannot schedule a future paste.
        pending = await cdp.send(
            "Runtime.evaluate",
            {
                "expression": f"({_PREPARE})({json.dumps(url)})",
                "contextId": world["executionContextId"],
                "awaitPromise": True,
                "returnByValue": False,
                "userGesture": False,
                "silent": True,
            },
        )
        result = pending["result"]
        check(
            result["type"] == "function" and result.get("objectId"),
            "forbidden",
            403,
        )
        check(await focus() == window, "window_changed", 409)
        response = await cdp.send(
            "Runtime.callFunctionOn",
            {
                "objectId": result["objectId"],
                "functionDeclaration": "function() { return this() === true; }",
                "returnByValue": True,
                "userGesture": False,
                "silent": True,
            },
        )
        verify()
        check(response["result"].get("value") is True, "window_changed", 409)
        return True
    finally:
        # Detaching releases any remote object, including on timeout/navigation.
        await protected(_detach(cdp))


async def paste(session, url):
    check(not session.control_lock.locked(), "control_busy", 409)
    async with session.control_lock:
        try:
            async with asyncio.timeout(4):
                return await _attempt(session, url)
        except (PlaywrightError, TimeoutError, KeyError, IndexError):
            raise Error("operation_failed", 409) from None
