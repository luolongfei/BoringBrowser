# SPDX-License-Identifier: GPL-3.0-only
"""Disk cache hints are opt-in, per browser, and never trigger a cache cleanup."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from boringbrowser import Driver, Error, Session
from boringbrowser.browsing import (
    launch_options,
    merge_browsing,
    normalize_browsing,
    prepare_browsing,
)
from boringbrowser.settings import validate_profile


@pytest.mark.parametrize("value", [False, True, 0.0, 1.0, -1, 2048, "64", None, {}, []])
def test_reject_invalid_cache_hint(value):
    with pytest.raises(Error, match="^invalid_browsing$"):
        normalize_browsing({"diskCacheMiB": value})


def test_cache_hint_is_only_a_numeric_launch_argument(tmp_path):
    assert normalize_browsing({"diskCacheMiB": 0}) == {}
    assert launch_options({"diskCacheMiB": 0}) == {}
    assert launch_options({"diskCacheMiB": 1}) == {
        "args": ["--disk-cache-size=1048576"]
    }
    saved = {"diskCacheMiB": 2047, "blockImages": True, "imageLimitKiB": 2}
    assert launch_options(saved) == {"args": ["--disk-cache-size=2146435072"]}
    assert merge_browsing(saved, {"diskCacheMiB": 0}) == {
        "blockImages": True,
        "imageLimitKiB": 2,
    }
    assert merge_browsing(saved, {"blockImages": False}) == {"diskCacheMiB": 2047}
    with pytest.raises(Error, match="^invalid_browsing$"):
        launch_options({"diskCacheMiB": 1, "args": ["--disk-cache-dir=other"]})
    prepare_browsing(tmp_path, saved)
    assert not list(tmp_path.iterdir())


async def test_cache_hint_is_reported_on_the_session_only():
    hint = {"diskCacheMiB": 32}
    profile = validate_profile({"id": "sample", "seq": 1, "browsing": hint})
    session = Session(None, profile, "persistent", "fixed", None)
    session.phase = "running"
    context = Mock(spec=["is_closed", "once"])
    session.browser = SimpleNamespace(new_context=AsyncMock(return_value=context))
    assert session.info()["browsing"] == hint
    assert await session.new_context() is context
    args = session.browser.new_context.await_args.kwargs
    assert not (args.keys() & {"args", "browsing", "diskCacheMiB"})


async def test_cache_hint_overrides_never_switch_engines_or_persist(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("BB_CHROME", raising=False)
    launch = AsyncMock(side_effect=Error("captured"))
    async with Driver(tmp_path, idle_seconds=60) as driver:
        driver.pw = SimpleNamespace(
            chromium=SimpleNamespace(launch_persistent_context=launch), stop=AsyncMock()
        )
        saved = {"diskCacheMiB": 64, "muteAudio": True}
        first = driver.configure(browsing=saved)
        other = driver.configure()
        for env, overrides, full, expected in [
            (first, {"diskCacheMiB": 0}, True, []),
            (first, {"diskCacheMiB": 8}, False, ["--disk-cache-size=8388608"]),
            (first, None, True, ["--disk-cache-size=67108864"]),
            (other, None, False, []),
        ]:
            with pytest.raises(Error, match="^captured$"):
                await driver.launch(env, browsing=overrides, full_browser=full)
            options = launch.await_args.kwargs
            assert options.get("channel") == ("chromium" if full else None)
            assert options["chromium_sandbox"] and options["headless"]
            assert ("--mute-audio" in options["args"]) == (env == first)
            assert [
                a for a in options["args"] if a.startswith("--disk-cache")
            ] == expected
            assert not driver.running
        assert driver.store.data["profiles"][first]["browsing"] == saved
