# SPDX-License-Identifier: GPL-3.0-only
"""Measure or discard only rebuildable caches, never website/extension storage."""

import asyncio
import os
import re
import shutil
import stat
import sys
from contextlib import ExitStack, suppress
from pathlib import Path
from threading import Event
from time import monotonic

from ._lifecycle import protected, rollback
from .settings import Error, check, key_id, new_id

ROOT_CACHES = (
    "GraphiteDawnCache",
    "GPUPersistentCache",
    "GrShaderCache",
    "ShaderCache",
)
DEFAULT_CACHES = (
    "Cache",
    "Code Cache",
    "Media Cache",
    "GPUCache",
    "DawnGraphiteCache",
    "DawnWebGPUCache",
)
_MAX_DEPTH = 16
_MAX_ENTRIES = 50_000
_MAX_SECONDS = 2.0
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _ids(ids, include_extensions):
    check(type(include_extensions) is bool)
    check(isinstance(ids, (list, tuple, dict)) and 0 < len(ids) <= 100)
    return dict.fromkeys(key_id(ident) for ident in ids)


def _available(ok):
    check(ok, "cache_directory_unavailable", 409)


def _mounted(profiles, ids, include_extensions, *, entire_profile=False):
    # A Linux bind mount can share st_dev with the cache. Check once per
    # explicit batch, including descendants shutil.rmtree would otherwise enter.
    blocked = set()
    if sys.platform != "linux":
        return blocked
    base = Path(os.readlink(f"/proc/self/fd/{profiles}"))
    with open("/proc/self/mountinfo", "rb") as rows:
        for row in rows:
            raw = row.split(b" ", 5)[4]
            name = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), raw)
            try:
                parts = Path(os.fsdecode(name)).relative_to(base).parts
            except ValueError:
                continue
            if not parts:
                return set(ids)
            if parts[0] not in ids:
                continue
            if (
                entire_profile
                or len(parts) == 1
                or parts[1] in ROOT_CACHES
                or (include_extensions and parts[1] == "extensions_crx_cache")
                or (
                    parts[1] == "Default"
                    and (len(parts) == 2 or parts[2] in DEFAULT_CACHES)
                )
            ):
                blocked.add(parts[0])
    return blocked


def _open(stack, name, parent=None):
    try:
        fd = os.open(name, _DIRECTORY, dir_fd=parent)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise Error("cache_directory_unavailable", 409) from exc
    stack.callback(os.close, fd)
    return fd


def _check_unlocked(folder):
    # Do not follow a Chromium lock symlink or assume it is stale.
    try:
        os.stat("SingletonLock", dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise Error("environment_busy", 409)


def _locations(stack, folder, include_extensions):
    extra = ("extensions_crx_cache",) if include_extensions else ()
    yield folder, ROOT_CACHES + extra
    default = _open(stack, "Default", folder)
    if default is not None:
        yield default, DEFAULT_CACHES


def _directories(parent, names):
    for name in names:
        try:
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            continue
        _available(stat.S_ISDIR(info.st_mode))
        yield name, info


def _detach(root, ids, include_extensions):
    # Validate the complete batch before detaching anything. No await can let
    # another session open the same profile between these two operations.
    with ExitStack() as stack:
        anchor = _open(stack, root)
        if anchor is None:
            return None, 0
        device = os.fstat(anchor).st_dev
        profiles = _open(stack, "profiles", anchor)
        if profiles is None:
            return None, 0
        _available(os.fstat(profiles).st_dev == device)
        _available(not _mounted(profiles, ids, include_extensions))
        found = []
        for ident in ids:
            folder = _open(stack, ident, profiles)
            if folder is None:
                continue
            _check_unlocked(folder)
            for parent, names in _locations(stack, folder, include_extensions):
                _available(os.fstat(parent).st_dev == device)
                for name, info in _directories(parent, names):
                    _available(info.st_dev == device)
                    found.append((parent, name, info))
        return _stage(stack, root, anchor, found)


def _stage(stack, root, anchor, found, *, prefix="bb-cache-", commit=None):
    """Detach before publishing the new metadata. Roll back either failure."""
    if not found:
        if commit:
            commit()
        return None, 0
    quarantine = prefix + new_id()
    os.mkdir(quarantine, 0o700, dir_fd=anchor)
    created = os.stat(quarantine, dir_fd=anchor, follow_symlinks=False)
    moved = []
    try:
        staging = _open(stack, quarantine, anchor)
        _available(staging is not None)
        _available(os.path.samestat(created, os.fstat(staging)))
        for parent, name, info in found:
            dest = str(len(moved))
            os.rename(name, dest, src_dir_fd=parent, dst_dir_fd=staging)
            actual = os.stat(dest, dir_fd=staging, follow_symlinks=False)
            moved.append((parent, name, dest, actual))
            if not os.path.samestat(info, actual):
                raise OSError("cache directory changed")
        entries = [info for _, _, info in found]
        batch = (root / quarantine, os.fstat(staging), entries)
        if commit:
            commit()
        return batch, len(found)
    except BaseException as failure:
        # Continue restoring the rest even if one slot has been reoccupied.
        # BB_DATA requires exclusive ownership. POSIX cannot prevent another
        # same-user writer bypassing the driver's lock between stat and rename.
        for parent, name, dest, staged in reversed(moved):
            with suppress(OSError):
                current = os.stat(dest, dir_fd=staging, follow_symlinks=False)
                if (
                    not os.path.samestat(staged, current)
                    or staged.st_mode != current.st_mode
                    or staged.st_ctime_ns != current.st_ctime_ns
                ):
                    continue
                try:
                    os.stat(name, dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    os.rename(dest, name, src_dir_fd=staging, dst_dir_fd=parent)
        try:
            current = os.stat(quarantine, dir_fd=anchor, follow_symlinks=False)
            if not os.path.samestat(created, current):
                raise OSError("staging directory changed")
            os.rmdir(quarantine, dir_fd=anchor)
        except OSError:
            # Never prune an incomplete rollback. Preserve the quarantine.
            if isinstance(failure, Exception):
                raise Error("cache_cleanup_failed", 500) from None
        raise


def _remove(directory, info, entries):
    if not os.path.samestat(info, directory.lstat()):
        raise OSError("cache staging directory changed")
    # The worker can queue behind other filesystem operations. Delete only
    # the entries we moved, never a replacement or an unexpected sibling.
    for index, expected in enumerate(entries):
        target = directory / str(index)
        if not os.path.samestat(expected, target.lstat()):
            raise OSError("cache directory changed")
        if stat.S_ISDIR(expected.st_mode):
            shutil.rmtree(target)
        else:
            target.unlink()
    directory.rmdir()


async def discard(root, ids, include_extensions):
    """Only a driver's validated, stopped profile IDs may reach this function."""
    ids = _ids(ids, include_extensions)
    try:
        directory, count = _detach(root, ids, include_extensions)
        if directory:
            await protected(asyncio.to_thread(_remove, *directory))
    except OSError as exc:
        raise Error("cache_cleanup_failed", 500) from exc
    return {"profiles": len(ids), "directories": count}


class _LimitReached(Exception):
    pass


class _Scan:
    """One budget for the batch. Pin each directory and stream one entry at a time."""

    def __init__(self):
        self.stop = Event()
        self.deadline = monotonic() + _MAX_SECONDS
        self.remaining = _MAX_ENTRIES
        self.directories = self.files = self.size = 0
        self.partial = False

    def checkpoint(self):
        if self.stop.is_set() or monotonic() >= self.deadline:
            raise _LimitReached

    def count_entries(self, fd, depth):
        with os.scandir(fd) as entries:
            for entry in entries:
                self.checkpoint()
                if not self.remaining:
                    raise _LimitReached
                self.remaining -= 1
                try:
                    item = entry.stat(follow_symlinks=False)
                except OSError:
                    self.partial = True
                    continue
                if stat.S_ISDIR(item.st_mode):
                    self.walk(fd, entry.name, item, depth + 1)
                elif (
                    stat.S_ISREG(item.st_mode)
                    and item.st_nlink == 1
                    and item.st_dev == self.device
                ):
                    self.files += 1
                    self.size += item.st_size
                else:
                    # Linked files may remain allocated after cleanup.
                    self.partial = True

    def walk(self, parent, name, info, depth):
        if depth > _MAX_DEPTH or info.st_dev != self.device:
            self.partial = True
            return
        try:
            fd = os.open(name, _DIRECTORY, dir_fd=parent)
            try:
                # A concurrent cleanup could have replaced the entire directory.
                if not os.path.samestat(info, os.fstat(fd)):
                    self.partial = True
                    return
                if not depth:
                    self.directories += 1
                self.count_entries(fd, depth)
                current = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if not os.path.samestat(info, current):
                    self.partial = True
            finally:
                os.close(fd)
        except OSError:
            self.partial = True

    def profile(self, profiles, ident, include_extensions):
        with ExitStack() as stack:
            folder = _open(stack, ident, profiles)
            if folder is None:
                return
            for parent, names in _locations(stack, folder, include_extensions):
                if os.fstat(parent).st_dev != self.device:
                    self.partial = True
                    return
                for name, info in _directories(parent, names):
                    self.checkpoint()
                    self.walk(parent, name, info, 0)

    def collect(self, root, ids, include_extensions):
        with ExitStack() as stack:
            anchor = _open(stack, root)
            if anchor is None:
                return
            self.device = os.fstat(anchor).st_dev
            profiles = _open(stack, "profiles", anchor)
            if profiles is None:
                return
            if os.fstat(profiles).st_dev != self.device:
                self.partial = True
                return
            blocked = _mounted(profiles, ids, include_extensions)
            if blocked:
                self.partial = True
            for ident in ids:
                self.checkpoint()
                if ident not in blocked:
                    self.profile(profiles, ident, include_extensions)


def _storage(root):
    # The driver volume can differ from the web server and every client.
    try:
        space = shutil.disk_usage(root)
    except OSError:
        return None
    if 0 <= space.free <= space.total and space.total > 0:
        return {"freeBytes": space.free, "totalBytes": space.total}
    return None


async def usage(root, ids, include_extensions, include_storage=False):
    """Estimate logical bytes for a driver's authorized, stopped profiles."""
    ids = _ids(ids, include_extensions)
    scan = _Scan()
    extra = {}

    def collect():
        if include_storage:
            extra["storage"] = _storage(root)
        scan.collect(root, ids, include_extensions)

    task = asyncio.create_task(asyncio.to_thread(collect))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError as cancel:
        scan.stop.set()
        await rollback(task, cancel)
        raise
    except _LimitReached:
        scan.partial = True
    except OSError as exc:
        raise Error("cache_directory_unavailable", 409) from exc
    return {
        "profiles": len(ids),
        "directories": scan.directories,
        "files": scan.files,
        "bytes": scan.size,
        "partial": scan.partial,
        **extra,
    }
