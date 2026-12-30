# SPDX-License-Identifier: GPL-3.0-only
"""Scope the persistent Playwright controller to contexts it owns."""

import hashlib


def patched_bundle(upstream: bytes) -> bytes:
    """Transform only the audited Playwright 1.66.1 Chromium dispatcher."""
    digest = "25ccfd330316c795011c727fbdf4b1ebef6d63eb1f2fa02759c7e45eff94f873"
    if hashlib.sha256(upstream).hexdigest() != digest:
        raise ValueError("Unexpected Playwright 1.66.1 coreBundle.js checksum")

    # Only a persistent launch has userDataDir. A CDP client also has a
    # persistent context, but must keep its normal attach behavior.
    startup = b"        browser._defaultContext = new CRBrowserContext(browser, void 0, options.persistent);"
    identify = b"""        if (options.userDataDir) {
          const { defaultBrowserContextId } = await session.send("Target.getBrowserContexts");
          if (typeof defaultBrowserContextId !== "string" || !defaultBrowserContextId)
            throw new Error("Chromium did not expose a default browser context ID");
          browser._defaultContextId = defaultBrowserContextId;
        }
"""
    # Preserve the synchronous lookup of locally created contexts. Detach
    # foreign targets before any page, worker or DevTools initialization.
    fallback = b"""        let context = this._contexts.get(targetInfo.browserContextId) || null;
        if (!context) {
"""
    guard = b"""          if (this._defaultContextId && targetInfo.browserContextId !== this._defaultContextId) {
            session.detach().catch(() => {});
            return;
          }
"""
    if upstream.count(startup) != 1 or upstream.count(fallback) != 1:
        raise ValueError("Unexpected Playwright Chromium dispatcher")
    return upstream.replace(startup, identify + startup).replace(
        fallback, fallback + guard
    )
