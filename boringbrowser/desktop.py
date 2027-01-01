# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in local browser features. Never accept extension paths from HTTP."""

from __future__ import annotations

import asyncio
import json
import re
from contextlib import suppress
from pathlib import Path

from .settings import Error, check


def _manifest(directory: Path) -> None:
    """Validate MV3's required keys. Chromium validates extension-specific keys."""
    file = directory / "manifest.json"
    reason = "invalid_extension_manifest"
    try:
        check(not file.is_symlink() and file.is_file(), reason)
        manifest = json.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        raise Error(reason) from None
    check(isinstance(manifest, dict), reason)
    version = manifest.get("manifest_version")
    check(type(version) is int and version == 3, reason)
    name = manifest.get("name")
    check(isinstance(name, str) and name.strip() and len(name) <= 75, reason)
    numbers = manifest.get("version")
    check(isinstance(numbers, str), reason)
    parts = numbers.split(".")
    check(
        1 <= len(parts) <= 4
        and all(
            re.fullmatch(r"0|[1-9][0-9]{0,4}", part) and int(part) <= 65535
            for part in parts
        )
        and any(part != "0" for part in parts),
        reason,
    )


def _safe_name(path: Path) -> bool:
    # Chromium splits extension switches on commas, even if argv was not
    # interpreted by a shell. Check again after resolving aliases.
    return not re.search(r"[,\x00-\x1f\x7f\ud800-\udfff]", str(path))


def extension_paths(extensions) -> tuple[str, ...]:
    result = []
    for value in extensions:
        try:
            directory = Path(value)
            check(
                directory.is_absolute() and _safe_name(directory),
                "invalid_extension_path",
            )
            directory = directory.resolve(strict=True)
            check(
                directory.is_dir() and _safe_name(directory), "invalid_extension_path"
            )
        except (OSError, ValueError, TypeError, RuntimeError):
            raise Error("invalid_extension_path") from None
        _manifest(directory)
        result.append(str(directory))
    return tuple(dict.fromkeys(result))


def browser_options(executable, extensions: tuple[str, ...]) -> dict:
    """Select the full Chromium binary and restore ordinary desktop safeguards."""
    options = {
        "ignore_default_args": [
            "--disable-ipc-flooding-protection",
            "--disable-popup-blocking",
            "--unsafely-disable-devtools-self-xss-warnings",
        ],
        "args": ["--enable-automation"],
    }
    if not executable:
        options["channel"] = "chromium"
    if extensions:
        paths = ",".join(extensions)
        options["args"].extend(
            [f"--disable-extensions-except={paths}", f"--load-extension={paths}"]
        )
    return options


def on_demand_renderer(options: dict) -> None:
    """Skip only Chromium's speculative renderer, never site isolation itself."""
    # Chromium uses the last feature switch. Preserve the complete pinned
    # Playwright 1.66.1 list, tested against Browser.getBrowserCommandLine.
    original = (
        "--disable-features=AvoidUnnecessaryBeforeUnloadCheckSync,"
        "DestroyProfileOnBrowserClose,HttpsUpgrades,HttpsFirstBalancedModeAutoEnable,"
        "LensOverlay,MediaRouter,PaintHolding,SuppressFullscreenFromUnfocusedView,"
        "ThirdPartyStoragePartitioning,AvoidCorsURLLoaderRestartOnRedirect,"
        "TcpPortRandomizationWin,OptimizationHints,NetworkTimeServiceQuerying,"
        "AimEnabled,PreconnectToSearch,msForceBrowserSignIn,"
        "msEdgeUpdateLaunchServicesPreferredVersion"
    )
    args = options.get("args", [])
    ignored = options.get("ignore_default_args", [])
    if ignored is True or any(
        s.partition("=")[0] in {"--disable-features", "-disable-features"}
        for s in (*args, *ignored)
    ):
        raise ValueError("Conflicting --disable-features option")
    options["ignore_default_args"] = [*ignored, original]
    options["args"] = [*args, original + ",SpareRendererForSitePerProcess"]


async def verify_extensions(context, paths: tuple[str, ...]) -> None:
    """Fail closed if this Chromium build ignores sideloading or a manifest."""
    from playwright.async_api import Error as PlaywrightError

    # Query Chromium's own local extensions page. Do not assume that every MV3
    # extension has a worker, or put paths/credentials in the public session.
    page = await context.new_page()
    try:
        async with asyncio.timeout(10):
            await page.goto("chrome://extensions/", wait_until="domcontentloaded")
            loaded = await page.evaluate(
                """async (requested) => {
                    const installed = await chrome.developerPrivate.getExtensionsInfo();
                    return requested.every(path => installed.some(extension =>
                        extension.path === path && extension.state === "ENABLED"
                    ));
                }""",
                paths,
            )
            check(loaded, "extension_not_loaded", 422)
    except (PlaywrightError, TimeoutError):
        raise Error("extension_verification_failed", 502) from None
    finally:
        with suppress(PlaywrightError):
            await page.close()
