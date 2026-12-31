# SPDX-License-Identifier: GPL-3.0-only
"""Check one operator-owned endpoint through a temporary Chromium session."""

import asyncio
import os
import re
import time
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime
from ipaddress import ip_address
from urllib.parse import unquote

from ._lifecycle import acquire_context, protected, rollback
from .preferences import normalize_preferences
from .settings import Error, proxy_config

_TIMEOUT = 12
_ENDPOINT = re.compile(
    r"(https?)://([a-z0-9.-]+)(?::([0-9]{1,5}))?"
    r"(/(?:[a-z0-9._~!$&'()*+,;=:@/-]|%[0-9a-f]{2})*)?",
    re.IGNORECASE | re.ASCII,
)
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_SERVER = re.compile(
    r"(?:https?|socks5)://(?:[a-z0-9_.-]+|\[[0-9a-f:.]+\]):[0-9]{1,5}/?",
    re.IGNORECASE | re.ASCII,
)
_DETAILS = {
    "ip": "X-BB-IP",
    "countryCode": "X-BB-Country-Code",
    "region": "X-BB-Region",
    "timeZone": "X-BB-Time-Zone",
}
_USAGE = {"used": "X-BB-Used", "usedTime": "X-BB-Used-Time"}


def endpoint():
    raw = os.getenv("BB_PROXY_CHECK_URL", "")
    match = _ENDPOINT.fullmatch(raw) if len(raw) <= 2048 else None
    if not match:
        raise Error("proxy_check_unavailable", 409)
    scheme, host, port, path = match.groups()
    scheme, host = scheme.lower(), host.lower()
    labels = host.split(".")
    # Require a dotted DNS name. Chromium implicitly bypasses proxies for
    # localhost, loopback, link-local and unspecified IP literals.
    if (
        len(host) > 253
        or len(labels) < 2
        or not all(_LABEL.fullmatch(label) for label in labels)
        or not labels[-1][0].isalpha()
        or labels[-1] in {"localhost", "local", "localdomain", "internal", "lan"}
        or host.endswith(".home.arpa")
        or (port and not 1 <= int(port) <= 65535)
        or any(part in {".", ".."} for part in unquote(path or "").split("/"))
    ):
        raise Error("proxy_check_unavailable", 409)
    default = 443 if scheme == "https" else 80
    suffix = f":{int(port)}" if port and int(port) != default else ""
    return f"{scheme}://{host}{suffix}{path or '/'}"


def available():
    try:
        endpoint()
    except Error:
        return False
    return True


async def _probe(context, page, url, fields=None):
    # Supply an inert same-origin document locally. Only a HEAD request can
    # reach the proxy. No response body is rendered or interpreted as script.
    async def restrict(route):
        request = route.request
        if request.url == url and request.redirected_from is None:
            if request.method == "GET" and request.is_navigation_request():
                await route.fulfill(
                    content_type="text/html",
                    headers={
                        "Content-Security-Policy": "default-src 'none'; connect-src 'self'"
                    },
                    body="<!doctype html>",
                )
                return
            if request.method == "HEAD" and request.resource_type == "fetch":
                await route.continue_()
                return
        await route.abort("blockedbyclient")

    await context.route("**/*", restrict)
    await page.goto(url, wait_until="domcontentloaded")
    # Routing alone does not intercept every hop of a redirect chain.
    return await page.evaluate(
        """async ({ url, fields }) => {
          const response = await fetch(url, {
            method: 'HEAD', redirect: 'error', mode: 'same-origin',
            cache: 'no-store', credentials: 'omit', referrerPolicy: 'no-referrer'
          })
          const data = {}
          if (response.ok) {
            for (const [key, name] of Object.entries(fields)) {
              const value = response.headers.get(name)
              if (value === null) continue
              if (value.length > 128) throw new Error('invalid diagnostic')
              data[key] = value
            }
          }
          return [response.ok, data]
        }""",
        {"url": url, "fields": fields or {}},
    )


@asynccontextmanager
async def _probe_scope():
    """Finish cleanup without replacing a cancellation with a browser error."""
    async with asyncio.timeout(_TIMEOUT):
        stack = AsyncExitStack()
        try:
            yield stack
        except BaseException as failure:
            await rollback(stack.aclose(), failure)
            raise
        else:
            await protected(stack.aclose())


async def require_network(browser, route, url):
    """Use the resolved launch route without reading or writing profile data."""
    try:
        async with _probe_scope() as stack:
            context = await acquire_context(
                browser.new_context(proxy=route, service_workers="block")
            )
            stack.push_async_callback(context.close)
            ok, _ = await _probe(context, await context.new_page(), url)
    except Exception:
        raise Error("network_check_failed", 502) from None
    if not ok:
        raise Error("network_check_failed", 502)


def _diagnostics(headers, check_exists):
    """Project only validated fields from the operator's HTTPS endpoint."""
    if "ip" not in headers or (check_exists and "used" not in headers):
        if check_exists:
            raise Error("proxy_check_unavailable", 409)
        return {}
    try:
        ip = headers["ip"]
        if "%" in ip:
            raise ValueError
        data = {"ip": str(ip_address(ip))}
        for key, pattern in (("countryCode", "[A-Z]{2}"), ("region", "[A-Z0-9]{1,3}")):
            if key in headers:
                if not re.fullmatch(pattern, headers[key]):
                    raise ValueError
                data[key] = headers[key]
        if "timeZone" in headers:
            zone = headers["timeZone"]
            if not zone:
                raise ValueError
            data["timeZone"] = normalize_preferences({"timezoneId": zone})["timezoneId"]
        if check_exists:
            used = headers["used"]
            if used not in ("0", "1", "false", "true"):
                raise ValueError
            data["used"] = used in ("1", "true")
            timestamp = headers.get("usedTime")
            if timestamp is not None:
                if not data["used"] or not re.fullmatch(
                    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", timestamp
                ):
                    raise ValueError
                datetime.fromisoformat(timestamp)
            data["usedTime"] = timestamp
        return data
    except (Error, TypeError, ValueError):
        raise Error("proxy_check_failed", 502) from None


async def check_proxy(driver, proxy: dict, *, check_exists: int | None = None) -> dict:
    url = endpoint()
    try:
        config = proxy_config(proxy)
    except (Error, ValueError):
        raise Error("invalid_proxy") from None
    if not config or not _SERVER.fullmatch(config["server"]):
        raise Error("invalid_proxy")

    # A plain HTTP response can be forged by the proxy itself. It only
    # demonstrates reachability. Native checks never collect diagnostics.
    fields = {}
    if check_exists is not None and url.startswith("https://"):
        fields = _DETAILS | _USAGE if check_exists else _DETAILS
    elif check_exists:
        raise Error("proxy_check_unavailable", 409)

    start = time.monotonic()
    try:
        async with _probe_scope() as stack:
            session = await stack.enter_async_context(
                await driver.launch(mode="temporary", proxy=config, ignore_urls=True)
            )
            ok, headers = await _probe(session.context, session.page, url, fields)
    except Exception as exc:
        if isinstance(exc, Error) and exc.code in {
            "instance_limit",
            "startup_limit",
            "route_unavailable",
        }:
            raise
        # Browser errors can contain the URL or authentication details.
        raise Error("proxy_check_failed", 502) from None
    if not ok:
        raise Error("proxy_check_failed", 502)
    result = {"ok": True, "elapsedMs": round((time.monotonic() - start) * 1000)}
    if check_exists is not None:
        details = _diagnostics(headers, check_exists) if fields else {}
        result.update(success=True, data=details)
    return result
