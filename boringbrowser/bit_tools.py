# SPDX-License-Identifier: GPL-3.0-only
"""Explicit, local-only grants for two desktop compatibility operations."""

import asyncio
import json
import os
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from ._lifecycle import protected
from .settings import Error, check, key_id, validate_start_url


def _mapping(pairs):
    values = dict(pairs)
    check(len(values) == len(pairs))
    return values


def _settings(name, expected):
    raw = os.getenv(name)
    if not raw:
        return expected()
    try:
        value = json.loads(raw, object_pairs_hook=_mapping)
    except (ValueError, RecursionError):
        raise Error("invalid_request") from None
    check(isinstance(value, expected) and len(value) <= 64)
    return value


def _filename(value):
    check(
        isinstance(value, str)
        and len(value) <= 4096
        and value.isprintable()
        and value.startswith("/")
        and "\\" not in value
        and value.lower().endswith(".xlsx")
        and all(p not in ("", ".", "..") for p in value[1:].split("/"))
    )
    check(len(PurePosixPath(value).parts) <= 64)
    return value


def _url(value):
    validate_start_url(value)
    parsed = urlsplit(value)
    check(
        parsed.scheme == "https"
        or parsed.hostname in ("localhost", "127.0.0.1", "::1"),
        "invalid_url",
    )
    return value


class BitTools:
    """One frozen policy per local desktop driver. No files open at rest."""

    def __init__(self):
        self.files = frozenset(
            _filename(path) for path in _settings("BB_BIT_EXCEL_FILES", list)
        )
        self.targets = {}
        for ident, urls in _settings("BB_BIT_PASTE_TARGETS", dict).items():
            check(isinstance(urls, list) and 0 < len(urls) <= 64)
            self.targets[key_id(ident)] = frozenset(_url(url) for url in urls)
        self._reading = asyncio.Lock()
        self._pasting = asyncio.Lock()

    async def dispatch(self, path, data, target):
        check(isinstance(data, dict))
        if path == "/utils/readexcel":
            check(self.files, "forbidden", 403)
            check(data.keys() == {"filepath"})
            name = _filename(data["filepath"])
            check(name in self.files, "forbidden", 403)
            check(not self._reading.locked(), "too_many_requests", 429)
            from .bit_tools_xlsx import read_excel

            async with self._reading:
                # Do not allow another parse until the worker has actually ended.
                return await protected(asyncio.to_thread(read_excel, name))
        check(path == "/autopaste", "unsupported", 501)
        check(self.targets, "forbidden", 403)
        check(data.keys() <= {"browserId", "url", "instanceId"})
        ident = key_id(data.get("browserId"))
        url = _url(data.get("url"))
        check(url in self.targets.get(ident, ()), "forbidden", 403)
        check(not self._pasting.locked(), "too_many_requests", 429)
        from .bit_tools_paste import paste

        async with self._pasting:
            # Resolve after acquiring the lock. Never queue a delayed paste.
            session = target(ident)
            check(session.env == ident, "foreign_session", 409)
            if "instanceId" in data:
                check(data["instanceId"] == session.id, "instance_changed", 409)
            return await paste(session, url)
