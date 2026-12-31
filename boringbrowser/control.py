"""Read-only snapshots, cooperative input handoff, and bounded reconnection."""

import asyncio
import base64
import secrets
from weakref import WeakValueDictionary, ref

from .settings import Error, check, new_id


def resume_resident(s):
    """Called only on an authorized, explicit connection request."""
    check(not s.connections and not s.stopping, "instance_busy", 409)
    if s.mode == "resident" and s.phase == "ended":
        s.phase = "running"
    check(s.phase == "running", "instance_busy", 409)


def _forget(s):
    timer = s.timeout_task
    s.timeout_task = s.control = s.paused_until = None
    s._legacy_page = None
    # A later handoff can reach the same phase in the same resident process.
    s._frame_epoch = object()
    if timer is not None and timer is not asyncio.current_task():
        timer.cancel()


def _operator_only(s):
    return getattr(s, "control_source", None) == "operator"


async def _timeout(s):
    """End a confirmed handoff. An unacknowledged request never owned the page."""
    _forget(s)
    if s.stopping:
        return
    if s.phase == "pause_requested":
        s.phase = "running"
    elif s.phase == "paused":
        if _operator_only(s):
            # No program is waiting to resume. Keep the page available read-only.
            s.phase = "running"
            s.ready.set()
            return
        if s.mode != "resident":
            await s.stop()
            return
        # Invalidate in-flight checkpoints, earlier CDP grants and stale control requests.
        # The browser, its original page and its profile lock stay alive.
        s.phase = "expiring"
        s.id = new_id()
        s.ready.set()
        await asyncio.gather(
            s.revoke_remote_routes(),
            *(ws.close(code=1008) for ws in list(s.connections)),
            return_exceptions=True,
        )
        if not s.stopping:
            s.phase = "ended"


async def expire(s, owner):
    # One sleeper per active lease. A heartbeat only moves the monotonic deadline.
    loop = asyncio.get_running_loop()
    while s.control == owner:
        await asyncio.sleep(max(0, s.paused_until - loop.time()))
        async with s.control_lock:
            if s.control == owner and s.paused_until <= loop.time():
                await _timeout(s)
                return


_FIRST = object()


def _tab(s, wanted):
    """Resolve only live default-context pages. Keep no closed page alive."""
    generation, tabs = getattr(s, "_viewer_tabs", (None, None))
    if generation != s.id:
        tabs = WeakValueDictionary()
        s._viewer_tabs = (s.id, tabs)
    pages = [p for p in s.context.pages if not p.is_closed()]
    check(pages and (wanted is _FIRST or isinstance(wanted, str)), "tab_missing", 409)
    page = pages[0] if wanted is _FIRST else tabs.get(wanted)
    index = next((i for i, p in enumerate(pages) if p is page), None)
    check(index is not None, "tab_missing", 409)

    def token(i):
        if 0 <= i < len(pages):
            for ident, known in tabs.items():
                if known is pages[i]:
                    return ident
            ident = new_id()
            tabs[ident] = pages[i]
            return ident
        return None

    return page, {
        "id": token(index),
        "position": index + 1,
        "count": len(pages),
        "previous": token(index - 1),
        "next": token(index + 1),
    }


def _first_page(s, *, required=True):
    # Session.page indexes context.pages[0]. During close it can be gone
    # or still occupy that slot after the page has closed.
    try:
        page = getattr(s, "page", None)
    except IndexError:
        page = None
    if hasattr(page, "is_closed") and page.is_closed():
        page = None
    check(not required or page is not None, "tab_missing", 409)
    return page


def _input_page(s, data):
    if "tabId" in data:
        return _tab(s, data["tabId"])[0]
    # Never send a legacy ticket's input to a tab that moved into slot zero.
    page = _first_page(s)
    if hasattr(s, "_legacy_page"):
        check(s._legacy_page and s._legacy_page() is page, "tab_missing", 409)
    return page


async def _capture(page):
    image = await page.screenshot(type="jpeg", quality=68, scale="css", timeout=4000)
    return base64.b64encode(image).decode()


def _frame_key(s):
    return s.id, s.phase, getattr(s, "_frame_epoch", None)


class _Frame:
    def __init__(self, s, page):
        self.key = _frame_key(s)
        self.page = page
        self.readers = 0
        self.task = asyncio.create_task(_capture(page))

        def discard(done):
            if s._frame is self:
                s._frame = None
            if not done.cancelled():
                done.exception()  # All viewers may have disconnected.

        self.task.add_done_callback(discard)

    def matches(self, s, page):
        return self.page is page and self.key == _frame_key(s)

    async def wait(self):
        self.readers += 1
        try:
            # A cancelled viewer cannot cancel a capture another reader needs.
            await asyncio.wait((self.task,))
        finally:
            self.readers -= 1
            if not self.readers and not self.task.done() and self.key is not None:
                self.key = None
                self.task.cancel()


async def _snapshot(s, data):
    generation = s.id
    tabs = data.get("tabs", False)
    check(type(tabs) is bool and (tabs or "tabId" not in data))
    if tabs:
        page, tab = _tab(s, data.get("tabId", _FIRST))
    else:
        page = _first_page(s)
    # Drain stale work before retrying once. Never hold the input/heartbeat
    # lock or run parallel screenshots, even when cancellation takes time.
    async with asyncio.timeout(4):
        attempts = 0
        while attempts < 2:
            frame = getattr(s, "_frame", None)
            if frame is None or frame.task.done():
                frame = s._frame = _Frame(s, page)
            if frame.matches(s, page):
                attempts += 1
                await frame.wait()
            else:
                # Waiting for another tab neither owns its capture nor uses a retry.
                await asyncio.wait((frame.task,))
            check(generation == s.id and not s.stopping, "instance_changed", 409)
            if tabs:
                page, tab = _tab(s, tab["id"])
            else:
                page = _first_page(s)
            if frame.matches(s, page):
                result = {"image": frame.task.result(), "state": s.phase}
                if _operator_only(s):
                    result["operatorOnly"] = True
                if s.phase == "running" and getattr(s, "control", None):
                    result["pendingControl"] = True
                if tabs:
                    result["tab"] = tab
                return result
    raise Error("operation_failed", 502)


async def control(s, action, data, grace):
    if action == "snapshot":
        return await _snapshot(s, data)
    if action in ("request", "heartbeat"):
        check(type(grace) in (int, float) and 0 < grace < float("inf"))

    generation = s.id
    async with s.control_lock:
        check(s.id == generation, "instance_changed", 409)
        now = asyncio.get_running_loop().time()
        # Reject stale requests even when the event loop has not run the timer yet.
        if s.control and s.paused_until <= now:
            await _timeout(s)
            raise Error("control_expired", 403)
        if action == "request":
            deferred = data.get("deferUntilHeartbeat", False)
            check(type(deferred) is bool)
            deferred = deferred or _operator_only(s)
            check(s.phase == "running" and not s.control, "control_busy", 409)
            page = _first_page(s, required=False)
            try:
                s._legacy_page = ref(page)
            except TypeError:
                # No trackable page. Explicit tab IDs can still be used.
                s._legacy_page = None
            s.control = secrets.token_hex(24)
            # Wait for proof that the UI actually received the ticket.
            # A lost reply must not suspend an unattended program.
            if not deferred:
                s.phase = "pause_requested"
            s.paused_until = now + (min(10, grace) if deferred else grace)
            s.timeout_task = asyncio.create_task(expire(s, s.control))
            return {"ticket": s.control, "reconnectSeconds": grace}
        check(
            s.control and s.control == data.get("ticket") and not s.stopping,
            "control_expired",
            403,
        )
        if action == "heartbeat":
            if s.phase == "running":
                if _operator_only(s) and not s.connections:
                    s.phase = "paused"
                    s.ready.clear()
                else:
                    s.phase = "pause_requested"
            s.paused_until = now + grace
            return {"state": s.phase, "reconnectSeconds": grace}
        if action == "release":
            _forget(s)
            s.phase = "running"
            s.ready.set()
            return {}
        check(s.phase == "paused", "pause_not_confirmed", 409)
        if action not in ("click", "wheel", "text", "key"):
            raise Error("unknown_action", 404)
        page = _input_page(s, data)
        try:
            return await _input(s, page, action, data)
        finally:
            # Input may have reached the page even if its reply was lost.
            frame = getattr(s, "_frame", None)
            if frame is None or frame.page is page:
                s._frame_epoch = object()


async def _input(s, page, action, data):
    generation = s.id

    def current():
        check(s.id == generation, "instance_changed", 409)
        check(
            not s.stopping
            and s.phase == "paused"
            and s.control == data["ticket"]
            and s.paused_until > asyncio.get_running_loop().time(),
            "control_expired",
            403,
        )
        check(_input_page(s, data) is page, "tab_missing", 409)

    async def perform(command):
        try:
            await command
        except Exception:
            current()
            raise
        current()

    if action in ("click", "wheel"):
        x, y = data.get("x"), data.get("y")
        check(all(type(v) in (int, float) and 0 <= v <= 1 for v in (x, y)))
        viewport = page.viewport_size
        check(viewport, "no_viewport", 409)
        x = min(x * viewport["width"], viewport["width"] - 1)
        y = min(y * viewport["height"], viewport["height"] - 1)
        if action == "click":
            await perform(page.mouse.click(x, y))
        else:
            dx, dy = data.get("deltaX", 0), data.get("deltaY", 0)
            check(all(type(v) in (int, float) and -1200 <= v <= 1200 for v in (dx, dy)))
            check(dx or dy)
            await perform(page.mouse.move(x, y))
            await perform(page.mouse.wheel(dx, dy))
    elif action == "text":
        text = data.get("text")
        check(isinstance(text, str) and 0 < len(text) <= 2048)
        await perform(page.keyboard.insert_text(text))
    elif action == "key":
        key = data.get("key")
        check(
            key
            in (
                "Tab",
                "Enter",
                "Escape",
                "Backspace",
                "ArrowDown",
                "ArrowUp",
                "ArrowLeft",
                "ArrowRight",
                "PageUp",
                "PageDown",
                "Home",
                "End",
            )
        )
        await perform(page.keyboard.press(key))
    return {}


async def cookies(s, action, data, *, validate=None):
    ident = data.get("context", "default")
    check(isinstance(ident, str), "context_not_found", 404)
    context = s.contexts.get(ident)
    check(context is not None, "context_not_found", 404)
    if action == "get":
        return await context.cookies()
    if action == "set":
        if validate is None:
            from .cookies import validate_cookies as validate

        incoming = validate(data.get("cookies"))
        await context.add_cookies(incoming)
    elif action == "clear":
        await context.clear_cookies()
    else:
        raise Error("unknown_action", 404)
    return {}
