# SPDX-License-Identifier: GPL-3.0-only
"""Arrange only the first default-context window of each authorized X11 session."""

import asyncio
import os
import sys
from contextlib import AsyncExitStack, suppress

from playwright.async_api import Error as PlaywrightError

from ._lifecycle import protected
from .compat import selected_ids
from .settings import Error, check

_SELECTION = {"ids", "seqlist", "orderBy", "screenId"}
_GEOMETRY = {
    "startX",
    "startY",
    "width",
    "height",
    "col",
    "spaceX",
    "spaceY",
    "offsetX",
    "offsetY",
}
_BOUNDS = ("left", "top", "width", "height")


def x11():
    return (
        sys.platform == "linux"
        and os.getenv("DISPLAY")
        and not os.getenv("WAYLAND_DISPLAY")
    )


def _select(sessions, data, flexible):
    check(isinstance(data, dict) and type(flexible) is bool)
    fields = _SELECTION if flexible else _SELECTION | _GEOMETRY | {"type"}
    check(data.keys() <= fields, "unsupported_field", 422)
    check(data.get("orderBy", "asc") in ("asc", "desc"))
    check(type(data.get("screenId", 1)) is int and data.get("screenId", 1) > 0)
    if not flexible:
        check(data.get("type") in ("box", "diagonal"))
        for key in data.keys() & _GEOMETRY:
            check(type(data[key]) is int and abs(data[key]) < 2**31)
        check(data.get("width", 0) >= 500 and data.get("height", 0) >= 200)
        check(data.get("spaceX", 0) >= 0 and data.get("spaceY", 0) >= 0)
        if data["type"] == "box":
            check(data.get("col", 0) > 0)
        else:
            check({"offsetX", "offsetY"} <= data.keys())

    rows = list(sessions)
    if "ids" in data:
        wanted = selected_ids(data)
        rows = [s for s in rows if s.env in wanted]
        check(len(rows) == len(wanted), "not_found", 404)
    elif "seqlist" in data:
        seq = data["seqlist"]
        check(isinstance(seq, list) and (seq or flexible))
        check(all(type(i) is int and i > 0 for i in seq))
        if seq:
            wanted = set(seq)
            rows = [s for s in rows if s.profile["seq"] in wanted]
            check({s.profile["seq"] for s in rows} == wanted, "not_found", 404)
            check(len(rows) == len(wanted), "ambiguous_sequence", 409)
    check(rows, "no_desktop_window", 409)
    check(len({s.env for s in rows}) == len(rows))
    check(all(s.driver is rows[0].driver for s in rows), "foreign_session", 409)
    return sorted(
        rows, key=lambda s: s.profile["seq"], reverse=data.get("orderBy") == "desc"
    )


def _plan(data, area, count, flexible):
    width, height = area["width"], area["height"]
    if flexible:
        # Fit every window. Prefer the largest short side, then the most area.
        choices = []
        for cols in range(1, count + 1):
            rows = (count + cols - 1) // cols
            w, h = width // cols, height // rows
            if w >= 500 and h >= 200:
                choices.append((min(w, h), w * h, cols, w, h))
        check(choices, "layout_does_not_fit", 422)
        _, _, cols, w, h = max(choices)
        # X11 Chromium shrinks both axes when a normal window covers the
        # exact display. Leave one pixel on a single edge for a lone window.
        if count == 1:
            if w > 500:
                w -= 1
            elif h > 200:
                h -= 1
    else:
        cols, w, h = data.get("col", 1), data["width"], data["height"]

    result = []
    for i in range(count):
        x, y = data.get("startX", 0), data.get("startY", 0)
        if data.get("type") == "diagonal":
            x += i * data["offsetX"]
            y += i * data["offsetY"]
        else:
            x += (i % cols) * (w + data.get("spaceX", 0))
            y += (i // cols) * (h + data.get("spaceY", 0))
        check(0 <= x <= width - w and 0 <= y <= height - h, "layout_does_not_fit", 422)
        result.append(dict(left=area["x"] + x, top=area["y"] + y, width=w, height=h))
    return result


def _live(s):
    check(getattr(s, "headed", False) is True, "no_desktop_window", 409)
    check(
        s.driver.running.get(s.env) is s and s.phase == "running" and not s.stopping,
        "instance_busy",
        409,
    )
    check(s.context.pages, "no_desktop_window", 409)


async def _detach(cdp):
    with suppress(PlaywrightError, TimeoutError):
        async with asyncio.timeout(1):
            await cdp.detach()


async def _attach(s, stack):
    _live(s)
    cdp = await protected(s.context.new_cdp_session(s.page), _detach)
    stack.push_async_callback(_detach, cdp)
    return cdp


def _bounds(response):
    bounds = response["bounds"]
    check(bounds["windowState"] == "normal", "window_not_normal", 409)
    return {k: bounds[k] for k in _BOUNDS}


async def _current(target):
    s, generation, cdp, window, _ = target
    current = await cdp.send("Browser.getWindowForTarget")
    _live(s)
    check(s.id == generation, "instance_changed", 409)
    check(current["windowId"] == window, "window_changed", 409)
    return _bounds(current)


async def _move(cdp, window, bounds):
    async with asyncio.timeout(1):
        await cdp.send(
            "Browser.setWindowBounds", {"windowId": window, "bounds": bounds}
        )
        while True:
            actual = _bounds(
                await cdp.send("Browser.getWindowBounds", {"windowId": window})
            )
            if actual == bounds:
                return actual
            await asyncio.sleep(0.025)


async def _restore(changed):
    restored = True
    for target in reversed(changed):
        _, _, cdp, window, previous = target
        try:
            async with asyncio.timeout(1):
                # Do not touch a window after its instance changed or a person took over.
                if await _current(target) != previous:
                    await _move(cdp, window, previous)
        except (PlaywrightError, Error, TimeoutError, KeyError):
            restored = False
    return restored


class WindowLayout:
    """One per driver. No browser is launched or left attached by these calls."""

    def __init__(self):
        self._ids = {}
        self._lock = asyncio.Lock()

    async def _screens(self, cdp):
        screens = (await cdp.send("Emulation.getScreenInfos"))["screenInfos"]
        check(screens, "display_unavailable", 409)
        result = []
        for screen in sorted(screens, key=lambda item: not item["isPrimary"]):
            # Chromium IDs are strings and can exceed JavaScript's safe integers.
            ident = self._ids.setdefault(screen["id"], len(self._ids) + 1)
            bounds = dict(
                x=screen["left"],
                y=screen["top"],
                width=screen["width"],
                height=screen["height"],
            )
            area = dict(
                x=screen["availLeft"],
                y=screen["availTop"],
                width=screen["availWidth"],
                height=screen["availHeight"],
            )
            result.append(
                dict(
                    id=ident,
                    label=screen["label"],
                    bounds=bounds,
                    workArea=area,
                    size=dict(width=bounds["width"], height=bounds["height"]),
                    workAreaSize=dict(width=area["width"], height=area["height"]),
                    scaleFactor=screen["devicePixelRatio"],
                    colorDepth=screen["colorDepth"],
                    internal=screen["isInternal"],
                )
            )
        return result

    async def displays(self, sessions):
        check(x11(), "x11_required", 422)
        s = next(iter(sessions), None)
        check(s, "no_desktop_window", 409)
        generation = s.id
        try:
            async with self._lock, AsyncExitStack() as stack, asyncio.timeout(5):
                screens = await self._screens(await _attach(s, stack))
                _live(s)
                check(s.id == generation, "instance_changed", 409)
                return screens
        except (PlaywrightError, TimeoutError, KeyError):
            raise Error("display_unavailable", 502) from None

    async def arrange(self, sessions, data, flexible=False):
        check(x11(), "x11_required", 422)
        rows = [(s, s.id) for s in _select(sessions, data, flexible)]
        data = dict(data)
        try:
            async with self._lock, AsyncExitStack() as stack, asyncio.timeout(10):
                targets = []
                for s, generation in rows:
                    check(s.id == generation, "instance_changed", 409)
                    cdp = await _attach(s, stack)
                    screens = await self._screens(cdp)
                    if not targets:
                        screen_id = data.get("screenId", screens[0]["id"])
                        screen = next(
                            (v for v in screens if v["id"] == screen_id), None
                        )
                        check(screen, "display_unavailable", 409)
                        plan = _plan(data, screen["workArea"], len(rows), flexible)
                    check(screen in screens, "display_changed", 409)
                    info = await cdp.send("Browser.getWindowForTarget")
                    targets.append(
                        (s, generation, cdp, info["windowId"], _bounds(info))
                    )

                changed, windows = [], []
                try:
                    for target, desired in zip(targets, plan, strict=True):
                        s, _, cdp, window, previous = target
                        check(await _current(target) == previous, "window_changed", 409)
                        actual = previous
                        if previous != desired:
                            changed.append(target)
                            actual = await _move(cdp, window, desired)
                        windows.append({"id": s.env, **actual})
                except BaseException as failure:
                    restored = await protected(_restore(changed))
                    if not restored and isinstance(failure, Exception):
                        raise Error("layout_restore_failed", 502) from None
                    raise
                return {"screenId": screen_id, "windows": windows}
        except (PlaywrightError, TimeoutError, KeyError):
            raise Error("layout_unavailable", 502) from None
