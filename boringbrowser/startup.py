# SPDX-License-Identifier: GPL-3.0-only
"""Profile startup actions. Stage inputs before navigating to any user site."""

from __future__ import annotations

import asyncio
import html
import os
import stat
from contextlib import ExitStack

from yarl import URL

from .cookies import MAX_COOKIES, format_cookies, validate_cookies
from .settings import Error, check, validate_start_url

PRIVATE = frozenset(("account", "startupCookies", "lastTabs"))
HISTORY = ("History", "History-journal", "History-wal", "History-shm")
SWITCHES = ("clearCookies", "clearHistory", "showHome", "restoreTabs", "requireNetwork")


def normalize_startup(raw):
    check(
        isinstance(raw, dict)
        and set(raw) <= {*SWITCHES, "cache", "waitMs", "windowSize"},
        "invalid_startup",
    )
    check(all(type(raw.get(k, False)) is bool for k in SWITCHES), "invalid_startup")
    check(not (raw.get("clearHistory") and raw.get("restoreTabs")), "invalid_startup")
    wait = raw.get("waitMs", 0)
    check(type(wait) is int and 0 <= wait <= 3600000, "invalid_wait")
    cache = raw.get("cache", "keep")
    check(cache in ("keep", "resources", "all"), "invalid_startup")
    result = {k: True for k in SWITCHES if raw.get(k)}
    if wait:
        result["waitMs"] = wait
    if cache != "keep":
        result["cache"] = cache
    size = raw.get("windowSize")
    if size is not None:
        check(
            isinstance(size, list)
            and len(size) == 2
            and all(type(n) is int for n in size)
            and 500 <= size[0] <= 8192
            and 200 <= size[1] <= 8192,
            "invalid_startup",
        )
        result["windowSize"] = list(size)
    return result


def account_fields(raw):
    check(
        isinstance(raw, dict) and raw.keys() <= {"username", "password", "totpSecret"},
        "invalid_account",
    )
    check(
        all(
            isinstance(v, str)
            and len(v) <= 1024
            and not any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in v)
            for v in raw.values()
        ),
        "invalid_account",
    )
    return {k: v for k, v in raw.items() if v}


def pending_cookies(rows):
    check(isinstance(rows, list), "invalid_cookies")
    if not rows or not isinstance(rows[0], dict) or "cookie" not in rows[0]:
        return validate_cookies(rows, formatting=True)
    check(len(rows) <= 20, "invalid_cookies")
    result = []
    for row in rows:
        check(
            isinstance(row, dict)
            and {"cookie"} <= row.keys() <= {"cookie", "hostname"},
            "invalid_cookies",
        )
        result.extend(format_cookies(row["cookie"], row.get("hostname")))
        check(len(result) <= MAX_COOKIES, "invalid_cookies")
    return result


def clear_history(directory):
    # Only Chromium's visit database in this locked, stopped profile. Never
    # traverse a user-controlled link, touch bookmarks or remove site data.
    try:
        with ExitStack() as stack:
            root = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, root)
            try:
                folder = os.open(
                    "Default", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root
                )
            except FileNotFoundError:
                return
            stack.callback(os.close, folder)
            files = []
            for name in HISTORY:
                try:
                    item = os.stat(name, dir_fd=folder, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                check(stat.S_ISREG(item.st_mode), "history_unavailable", 409)
                files.append(name)
            for name in files:
                os.unlink(name, dir_fd=folder)
    except OSError:
        raise Error("history_unavailable", 409) from None


def restore_urls(configured, saved):
    """Keep distinct explicit URLs. Restore each remaining origin and path once."""

    def key(url):
        u = URL(url)
        return u.scheme, u.raw_host, u.port, u.raw_path

    # A saved tab has no query or fragment. It must not reopen a stripped
    # variant of an explicit URL, even when Chrome normalized its root or port.
    urls = list(dict.fromkeys(configured))
    seen = {key(url) for url in urls}
    for url in saved:
        if len(urls) >= 12:
            break
        path = key(url)
        if path not in seen:
            seen.add(path)
            urls.append(url)
    return urls


def local_tabs(pages):
    # urlsplit caches its input. Only pass a bounded origin and path to the
    # startup validator. One extra character distinguishes a long path from
    # a valid 4096-character address followed by a query or fragment.
    result = []
    for page in pages:
        raw = page.url
        if not isinstance(raw, str):
            continue
        scheme, separator, rest = raw[:4097].partition("://")
        if not separator or scheme.lower() not in ("http", "https"):
            continue
        rest = rest.partition("?")[0].partition("#")[0]
        authority = rest.partition("/")[0]
        if not authority or "@" in authority:
            continue
        address = scheme.lower() + separator + rest
        if address in result:
            continue
        try:
            validate_start_url(address)
        except Error:
            continue
        result.append(address)
        if len(result) == 12:
            break
    return result


class TabSnapshot:
    """Track the default context in memory. Write only at session shutdown."""

    def __init__(self, context, schedule):
        self.context = context
        self._schedule = schedule
        self._frozen = False
        self._timer = self._probe = self._cdp = None
        self._urls = local_tabs(context.pages)
        for page in context.pages:
            self._watch(page)
        context.on("page", self._opened)
        context.once("close", self._freeze)

    def _watch(self, page):
        page.on("framenavigated", self._navigated)
        page.once("close", self._closed)

    def _opened(self, page):
        if self._frozen:
            return
        self._watch(page)
        self._capture()

    def _navigated(self, frame):
        if not self._frozen and frame.parent_frame is None:
            self._capture()

    def _cancel_timer(self):
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def _capture(self):
        self._cancel_timer()
        if not self._frozen and self.context.browser.is_connected():
            self._urls = local_tabs(self.context.pages)

    def _closed(self, page):
        # The caller can keep a closed page after the browser is gone.
        page.remove_listener("framenavigated", self._navigated)
        if self._frozen:
            return
        # Window shutdown also sends individual page closes before disconnect.
        # An empty but live context clears the snapshot after a short grace period.
        self._cancel_timer()
        self._timer = asyncio.get_running_loop().call_later(0.25, self._capture)
        if self.context.pages and (self._probe is None or self._probe.done()):
            self._probe = self._schedule(self._confirm_close())

    async def _confirm_close(self):
        if self._frozen:
            return
        from playwright.async_api import Error as PlaywrightError

        # A browser round trip confirms an individual close before a later quit.
        # Allocate one browser-owned session lazily. It never reads page content.
        try:
            if self._cdp is None:
                cdp = await self.context.browser.new_browser_cdp_session()
                if self._frozen:
                    return
                self._cdp = cdp
            else:
                await self._cdp.send("Browser.getVersion")
        except PlaywrightError:
            return
        if not self._frozen and self.context.pages:
            self._capture()

    def _freeze(self, _=None):
        if self._frozen:
            return
        self._frozen = True
        self._cancel_timer()
        # Do not keep the driver's bound scheduler or other tabs alive through
        # a retained context. Leave the user's own event handlers untouched.
        self.context.remove_listener("page", self._opened)
        self.context.remove_listener("close", self._freeze)
        for page in self.context.pages:
            page.remove_listener("framenavigated", self._navigated)
            page.remove_listener("close", self._closed)
        self._schedule = self._probe = self._cdp = self.context = None

    def finish(self):
        self._capture()
        self._freeze()
        return self._urls


def store_private(store, ident, field, value):
    # Keep the profile object stable so waiting launches still see the same
    # settings. Restore its exact previous value on a failed vault write.
    check(field in ("lastTabs", "startupCookies"))
    profile = store.data["profiles"][ident]
    previous = profile.get(field)
    if previous == value or not (previous or value):
        return
    profile[field] = value
    try:
        store.save()
    except BaseException:
        if previous is None:
            del profile[field]
        else:
            profile[field] = previous
        raise


def home_page(profile):
    title = html.escape(profile["name"])
    return (
        '<!doctype html><meta charset="utf-8">'
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>BoringBrowser</title><style>html{color-scheme:light dark}"
        "body{font:16px system-ui;display:grid;place-content:center;min-height:90vh}"
        "p{color:#5282ef;margin:0}h1{max-width:80vw;overflow-wrap:anywhere}</style>"
        f"<p>BoringBrowser · #{profile['seq']}</p><h1>{title}</h1>"
    )
