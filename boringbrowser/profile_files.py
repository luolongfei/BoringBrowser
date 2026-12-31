# SPDX-License-Identifier: GPL-3.0-only
"""Commit stopped-profile changes without running Chromium or reading site data."""

import asyncio
import os
import stat
from contextlib import ExitStack

from ._lifecycle import protected
from .cache import _available, _check_unlocked, _ids, _mounted, _open, _remove, _stage
from .settings import Error, check
from .startup import store_private

# Chromium has used both Default and Default/Network on desktop. Only the
# Cookie database and its SQLite sidecars belong to a clear-cookies operation.
_COOKIE_FILES = ("Cookies", "Cookies-journal", "Cookies-wal", "Cookies-shm")


def _entries(stack, profiles, ids, device, cookies):
    if profiles is None:
        return
    _available(os.fstat(profiles).st_dev == device)
    _available(not _mounted(profiles, ids, False, entire_profile=True))
    for ident in ids:
        folder = _open(stack, ident, profiles)
        if folder is None:
            continue
        info = os.fstat(folder)
        _available(info.st_dev == device)
        _check_unlocked(folder)
        if not cookies:
            yield profiles, ident, info
            continue
        default = _open(stack, "Default", folder)
        if default is None:
            continue
        _available(os.fstat(default).st_dev == device)
        for parent in (default, _open(stack, "Network", default)):
            if parent is None:
                continue
            _available(os.fstat(parent).st_dev == device)
            for name in _COOKIE_FILES:
                try:
                    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                _available(
                    stat.S_ISREG(info.st_mode)
                    and info.st_nlink == 1
                    and info.st_dev == device
                )
                yield parent, name, info


def stage_change(driver, ids, commit, *, cookies=False):
    """Validate and publish without yielding between authorization and the move."""
    store = driver.store
    store.ensure_owner()
    check(driver._closing is None, "driver_closed", 409)
    ids = _ids(ids, False)
    for ident in ids:
        check(ident in store.data["profiles"], "not_found", 404)
        check(ident not in driver.running, "environment_busy", 409)
        if getattr(driver, "_retiring", None):
            driver.check_retiring(ident)
    with ExitStack() as stack:
        anchor = _open(stack, store.root)
        _available(anchor is not None)
        device = os.fstat(anchor).st_dev
        profiles = _open(stack, "profiles", anchor)
        found = list(_entries(stack, profiles, ids, device, cookies))
        revision = store.revision
        batch, _ = _stage(
            stack,
            store.root,
            anchor,
            found,
            prefix="bb-cookies-" if cookies else "bb-delete-",
            commit=commit,
        )
        # Clearing a queued import mutates the row in place. A disk-only clear
        # can also change a pending volume measurement without a vault write.
        if cookies and (batch or store.revision != revision):
            store._invalidate_cache_scan(ids)
        return batch


async def finish_change(batch):
    """Prune only the detached objects, even if the caller has disconnected."""
    if batch:
        try:
            await protected(asyncio.to_thread(_remove, *batch))
        except OSError:
            raise Error("cache_cleanup_failed", 500) from None


def stage_cookies(driver, ident, *, save_synced):
    # The only saved cookie source is the encrypted, one-shot import queue.
    def commit():
        if save_synced:
            store_private(driver.store, ident, "startupCookies", [])

    return stage_change(driver, [ident], commit, cookies=True)
