# SPDX-License-Identifier: GPL-3.0-only
"""Arrange only the first default-context window of each authorized X11 session."""

import asyncio
import math
import os
import sys
from contextlib import AsyncExitStack, suppress
from itertools import count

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
        best = None
        for cols in range(1, count + 1):
            rows = (count + cols - 1) // cols
            w, h = width // cols, height // rows
            if w >= 500 and h >= 200:
                choice = (min(w, h), w * h, cols, w, h)
                if best is None or choice > best:
                    best = choice
        check(best, "layout_does_not_fit", 422)
        _, _, cols, w, h = best
        # X11 Chromium shrinks both axes when a normal window covers the
        # exact display. Leave one pixel on a single edge for a lone window.
        if count == 1:
            if w > 500:
                w -= 1
            elif h > 200:
                h -= 1
    else:
        cols, w, h = data.get("col", 1), data["width"], data["height"]

    start_x, start_y = data.get("startX", 0), data.get("startY", 0)
    if "screenId" in data and not (
        0 <= start_x <= width - w and 0 <= start_y <= height - h
    ):
        # A client can also pass the absolute origin from /alldisplays,
        # including a monitor left of or above the primary display.
        start_x = data.get("startX", area["x"]) - area["x"]
        start_y = data.get("startY", area["y"]) - area["y"]

    result = []
    for i in range(count):
        x, y = start_x, start_y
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
    from playwright.async_api import Error as PlaywrightError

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
    from playwright.async_api import Error as PlaywrightError

    restored = True
    for target, applied in reversed(changed):
        _, _, cdp, window, previous = target
        try:
            async with asyncio.timeout(1):
                # Do not touch a window after its instance changed or a person took over.
                current = await _current(target)
                if current != previous:
                    # A user may have moved this window while a later target
                    # was being placed. Never overwrite their newer position.
                    check(applied is None or current == applied, "window_changed", 409)
                    await _move(cdp, window, previous)
        except (PlaywrightError, Error, TimeoutError, KeyError):
            restored = False
    return restored


def _display(screen, source):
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
    for rect in (bounds, area):
        check(
            all(type(n) is int and abs(n) < 2**31 for n in rect.values())
            and 0 < rect["width"] < 2**31 - rect["x"]
            and 0 < rect["height"] < 2**31 - rect["y"],
            "display_unavailable",
            502,
        )
    ratio = screen["devicePixelRatio"]
    rotation = screen.get("orientation", {}).get("angle", 0)
    depth = screen["colorDepth"]
    check(
        isinstance(screen["label"], str)
        and type(screen["isPrimary"]) is bool
        and type(screen["isInternal"]) is bool
        and type(depth) is int
        and 0 < depth <= 128
        and type(ratio) in (int, float)
        and math.isfinite(ratio)
        and ratio > 0
        and type(rotation) is int
        and rotation in (0, 90, 180, 270),
        "display_unavailable",
        502,
    )
    return {
        "source": source,
        "label": screen["label"],
        "bounds": bounds,
        "workArea": area,
        "size": {"width": bounds["width"], "height": bounds["height"]},
        "workAreaSize": {"width": area["width"], "height": area["height"]},
        "scaleFactor": ratio,
        "rotation": rotation,
        "internal": screen["isInternal"],
        "isPrimary": screen["isPrimary"],
        "colorDepth": depth,
        "depthPerComponent": {1: 1, 24: 8, 30: 10, 32: 8}.get(depth, 0),
        "monochrome": depth == 1,
        "displayFrequency": screen.get("displayFrequency", 0),
        "colorSpace": "unknown",
        "touchSupport": "unknown",
        "accelerometerSupport": "unknown",
    }


class WindowLayout:
    """One per driver. No browser is launched or left attached by these calls."""

    def __init__(self):
        self._ids = {}
        self._geometry = {}
        self._next_id = count(1)
        self._lock = asyncio.Lock()

    async def _screens(self, cdp):
        screens = (await cdp.send("Emulation.getScreenInfos"))["screenInfos"]
        return self._identify(screens, "cdp")

    def _identify(self, screens, source):
        check(isinstance(screens, list) and screens, "display_unavailable", 409)
        check(
            all(
                isinstance(s, dict)
                and isinstance(s.get("id"), str)
                and s["id"]
                and isinstance(s.get("orientation", {}), dict)
                for s in screens
            )
            and len({s["id"] for s in screens}) == len(screens),
            "display_unavailable",
            502,
        )
        ordered = sorted(screens, key=lambda item: not item["isPrimary"])
        result = [_display(s, source) for s in ordered]
        # XRandR connector names and Chromium display IDs are unrelated.
        # Bind across sources only for an exact, unambiguous coordinate map.
        geometry = [
            (*item["bounds"].values(), item["scaleFactor"], item["isPrimary"])
            for item in result
        ]
        unique = len(set(geometry)) == len(geometry)
        reuse = unique and self._geometry.keys() == set(geometry)
        claimed = {v for (origin, _), v in self._ids.items() if origin == source}
        live = set()
        for raw, item, key in zip(ordered, result, geometry, strict=True):
            name = (source, raw["id"])
            ident = self._ids.get(name)
            if ident is None:
                candidate = self._geometry.get(key) if reuse else None
                ident = (
                    candidate
                    if candidate and candidate not in claimed
                    else next(self._next_id)
                )
                self._ids[name] = ident
            item["id"] = ident
            live.add(ident)
        self._ids = {k: v for k, v in self._ids.items() if v in live}
        self._geometry = (
            dict(zip(geometry, (s["id"] for s in result), strict=True))
            if unique
            else {}
        )
        return result

    async def displays(self, sessions, *, allow_system=False):
        from playwright.async_api import Error as PlaywrightError

        check(x11(), "x11_required", 422)
        s = next(iter(sessions), None)
        check(s or allow_system is True, "no_desktop_window", 409)
        generation = s.id if s else None
        try:
            async with self._lock, AsyncExitStack() as stack, asyncio.timeout(5):
                if s is None:
                    from .x11_displays import system_screens

                    return self._identify(await system_screens(), "x11")
                screens = await self._screens(await _attach(s, stack))
                _live(s)
                check(s.id == generation, "instance_changed", 409)
                return screens
        except (PlaywrightError, TimeoutError, KeyError, TypeError, OverflowError):
            raise Error("display_unavailable", 502) from None

    async def arrange(self, sessions, data, flexible=False):
        from playwright.async_api import Error as PlaywrightError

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
                            changed.append((target, None))
                            actual = await _move(cdp, window, desired)
                            changed[-1] = (target, actual)
                        windows.append({"id": s.env, **actual})
                    # A move may implicitly adjust an earlier window or change
                    # the active display. Validate the entire final layout.
                    check(
                        screen in await self._screens(targets[0][2]),
                        "display_changed",
                        409,
                    )
                    for target, desired in zip(targets, plan, strict=True):
                        check(await _current(target) == desired, "window_changed", 409)
                except BaseException as failure:
                    restored = await protected(_restore(changed))
                    if not restored and isinstance(failure, Exception):
                        raise Error("layout_restore_failed", 502) from None
                    raise
                return {"screenId": screen_id, "windows": windows}
        except (PlaywrightError, TimeoutError, KeyError, TypeError, OverflowError):
            raise Error("layout_unavailable", 502) from None
