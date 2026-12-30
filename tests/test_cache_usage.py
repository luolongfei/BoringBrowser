# SPDX-License-Identifier: GPL-3.0-only
"""Read-only estimates must stay inside the same caches that cleanup detaches."""

import asyncio
import os
import threading
from types import SimpleNamespace

import pytest

from boringbrowser import Error, cache


def put(root, name, size=1):
    item = root / name
    item.parent.mkdir(parents=True, exist_ok=True)
    with item.open("wb") as stream:
        stream.truncate(size)
    return item


def totals(profiles=1, directories=0, files=0, size=0, partial=False):
    return {
        "profiles": profiles,
        "directories": directories,
        "files": files,
        "bytes": size,
        "partial": partial,
    }


@pytest.mark.parametrize("extensions", [True, False])
async def test_same_targets_as_discard_without_reading_content(
    tmp_path, monkeypatch, extensions
):
    a = tmp_path / "profiles/a"
    b = tmp_path / "profiles/b"
    ids = ["a", "b", "empty"]
    targets = [a / name for name in cache.ROOT_CACHES]
    targets += [b / "Default" / name for name in cache.DEFAULT_CACHES]
    extra = a / "extensions_crx_cache"
    put(extra, "package", 300)
    for folder in targets:
        put(folder, "nested/index", 7)
        put(folder, "empty", 0)
    kept = [
        put(a, name, 1000)
        for name in (
            "Default/Cookies",
            "Default/Local Storage/value",
            "Default/Extensions/id/script.js",
            "Default/Service Worker/CacheStorage/entry",
            "Default/IndexedDB/record",
            "Default/Preferences",
        )
    ]
    kept.append(put(tmp_path, "profiles/another/Default/Cache/block", 1000))
    before = sorted(tmp_path.rglob("*"))
    opened = []
    original = os.open

    def directories_only(name, flags, **kwargs):
        assert flags & os.O_DIRECTORY and flags & os.O_NOFOLLOW
        assert not flags & (os.O_CREAT | os.O_TRUNC | os.O_WRONLY | os.O_RDWR)
        opened.append(name)
        return original(name, flags, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(cache.os, "open", directories_only)
        result = await cache.usage(tmp_path, ids, extensions)
    n = len(targets)
    assert result == totals(
        3, n + extensions, 2 * n + extensions, 7 * n + 300 * extensions
    )
    assert ("extensions_crx_cache" in opened) == extensions
    assert not {
        "another",
        "Cookies",
        "Local Storage",
        "Service Worker",
        "Extensions",
        "IndexedDB",
    } & set(opened)
    assert sorted(tmp_path.rglob("*")) == before
    assert await cache.discard(tmp_path, ids, extensions) == {
        "profiles": len(ids),
        "directories": result["directories"],
    }
    assert not any(folder.exists() for folder in targets)
    assert extra.exists() == (not extensions)
    assert all(item.is_file() for item in kept)
    assert await cache.usage(tmp_path, ids, extensions) == totals(3)


async def test_missing_and_empty_roots_do_not_create_directories(tmp_path):
    assert await cache.usage(tmp_path, ["a"], False) == totals()
    assert not list(tmp_path.iterdir())
    (tmp_path / "profiles/a/Default/Cache").mkdir(parents=True)
    assert await cache.usage(tmp_path, ["a"], False) == totals(directories=1)


@pytest.mark.parametrize(
    "path", ["profiles", "profiles/a", "profiles/a/Default", "profiles/a/Default/Cache"]
)
async def test_refuse_linked_roots(tmp_path, path):
    outside = put(tmp_path, "external/unrelated", 250)
    location = tmp_path / path
    location.parent.mkdir(parents=True, exist_ok=True)
    location.symlink_to(outside.parent, target_is_directory=True)
    with pytest.raises(Error, match="cache_directory_unavailable"):
        await cache.usage(tmp_path, ["a"], False)
    assert outside.stat().st_size == 250


async def test_no_symlinks_hardlinks_or_special_files(tmp_path):
    root = tmp_path / "profiles/a/Default/Cache"
    put(root, "visible", 19)
    outside = put(tmp_path, "external/data", 1024)
    (root / "linked").symlink_to(outside)
    (root / "loop").symlink_to(root, target_is_directory=True)
    (root / "linked-folder").symlink_to(outside.parent, target_is_directory=True)
    os.link(outside, root / "hard")
    os.mkfifo(root / "pipe")
    assert await cache.usage(tmp_path, ["a"], False) == totals(1, 1, 1, 19, True)
    assert outside.stat().st_nlink == 2


async def test_replaced_cache_is_not_entered(tmp_path, monkeypatch):
    root = tmp_path / "profiles/a/Default/Cache"
    put(root, "old", 9)
    original = os.open

    def replace(name, flags, **kwargs):
        if name == "Cache":
            root.rename(root.with_name("old"))
            put(root, "new", 51)
        return original(name, flags, **kwargs)

    monkeypatch.setattr(cache.os, "open", replace)
    assert await cache.usage(tmp_path, ["a"], False) == totals(partial=True)


async def test_foreign_device_skipped_before_scanning(tmp_path, monkeypatch):
    put(tmp_path, "profiles/a/Default/Cache/index", 77)
    put(tmp_path, "profiles/a/Default/Code Cache/index", 11)
    original = os.stat

    def mounted(name, *args, **kwargs):
        info = original(name, *args, **kwargs)
        if name == "Cache":
            return SimpleNamespace(st_dev=info.st_dev + 1, st_mode=info.st_mode)
        return info

    monkeypatch.setattr(cache.os, "stat", mounted)
    assert await cache.usage(tmp_path, ["a"], False) == totals(1, 1, 1, 11, True)


async def test_batch_budget_and_depth(tmp_path, monkeypatch):
    for ident in ("a", "b"):
        for i in range(3):
            put(tmp_path, f"profiles/{ident}/Default/Cache/{i}", 100)
    monkeypatch.setattr(cache, "_MAX_ENTRIES", 4)
    assert await cache.usage(tmp_path, ["a", "b"], False) == totals(2, 2, 4, 400, True)
    put(tmp_path, "profiles/c/ShaderCache/foo/bar/a", 17)
    put(tmp_path, "profiles/c/ShaderCache/foo/b", 11)
    monkeypatch.setattr(cache, "_MAX_DEPTH", 1)
    assert await cache.usage(tmp_path, ["c"], False) == totals(1, 1, 1, 11, True)
    monkeypatch.setattr(cache, "_MAX_SECONDS", 0)
    assert await cache.usage(tmp_path, ["a"], False) == totals(partial=True)


async def test_inaccessible_nested_directory_is_partial(tmp_path, monkeypatch):
    root = tmp_path / "profiles/a/Default/Cache"
    put(root, "other", 15)
    put(root, "restricted/data", 22)
    original = os.open

    def reject(name, flags, **kwargs):
        if name == "restricted":
            raise PermissionError("test")
        return original(name, flags, **kwargs)

    monkeypatch.setattr(cache.os, "open", reject)
    assert await cache.usage(tmp_path, ["a"], False) == totals(1, 1, 1, 15, True)


async def test_cancellation_joins_thread_and_releases_handles(tmp_path, monkeypatch):
    put(tmp_path, "profiles/a/ShaderCache/sub/first", 1)
    entered, proceed = threading.Event(), threading.Event()
    scanning = os.scandir
    current = threading.current_thread()
    opened = []

    def blocked(fd):
        assert threading.current_thread() is not current
        opened.append(fd)
        entered.set()
        assert proceed.wait(5)
        return scanning(fd)

    with monkeypatch.context() as patch:
        patch.setattr(cache.os, "scandir", blocked)
        task = asyncio.create_task(cache.usage(tmp_path, ["a"], False))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        finally:
            proceed.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert len(opened) == 1
    with pytest.raises(OSError):
        os.fstat(opened[0])


@pytest.mark.parametrize("ident", [".", "..", "outside/profile", "/absolute"])
async def test_ids_cannot_escape_profile_directory(tmp_path, ident):
    with pytest.raises(Error, match="invalid_id"):
        await cache.usage(tmp_path, [ident], False)
