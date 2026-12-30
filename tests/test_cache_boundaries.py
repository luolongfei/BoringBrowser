# SPDX-License-Identifier: GPL-3.0-only
"""Only remove the stopped profile's previously inspected cache directories."""

import io
import os
from types import SimpleNamespace

import pytest

from boringbrowser import Error, cache


def fixture(root, name="a/Default/Cache"):
    item = root / "profiles" / name / "fixture"
    item.parent.mkdir(parents=True)
    item.write_bytes(b"1234")
    return item


async def test_storage_helpers_share_validation(tmp_path):
    item = fixture(tmp_path)
    other = fixture(tmp_path, "../other/Default/Cache")
    for call in (cache.usage, cache.discard):
        with pytest.raises(Error, match="invalid_id"):
            await call(tmp_path, ["a", "../other"], False)
        for ids, flag in (
            ([], True),
            (["a"] * 101, True),
            (["a"], 1),
            ("a", False),
            (None, False),
        ):
            with pytest.raises(Error):
                await call(tmp_path, ids, flag)
        assert item.exists() and other.exists()
        result = await call(tmp_path, ["a", "a"], False)
        assert result["profiles"] == result["directories"] == 1
    assert not item.exists() and other.exists()


async def test_root_replaced_with_link_is_rejected(tmp_path):
    data = tmp_path / "data"
    item = fixture(data)
    old = tmp_path / "linked"
    old.symlink_to(data, target_is_directory=True)
    for call in (cache.usage, cache.discard):
        with pytest.raises(Error, match="cache_directory_unavailable"):
            await call(old, ["a"], False)
    assert item.exists()


async def test_replaced_directory_rolls_back_entire_batch(tmp_path, monkeypatch):
    first = fixture(tmp_path, "a/ShaderCache")
    target = fixture(tmp_path).parent
    replacement = fixture(tmp_path, "b/Default/Cache").parent
    original = os.rename

    def rename(source, *args, **kwargs):
        if source == "Cache":
            original(target, tmp_path / "previous")
            original(replacement, target)
        return original(source, *args, **kwargs)

    monkeypatch.setattr(cache.os, "rename", rename)
    with pytest.raises(Error, match="cache_cleanup_failed"):
        await cache.discard(tmp_path, ["a"], False)
    assert first.exists()
    assert (tmp_path / "previous/fixture").exists()
    assert (target / "fixture").exists()
    assert not list(tmp_path.glob("bb-cache-*"))


async def test_clearing_refuses_other_device_before_moving_any_cache(
    tmp_path, monkeypatch
):
    first = fixture(tmp_path, "a/ShaderCache")
    item = fixture(tmp_path)
    original = os.stat

    def mounted(name, *args, **kwargs):
        info = original(name, *args, **kwargs)
        if name == "Cache":
            return SimpleNamespace(st_dev=info.st_dev + 1, st_mode=info.st_mode)
        return info

    monkeypatch.setattr(cache.os, "stat", mounted)
    with pytest.raises(Error, match="cache_directory_unavailable"):
        await cache.discard(tmp_path, ["a"], False)
    assert item.exists() and first.exists() and not list(tmp_path.glob("bb-cache-*"))


@pytest.mark.parametrize(
    "path", ["a", "a/Default", "a/Default/Code Cache/part", "a/ShaderCache/data"]
)
async def test_same_device_nested_mount_is_protected(tmp_path, monkeypatch, path):
    # Synthetic Linux mount records include escaped names and the Docker volume.
    root = tmp_path / "driver data"
    item = fixture(root, "a/Default/Code Cache/part")
    shader = fixture(root, "a/ShaderCache/data")
    second = fixture(root, "b/Default/Cache")
    profiles = root / "profiles"
    entries = [root, profiles / "b/Default/Local Storage", profiles / "b-other"]
    lookups = []

    def mounts(name, *args, **kwargs):
        assert name == "/proc/self/mountinfo"
        lookups.append(name)
        return io.BytesIO(
            b"".join(
                b"22 12 8:1 / "
                + os.fsencode(p).replace(b" ", b"\\040")
                + b" rw - ext4 /dev/test rw\n"
                for p in entries
            )
        )

    monkeypatch.setattr(cache, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(cache, "open", mounts, raising=False)
    monkeypatch.setattr(cache.os, "readlink", lambda fd: str(profiles))
    assert not (await cache.usage(root, ["a", "b"], False))["partial"]
    entries.append(profiles / path)
    summary = await cache.usage(root, ["a", "b"], False)
    assert summary["partial"] and summary["files"] == 1
    with pytest.raises(Error, match="cache_directory_unavailable"):
        await cache.discard(root, ["b", "a"], False)
    assert item.exists() and second.exists() and shader.exists()
    assert len(lookups) == 3
    assert (await cache.discard(root, ["b"], False))["directories"] == 1
    assert not second.exists()


async def test_measurement_reports_partial_on_mid_scan_replacement(
    tmp_path, monkeypatch
):
    folder = fixture(tmp_path).parent
    original = os.scandir

    def replace(fd):
        folder.rename(tmp_path / "previous")
        fixture(tmp_path).write_bytes(b"123456789")
        return original(fd)

    with monkeypatch.context() as patch:
        patch.setattr(cache.os, "scandir", replace)
        assert (await cache.usage(tmp_path, ["a"], False))["partial"]
    assert (await cache.usage(tmp_path, ["a"], False))["bytes"] == 9


@pytest.mark.parametrize("what", ["stage", "cache", "unexpected"])
async def test_worker_removes_only_validated_targets(tmp_path, monkeypatch, what):
    fixture(tmp_path)
    submit = cache.asyncio.to_thread
    marker = None

    async def replace(operation, *args):
        nonlocal marker
        stage = next(tmp_path.glob("bb-cache-*"))
        if what != "unexpected":
            target = stage if what == "stage" else stage / "0"
            target.rename(tmp_path / "saved")
            target.mkdir()
        marker = (stage if what != "cache" else stage / "0") / "keep"
        marker.write_bytes(b"retained")
        return await submit(operation, *args)

    monkeypatch.setattr(cache.asyncio, "to_thread", replace)
    with pytest.raises(Error, match="cache_cleanup_failed"):
        await cache.discard(tmp_path, ["a"], False)
    assert marker.read_bytes() == b"retained"


async def test_linked_data_survives_clearing(tmp_path):
    folder = fixture(tmp_path).parent
    outside = fixture(tmp_path, "b/Default/Cache")
    (folder / "link").symlink_to(outside.parent, target_is_directory=True)
    os.link(outside, folder / "hard")
    result = await cache.usage(tmp_path, ["a"], False)
    assert result["partial"] and result["bytes"] == 4
    assert (await cache.discard(tmp_path, ["a"], False))["directories"] == 1
    assert not folder.exists()
    assert outside.read_bytes() == b"1234" and outside.stat().st_nlink == 1


async def test_rollback_preserves_newly_occupied_slot(tmp_path, monkeypatch):
    restored = fixture(tmp_path, "a/ShaderCache")
    changed = fixture(tmp_path)
    last = fixture(tmp_path, "a/Default/Code Cache")
    original = os.rename

    def interrupted(source, *args, **kwargs):
        if source == "Code Cache":
            fixture(tmp_path).write_bytes(b"replacement")
            raise OSError("fixture")
        return original(source, *args, **kwargs)

    monkeypatch.setattr(cache.os, "rename", interrupted)
    with pytest.raises(Error, match="cache_cleanup_failed"):
        await cache.discard(tmp_path, ["a"], False)
    assert restored.exists() and last.exists()
    assert changed.read_bytes() == b"replacement"
    assert next(tmp_path.glob("bb-cache-*/*/fixture")).read_bytes() == b"1234"
