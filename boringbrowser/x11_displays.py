# SPDX-License-Identifier: GPL-3.0-only
"""Read the driver's local X11 root, never client windows or another display."""

import asyncio
import os
import re
from contextlib import suppress

from ._lifecycle import protected
from .settings import Error, check

_LIMIT = 512 * 1024
# RandR's query output uses "+%d+%d" even for negative coordinates.
_POSITION = r"((?:\+-?|-)[0-9]{1,10})"
_OUTPUT = re.compile(
    r"^([^\x00-\x1f\x7f]{1,128}?) (?:connected|unknown connection)( primary)? "
    rf"([0-9]{{1,10}})x([0-9]{{1,10}}){_POSITION}{_POSITION}"
    r"(?: (normal|left|inverted|right))?(?: |$)"
)
_RATE = re.compile(r"(?:^|\s)(\d{1,4}(?:\.\d+)?)\*")
_ROTATION = {None: 0, "normal": 0, "left": 270, "inverted": 180, "right": 90}


async def _stop(process):
    with suppress(ProcessLookupError):
        process.kill()
    await process.communicate()


async def _query(env, *command):
    # A cancelled request can race creation of the subprocess. Reap even if
    # cancellation lands before asyncio gives the process handle to this task.
    process = await protected(
        asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=env,
        ),
        _stop,
    )
    try:
        output = bytearray()
        while block := await process.stdout.read(16384):
            check(len(output) + len(block) <= _LIMIT, "display_unavailable", 502)
            output.extend(block)
        check(await process.wait() == 0, "display_unavailable", 502)
        return output.decode("utf-8", "replace")
    finally:
        if process.returncode is None:
            await protected(_stop(process))


def _work_area(properties):
    # EWMH stores one root-relative rectangle for each virtual desktop.
    current = re.search(r"^_NET_CURRENT_DESKTOP = (\d+)$", properties, re.M)
    values = re.search(r"^_NET_WORKAREA = (.*)$", properties, re.M)
    if not values:  # Xvfb or a desktop with no EWMH window manager.
        return None
    numbers = [int(n) for n in values[1].split(",")]
    offset = 4 * (int(current[1]) if current else 0)
    check(len(numbers) % 4 == 0 and offset < len(numbers), "display_unavailable", 502)
    x, y, w, h = numbers[offset : offset + 4]
    return x, y, x + w, y + h


def _depth(info, number):
    sections = re.split(r"^screen #(\d+):", info, flags=re.M)
    for i in range(1, len(sections), 2):
        if int(sections[i]) == number:
            depth = re.search(r"depth of root window:\s+(\d+)", sections[i + 1])
            if depth:
                return int(depth[1])
    raise Error("display_unavailable", 502)


def _parse(config, properties, info, number):
    area = _work_area(properties)
    depth = _depth(info, number)
    result = []
    output = None
    for line in config.splitlines():
        if line.startswith((" ", "\t")):
            if output is not None and (rate := _RATE.search(line)):
                output["displayFrequency"] = float(rate[1])
            continue
        output = None
        match = _OUTPUT.match(line)
        if not match:
            continue
        name, primary, width, height, x, y, rotation = match.groups()
        check(name.isprintable(), "display_unavailable", 502)
        w, h = int(width), int(height)
        left, top = int(x.removeprefix("+")), int(y.removeprefix("+"))
        x1, y1, x2, y2 = left, top, left + w, top + h
        if area is not None:
            x1, y1 = max(x1, area[0]), max(y1, area[1])
            x2, y2 = min(x2, area[2]), min(y2, area[3])
        output = {
            "id": name,
            "label": name,
            "isPrimary": bool(primary),
            "isInternal": bool(re.match(r"^(?:eDP|LVDS|DSI)(?:-|[0-9]|$)", name)),
            "left": left,
            "top": top,
            "width": w,
            "height": h,
            "availLeft": x1,
            "availTop": y1,
            "availWidth": x2 - x1,
            "availHeight": y2 - y1,
            "devicePixelRatio": 1,
            "colorDepth": depth,
            "orientation": {"angle": _ROTATION[rotation]},
        }
        result.append(output)
    check(result, "display_unavailable", 409)
    if not any(screen["isPrimary"] for screen in result):
        result[0]["isPrimary"] = True
    return result


def local_environment():
    """Snapshot just the local display and credentials needed by X11 readers."""
    display = os.environ.get("DISPLAY", "")
    local = re.fullmatch(r"(?:unix)?:[0-9]{1,6}(?:\.([0-9]{1,4}))?", display)
    check(local and not os.getenv("WAYLAND_DISPLAY"), "x11_required", 422)
    env = {k: os.environ[k] for k in ("HOME", "XAUTHORITY") if k in os.environ}
    env.update(DISPLAY=display, LC_ALL="C")
    return env, int(local[1] or 0)


async def system_screens():
    env, number = local_environment()
    try:
        # No caller-controlled executable or arguments. Use the current
        # configuration rather than triggering a hardware redetection.
        config = await _query(env, "/usr/bin/xrandr", "--current", "--query")
        properties = await _query(
            env,
            "/usr/bin/xprop",
            "-root",
            "-notype",
            "-len",
            "4096",
            "_NET_CURRENT_DESKTOP",
            "_NET_WORKAREA",
        )
        info = await _query(env, "/usr/bin/xdpyinfo")
        return _parse(config, properties, info, number)
    except (OSError, ValueError):
        raise Error("display_unavailable", 502) from None
