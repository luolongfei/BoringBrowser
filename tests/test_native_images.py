# SPDX-License-Identifier: GPL-3.0-only
"""Never disable the CDP image policy just because a Chromium path was supplied."""

import asyncio
import hashlib
import os
from unittest.mock import AsyncMock

import pytest

from boringbrowser import Driver, Error, native_images


def candidate(root):
    chrome = root / "chrome"
    chrome.write_bytes(b"example binary")
    chrome.chmod(0o755)
    marker = root / "image-response-limit.sha256"
    marker.write_text(hashlib.sha256(chrome.read_bytes()).hexdigest() + "  ./chrome\n")
    return chrome, marker


async def test_optional_candidate_rechecks_file_and_shares_first_hash(
    tmp_path, monkeypatch
):
    binary, marker = candidate(tmp_path)
    monkeypatch.setenv("BB_NATIVE_IMAGE_LIMIT", "1")
    hashes = []
    original = hashlib.file_digest

    def count(stream, algorithm):
        hashes.append(stream.name)
        return original(stream, algorithm)

    monkeypatch.setattr(hashlib, "file_digest", count)
    launches = [{"args": ["--enable-automation"]} for _ in range(8)]
    await asyncio.gather(
        *(native_images.enable_native_limit(binary, launch, 7) for launch in launches)
    )
    assert len(hashes) == 1
    for options in launches:
        assert options["args"][0] == "--enable-automation"
        assert options["args"][1].endswith(",ImageResponseLimit:max_bytes/7168")
        assert len(options["ignore_default_args"]) == 1

    # Replace the executable at the same path while leaving the marker alone.
    binary.write_bytes(b"another binary")
    with pytest.raises(Error, match="native_image_limit_unavailable") as exc:
        await native_images.enable_native_limit(binary, {}, 7)
    assert exc.value.status == 422 and len(hashes) == 2


@pytest.mark.parametrize(
    "case",
    [
        "absent",
        "corrupted",
        "linked",
        "linked_executable",
        "relative",
        "disabled",
        "non_executable",
    ],
)
async def test_refuse_missing_or_stale_manifest(tmp_path, monkeypatch, case):
    binary, marker = candidate(tmp_path)
    monkeypatch.setenv("BB_NATIVE_IMAGE_LIMIT", "1")
    if case == "absent":
        marker.unlink()
    elif case == "corrupted":
        marker.write_text("a" * 64 + "  ./chrome\n")
    elif case in ("linked", "linked_executable"):
        path = marker if case == "linked" else binary
        path.symlink_to(path.rename(tmp_path / "renamed"))
    elif case == "relative":
        binary = "chrome"
    elif case == "disabled":
        monkeypatch.setenv("BB_NATIVE_IMAGE_LIMIT", "no")
    elif case == "non_executable":
        binary.chmod(0o644)
    options = {"args": ["--enable-automation"]}
    with pytest.raises(Error, match="native_image_limit_unavailable"):
        await native_images.enable_native_limit(binary, options, 1)
    assert options == {"args": ["--enable-automation"]}


@pytest.mark.parametrize("denied", [False, True])
async def test_reject_bad_installation_before_profile_cleanup(
    tmp_path, monkeypatch, denied
):
    from boringbrowser import cache

    monkeypatch.setenv("BB_NATIVE_IMAGE_LIMIT", "1")
    discard = AsyncMock()
    monkeypatch.setattr(cache, "discard", discard)
    binary = tmp_path / "missing"
    if denied:
        binary, _ = candidate(tmp_path)
        access = os.access

        def deny_execute(path, mode, **kwargs):
            if path == binary and mode == os.X_OK:
                return False
            return access(path, mode, **kwargs)

        monkeypatch.setattr(os, "access", deny_execute)
    async with Driver(tmp_path, executable=str(binary)) as driver:
        profile = driver.configure(
            mode="persistent",
            browsing={"blockImages": True, "imageLimitKiB": 1},
            startup={"cache": "all"},
        )
        with pytest.raises(Error, match="native_image_limit_unavailable"):
            await driver.launch(profile)
        discard.assert_not_awaited()
        assert not driver.running
