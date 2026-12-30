# SPDX-License-Identifier: GPL-3.0-only
"""Keep the desktop window's starting dimensions separate from the test viewport."""

import os
import sys
from unittest.mock import AsyncMock

import pytest

from boringbrowser import Driver, Error
from boringbrowser.startup import normalize_startup


@pytest.mark.parametrize(
    "size",
    [
        [],
        [800],
        [800, 600, 0],
        [499, 600],
        [800, 199],
        [8193, 600],
        [800, 8193],
        [True, 600],
        [800, False],
        [800.0, 600],
        [800, 600.5],
        ["800", 600],
        [800, "600"],
        [None, 600],
        "800,600",
        {"width": 800, "height": 600},
    ],
)
def test_invalid_window_size(size):
    with pytest.raises(Error, match="invalid_startup"):
        normalize_startup({"windowSize": size})


@pytest.mark.parametrize("size", [[500, 200], [8192, 8192]])
def test_window_size_limits_and_default(size):
    normalized = normalize_startup({"windowSize": size, "waitMs": 12})
    assert normalized == {"windowSize": size, "waitMs": 12}
    assert normalized["windowSize"] is not size
    assert normalize_startup({**normalized, "windowSize": None}) == {"waitMs": 12}
    assert normalize_startup({}) == {}


async def test_only_explicit_desktop_size_adds_a_launch_flag(tmp_path, monkeypatch):
    async with Driver(tmp_path) as driver:
        launch = AsyncMock(side_effect=Error("captured"))
        monkeypatch.setattr(driver.pw.chromium, "launch_persistent_context", launch)
        profile = driver.configure(size=[1024, 768], policy="fixed")
        for startup in ({}, {"windowSize": [900, 650]}, {"windowSize": None}):
            driver.configure(profile, startup=startup)
            for options in ({"headed": True}, {}, {"full_browser": True}):
                with pytest.raises(Error, match="captured"):
                    await driver.launch(profile, **options)
                kwargs = launch.await_args.kwargs
                args = kwargs["args"]
                assert kwargs["chromium_sandbox"] is True
                flags = [arg for arg in args if arg.startswith("--window-size=")]
                if options.get("headed"):
                    assert flags == (
                        ["--window-size=900,650"] if startup.get("windowSize") else []
                    )
                    assert kwargs["no_viewport"] is True and "viewport" not in kwargs
                    assert "--enable-automation" in args
                else:
                    assert not flags and "no_viewport" not in kwargs
                    assert kwargs["viewport"] == {"width": 1024, "height": 768}
                assert not driver.running


@pytest.mark.skipif(
    os.getenv("BB_TEST_DESKTOP") != "1" or sys.platform != "linux",
    reason="Requires an isolated Linux desktop",
)
async def test_linux_desktop_size_and_resize(tmp_path):
    async with Driver(tmp_path) as driver:
        profile = driver.configure(
            size=[1024, 768], policy="fixed", startup={"windowSize": [900, 650]}
        )
        async with await driver.launch(profile, headed=True) as task:
            page = task.page
            assert page.viewport_size is None
            cdp = await task.context.new_cdp_session(page)
            try:
                window = await cdp.send("Browser.getWindowForTarget")
                bounds = window["bounds"]
                assert (bounds["width"], bounds["height"]) == (900, 650)
                initial = await page.evaluate("innerWidth")
                await cdp.send(
                    "Browser.setWindowBounds",
                    {
                        "windowId": window["windowId"],
                        "bounds": {"width": 720, "height": 480},
                    },
                )
                await page.wait_for_function(
                    "w => innerWidth < w", arg=initial, timeout=5000
                )
                resized = (await cdp.send("Browser.getWindowForTarget"))["bounds"]
                assert (resized["width"], resized["height"]) == (720, 480)
                assert page.viewport_size is None
            finally:
                await cdp.detach()
        assert driver.store.data["profiles"][profile]["startup"]["windowSize"] == [
            900,
            650,
        ]
