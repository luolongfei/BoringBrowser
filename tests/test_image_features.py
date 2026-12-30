# SPDX-License-Identifier: GPL-3.0-only
"""Keep one feature switch with the defaults of the pinned Playwright."""

import os

import pytest
from playwright.async_api import async_playwright

from boringbrowser.desktop import browser_options
from boringbrowser.image_features import merge_image_feature


@pytest.mark.parametrize("limit", [True, 1.0, -1, 2**31])
def test_reject_invalid_limit_before_mutating_options(limit):
    options = {}
    with pytest.raises(ValueError):
        merge_image_feature(options, limit)
    assert options == {}


@pytest.mark.parametrize(
    "options",
    [
        {"args": ["--enable-features=Other"]},
        {"args": ["--enable-features"]},
        {"ignore_default_args": ["--enable-features=Other"]},
        {"ignore_default_args": True},
    ],
)
def test_reject_conflicting_switches(options):
    with pytest.raises(ValueError, match="--enable-features"):
        merge_image_feature(options, 1024)


@pytest.mark.parametrize("legacy,limit", [("", 0), ("1", 2**31 - 1)])
async def test_chromium_receives_one_merged_switch(monkeypatch, legacy, limit):
    monkeypatch.setenv("PLAYWRIGHT_LEGACY_SCREENSHOT", legacy)
    options = browser_options("explicit", ())
    original = "--enable-features=" + ("" if legacy else "CDPScreenshotNewSurface,")
    original += "SkipListAccountsWithoutGaiaCookies"
    merged = f"{original},ImageResponseLimit:max_bytes/{limit}"
    expected_ignore = [*options["ignore_default_args"], original]
    merge_image_feature(options, limit)
    assert options["ignore_default_args"] == expected_ignore
    assert options["args"] == ["--enable-automation", merged]
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=os.environ.get("BB_CHROME") or None,
            chromium_sandbox=True,
            **options,
        )
        try:
            session = await browser.new_browser_cdp_session()
            result = await session.send("Browser.getBrowserCommandLine")
            flags = [
                s for s in result["arguments"] if s.startswith("--enable-features=")
            ]
            assert flags == [merged]
        finally:
            await browser.close()
