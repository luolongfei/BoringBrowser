# SPDX-License-Identifier: GPL-3.0-only
"""Discard only rebuildable caches, never cookies or website/extension storage."""

import asyncio
import os
import shutil
import stat
import tempfile
from contextlib import ExitStack
from pathlib import Path

from ._lifecycle import protected
from .settings import Error, check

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


def _open(stack, name, parent=None):
    try:
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise Error("cache_directory_unavailable", 409) from exc
    stack.callback(os.close, fd)
    return fd


def _collect(found, parent, names):
    for name in names:
        try:
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            continue
        check(stat.S_ISDIR(info.st_mode), "cache_directory_unavailable", 409)
        found.append((parent, name))


def _detach(root, ids, include_extensions):
    # Validate the complete batch before detaching anything. No await can let
    # another session open the same profile between these two operations.
    with ExitStack() as stack:
        profiles = _open(stack, root / "profiles")
        if profiles is None:
            return None, 0
        found = []
        for ident in ids:
            folder = _open(stack, ident, profiles)
            if folder is None:
                continue
            _collect(found, folder, ROOT_CACHES)
            if include_extensions:
                _collect(found, folder, ("extensions_crx_cache",))
            default = _open(stack, "Default", folder)
            if default is not None:
                _collect(found, default, DEFAULT_CACHES)
        if not found:
            return None, 0
        quarantine = Path(tempfile.mkdtemp(prefix="bb-cache-", dir=root))
        moved = []
        try:
            for parent, name in found:
                dest = quarantine / str(len(moved))
                os.rename(name, dest, src_dir_fd=parent)
                moved.append((parent, name, dest))
        except OSError:
            for parent, name, dest in reversed(moved):
                os.rename(dest, name, dst_dir_fd=parent)
            quarantine.rmdir()
            raise
        return quarantine, len(found)


async def discard(root, ids, include_extensions):
    """Only a driver's validated, stopped profile IDs may reach this function."""
    try:
        directory, count = _detach(root, ids, include_extensions)
        if directory:
            await protected(asyncio.to_thread(shutil.rmtree, directory))
    except OSError as exc:
        raise Error("cache_cleanup_failed", 500) from exc
    return {"profiles": len(ids), "directories": count}
