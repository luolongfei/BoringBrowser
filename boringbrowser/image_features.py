# SPDX-License-Identifier: GPL-3.0-only
"""Preserve Playwright's Chromium defaults when testing the image limit."""

import os


def merge_image_feature(options: dict, limit_bytes: int) -> None:
    """Add the process-wide feature to launch options before starting Chromium."""
    if type(limit_bytes) is not int or not 0 <= limit_bytes <= 2**31 - 1:
        raise ValueError("Invalid image response limit")
    args = options.get("args") or ()
    ignored = options.get("ignore_default_args") or ()
    if ignored is True or any(
        arg.partition("=")[0] in ("--enable-features", "-enable-features")
        for arg in (*args, *ignored)
    ):
        raise ValueError("Conflicting --enable-features option")

    # Playwright 1.66.1 filters whole arguments. Chromium takes the last
    # occurrence of a switch, so replace just the original feature list.
    features = "SkipListAccountsWithoutGaiaCookies"
    if not os.getenv("PLAYWRIGHT_LEGACY_SCREENSHOT"):
        features = "CDPScreenshotNewSurface," + features
    original = "--enable-features=" + features
    options["ignore_default_args"] = [*ignored, original]
    options["args"] = [*args, f"{original},ImageResponseLimit:max_bytes/{limit_bytes}"]
