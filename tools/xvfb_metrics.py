# SPDX-License-Identifier: GPL-3.0-only
"""Measure only the Xvfb process of an isolated Linux desktop benchmark."""

import os
import re
import stat
import sys
from pathlib import Path
from typing import NamedTuple

from boringbrowser.resources import cpu_percent, process_start, snapshot

_TMP = Path("/tmp")
_PROC = Path("/proc")
_XVFB = Path("/usr/bin/Xvfb")


class _DisplayProcess:
    """Restrict snapshot's proc view to the verified X server PID."""

    def __init__(self, path):
        self.path = path

    def glob(self, pattern):
        return (self.path,)

    def __truediv__(self, name):
        if name != self.path.name:
            raise FileNotFoundError
        return self.path


class _Point(NamedTuple):
    display: str
    identity: tuple[int, int]
    ticks: dict
    pss: float | None
    at: float


def _lock_pid(display, uid):
    lock = _TMP / f".X{display[1:]}-lock"
    fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if info.st_uid != uid or not stat.S_ISREG(info.st_mode) or info.st_size > 32:
            return None
        value = os.read(fd, 33)
        if re.fullmatch(rb" *[1-9][0-9]{0,9}\n?", value):
            return int(value)
    finally:
        os.close(fd)


def _read(previous=None):
    display = os.getenv("DISPLAY", "")
    if (
        sys.platform != "linux"
        or os.getenv("BB_TEST_DESKTOP") != "1"
        or not re.fullmatch(r":[0-9]{1,9}", display)
        or (previous and display != previous.display)
    ):
        return None
    try:
        uid = os.getuid()
        pid = _lock_pid(display, uid)
        if not pid or (previous and pid != previous.identity[0]):
            return None
        path = _PROC / str(pid)
        if path.stat().st_uid != uid or not (path / "exe").samefile(_XVFB):
            return None
        birth = process_start(pid, _PROC)
        identity = (pid, birth)
        if birth is None or (previous and identity != previous.identity):
            return None
        args = (path / "cmdline").read_bytes().split(b"\0")[1:]
        if [arg for arg in args if arg.startswith(b":")] != [display.encode()]:
            return None
        ticks, pss, _, at = snapshot(
            [pid],
            memory=previous is not None,
            proc=_DisplayProcess(path),
            expected=identity,
        )
        if ticks:
            return _Point(display, identity, ticks, pss, at)
    except OSError:
        return None


def begin():
    """Capture the X server identity and CPU counters, or None if unavailable."""
    return _read()


def finish(token):
    """Return separate Xvfb metrics without adding them to any other tree."""
    end = _read(token) if token else None
    return {
        "xvfb_pss_mib": end.pss if end else None,
        "xvfb_cpu_percent": (
            cpu_percent(token.ticks, end.ticks, end.at - token.at) if end else None
        ),
    }
