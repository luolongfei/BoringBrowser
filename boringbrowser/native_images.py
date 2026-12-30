# SPDX-License-Identifier: GPL-3.0-only
"""Bind the optional native image policy to the tested portable executable."""

import asyncio
import hashlib
import os
import stat
import threading
from functools import lru_cache
from pathlib import Path

from .image_features import merge_image_feature
from .settings import Error

_lock = threading.Lock()


def _identity(binary):
    info = binary.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or not info.st_size
        or not info.st_mode & 0o111
        or not os.access(binary, os.X_OK)
    ):
        raise ValueError
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns


@lru_cache(maxsize=4)
def _checksum(binary, identity):
    with binary.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if _identity(binary) != identity:
        raise ValueError
    return f"{digest}  ./chrome\n".encode("ascii")


def _verify(executable):
    # The operator already trusts the package. The record prevents a stale
    # installation or a stock binary from silently accepting an unknown flag.
    if not executable:
        raise ValueError
    binary = Path(executable)
    if not binary.is_absolute() or binary.name != "chrome":
        raise ValueError
    marker = binary.with_name("image-response-limit.sha256")
    metadata = marker.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size != 64 + len(
        "  ./chrome\n"
    ):
        raise ValueError
    expected = marker.read_bytes()
    # With concurrent first launches, stream the same executable only once.
    with _lock:
        if expected != _checksum(binary, _identity(binary)):
            raise ValueError


async def enable_native_limit(executable, options, limit_kib):
    try:
        if os.environ.get("BB_NATIVE_IMAGE_LIMIT") != "1":
            raise ValueError
        await asyncio.to_thread(_verify, executable)
        merge_image_feature(options, limit_kib * 1024)
    except (ValueError, OSError, TypeError):
        raise Error("native_image_limit_unavailable", 422) from None
