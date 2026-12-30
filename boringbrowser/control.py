"""Read-only snapshots, cooperative input handoff, and bounded reconnection."""

import asyncio
import base64
import secrets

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
    if timer is not None and timer is not asyncio.current_task():
        timer.cancel()


async def _timeout(s):
    """End a confirmed handoff. An unacknowledged request never owned the page."""
    _forget(s)
    if s.stopping:
        return
    if s.phase == "pause_requested":
        s.phase = "running"
    elif s.phase == "paused":
        if s.mode != "resident":
            await s.stop()
            return
        # Invalidate in-flight checkpoints, earlier CDP grants and stale control requests.
        # The browser, its original page and its profile lock stay alive.
        s.phase = "expiring"
        s.id = new_id()
        s.ready.set()
        await asyncio.gather(
            *(ws.close(code=1008) for ws in list(s.connections)), return_exceptions=True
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


async def control(s, action, data, grace):
    if action == "snapshot":
        b = await s.page.screenshot(type="jpeg", quality=68, scale="css", timeout=4000)
        return {"image": base64.b64encode(b).decode(), "state": s.phase}

    async with s.control_lock:
        now = asyncio.get_running_loop().time()
        # Reject stale requests even when the event loop has not run the timer yet.
        if s.control and s.paused_until <= now:
            await _timeout(s)
            raise Error("control_expired", 403)
        if action == "request":
            check(s.phase == "running" and not s.control, "control_busy", 409)
            s.control = secrets.token_hex(24)
            s.phase = "pause_requested"
            s.paused_until = now + grace
            s.timeout_task = asyncio.create_task(expire(s, s.control))
            return {"ticket": s.control}
        check(
            s.control and s.control == data.get("ticket") and not s.stopping,
            "control_expired",
            403,
        )
        if action == "heartbeat":
            s.paused_until = now + grace
            return {"state": s.phase}
        if action == "release":
            _forget(s)
            s.phase = "running"
            s.ready.set()
            return {}
        check(s.phase == "paused", "pause_not_confirmed", 409)
        return await _input(s, action, data)


async def _input(s, action, data):
    if action == "click":
        x, y = data.get("x"), data.get("y")
        check(all(type(v) in (int, float) and 0 <= v <= 1 for v in (x, y)))
        viewport = s.page.viewport_size
        check(viewport, "no_viewport", 409)
        await s.page.mouse.click(x * viewport["width"], y * viewport["height"])
    elif action == "text":
        text = data.get("text")
        check(isinstance(text, str) and 0 < len(text) <= 2048)
        await s.page.keyboard.insert_text(text)
    elif action == "key":
        key = data.get("key")
        check(key in ("Tab", "Enter", "Escape", "Backspace", "ArrowDown", "ArrowUp"))
        await s.page.keyboard.press(key)
    else:
        raise Error("unknown_action", 404)
    return {}


async def cookies(s, action, data):
    context = s.contexts.get(data.get("context", "default"))
    check(context, "context_not_found", 404)
    if action == "get":
        return await context.cookies()
    if action == "set":
        incoming = data.get("cookies")
        check(isinstance(incoming, list) and len(incoming) <= 5000, "invalid_cookies")
        for c in incoming:
            check(
                isinstance(c, dict)
                and isinstance(c.get("name"), str)
                and isinstance(c.get("value"), str)
                and (c.get("url") or (c.get("domain") and c.get("path"))),
                "invalid_cookies",
            )
        await context.add_cookies(incoming)
    elif action == "clear":
        await context.clear_cookies()
    else:
        raise Error("unknown_action", 404)
    return {}
