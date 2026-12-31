# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in Chromium settings for an exclusively held browser profile."""

import asyncio
import json
import stat
from contextlib import AsyncExitStack, suppress
from pathlib import Path

_FLAGS = {
    "blockImages": "--blink-settings=imagesEnabled=false",
    "muteAudio": "--mute-audio",
    "limitAutoplay": "--autoplay-policy=user-gesture-required",
    "disableGpu": "--disable-gpu",
}
_DENY = {
    "blockNotifications": ("notifications",),
    "blockClipboard": ("clipboard-read", "clipboard-write"),
    "blockClipboardRead": ("clipboard-read",),
    "blockLocation": ("geolocation",),
    "blockCamera": ("camera",),
    "blockMicrophone": ("microphone",),
}
_PREFS = {
    "blockTranslation": ("Default/Preferences", "translate.enabled", False),
    "blockPasswordPrompt": ("Default/Preferences", "credentials_enable_service", False),
    "doNotTrack": ("Default/Preferences", "enable_do_not_track", True),
    # Chromium's MemorySaverModeState uses 2 for enabled. 1 is deprecated.
    "memorySaver": ("Local State", "performance_tuning.high_efficiency_mode.state", 2),
}
MAX_IMAGE_KIB = (2**31 - 1) // 1024
MAX_DISK_CACHE_MIB = (2**31 - 1) // (1024 * 1024)
_KEYS = _FLAGS.keys() | _DENY.keys() | _PREFS.keys() | {"blockMedia"}


def normalize_browsing(raw: dict | None) -> dict:
    from .settings import check

    if raw is None:
        return {}
    check(isinstance(raw, dict), "invalid_browsing")
    flags = raw.copy()
    size = flags.pop("imageLimitKiB", 0)
    cache = flags.pop("diskCacheMiB", 0)
    check(
        flags.keys() <= _KEYS
        and all(type(v) is bool for v in flags.values())
        and type(cache) is int
        and 0 <= cache <= MAX_DISK_CACHE_MIB
        and type(size) is int
        and 0 <= size <= MAX_IMAGE_KIB
        and (not size or flags.get("blockImages")),
        "invalid_browsing",
    )
    enabled = {k: True for k, v in flags.items() if v}
    if size:
        enabled["imageLimitKiB"] = size
    if cache:
        enabled["diskCacheMiB"] = cache
    return enabled


def merge_browsing(saved: dict, overrides: dict) -> dict:
    """A one-off or sparse update can switch images back on in a single field."""
    from .settings import check

    check(isinstance(overrides, dict), "invalid_browsing")
    merged = {**saved, **overrides}
    if overrides.get("blockImages") is False and "imageLimitKiB" not in overrides:
        merged.pop("imageLimitKiB", None)
    return normalize_browsing(merged)


def launch_options(options: dict) -> dict:
    enabled = normalize_browsing(options)
    # For a positive size, wait for response headers instead of disabling all images.
    if "imageLimitKiB" in enabled:
        del enabled["blockImages"]
    args = [flag for key, flag in _FLAGS.items() if key in enabled]
    if cache := enabled.get("diskCacheMiB"):
        args.append(f"--disk-cache-size={cache * 1024 * 1024}")
    return {"args": args} if args else {}


def _read(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return {}
    if not stat.S_ISREG(mode):
        raise ValueError
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise TypeError
    return data


def _encode(data):
    return json.dumps(data, separators=(",", ":"), allow_nan=False).encode()


def prepare_browsing(directory: Path, options: dict) -> None:
    """Apply only the managed leaves. Restore them on the next unselected launch."""
    from .settings import Error, atomic

    enabled = normalize_browsing(options)
    journal = directory / ".bb-browsing.json"
    try:
        if directory.is_symlink():
            raise ValueError
        previous = _read(journal)
        if previous.keys() - _PREFS.keys():
            raise ValueError
        originals = {}
        documents = {}
        changed = set()
        for key, (filename, pref, forced) in _PREFS.items():
            if key not in enabled and key not in previous:
                continue
            path = directory / filename
            if path not in documents:
                if path.parent.is_symlink():
                    raise ValueError
                documents[path] = _read(path)
            section = documents[path]
            *parents, name = pref.split(".")
            for parent in parents:
                section = section.setdefault(parent, {})
                if not isinstance(section, dict):
                    raise TypeError
            value = section.get(name)
            original = previous.get(key)
            if (name in section and type(value) is not type(forced)) or (
                original is not None and type(original) is not type(forced)
            ):
                raise TypeError

            if key in enabled:
                # A later manual change becomes the new baseline.
                originals[key] = previous.get(key, value) if value == forced else value
                desired = forced
            elif value == forced:
                desired = previous[key]
            else:
                continue
            if desired != value:
                changed.add(path)
                if desired is None:
                    del section[name]
                else:
                    section[name] = desired

        writes = {path: _encode(documents[path]) for path in changed}
        # Record original scalars before writing. Keep old entries until all
        # restorations succeed, so an interrupted launch can be retried.
        pending = previous | originals
        if pending != previous:
            atomic(journal, _encode(pending))
        for path, data in writes.items():
            path.parent.mkdir(mode=0o700, exist_ok=True)
            atomic(path, data)
        if pending != originals:
            if originals:
                atomic(journal, _encode(originals))
            else:
                journal.unlink()
    except (OSError, TypeError, ValueError, RecursionError):
        raise Error("invalid_browsing") from None


async def _deny_permissions(context, names):
    from playwright.async_api import Error as PlaywrightError

    # A browser session owns its permission overrides until detach. A page
    # session would lose them when the first tab closes.
    async with asyncio.timeout(10):
        async with AsyncExitStack() as stack:
            if context.pages:
                probe = context.pages[0]
            else:
                probe = await context.new_page()
                stack.push_async_callback(probe.close)
            target = await context.new_cdp_session(probe)
            stack.push_async_callback(target.detach)
            info = (await target.send("Target.getTargetInfo"))["targetInfo"]
        session = await context.browser.new_browser_cdp_session()

        async def release(*_):
            with suppress(PlaywrightError):
                await session.detach()

        try:
            for name in names:
                await session.send(
                    "Browser.setPermission",
                    {
                        "permission": {"name": name},
                        "setting": "denied",
                        "browserContextId": info["browserContextId"],
                    },
                )
            context.once("close", release)
        except BaseException:
            await release()
            raise


async def configure_context(context, options: dict) -> None:
    """Apply context-wide controls before the first application navigation."""
    from playwright.async_api import Error as PlaywrightError

    from .settings import Error

    enabled = normalize_browsing(options)
    names = sorted({name for key in enabled for name in _DENY.get(key, ())})
    try:
        if names:
            await _deny_permissions(context, names)
        if "doNotTrack" in enabled:
            # Headless Shell does not consume Chrome profile preferences.
            await context.set_extra_http_headers({"DNT": "1"})
    except (PlaywrightError, TimeoutError, KeyError):
        raise Error("invalid_browsing") from None
