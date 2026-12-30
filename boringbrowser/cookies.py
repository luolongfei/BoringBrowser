# SPDX-License-Identifier: GPL-3.0-only
"""Validate a whole batch before calling Chromium. Never log cookie contents."""

import json
import re
from ipaddress import IPv6Address
from urllib.parse import urlsplit

from .settings import Error, check

MAX_COOKIES = 5000
_TOKEN = re.compile(r"[!#$%&'*+\-.^_~0-9A-Za-z|\x60]+")
# RFC 6265 cookie-octet. Browser JSON exports can contain more than headers.
_VALUE = re.compile(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]*")
_LABEL = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?")
_FIELDS = {
    "name",
    "value",
    "url",
    "domain",
    "path",
    "expires",
    "secure",
    "httpOnly",
    "sameSite",
    "partitionKey",
    "_crHasCrossSiteAncestor",
    "session",
    "sameParty",
}


def _require(condition):
    check(condition, "invalid_cookies")


def _text(value):
    _require(
        isinstance(value, str) and not re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", value)
    )
    return value


def _domain(value):
    name = _text(value)
    try:
        if name.startswith("[") and name.endswith("]") and "%" not in name:
            return f"[{IPv6Address(name[1:-1])}]"
        prefix = "." if name.startswith(".") else ""
        host = name.removeprefix(".").encode("idna").decode("ascii").lower()
    except ValueError:
        raise Error("invalid_cookies") from None
    _require(len(host) <= 253 and all(_LABEL.fullmatch(x) for x in host.split(".")))
    return prefix + host


def _url(value):
    raw = _text(value)
    _require("\\" not in raw and not any(c.isspace() for c in raw))
    try:
        parsed = urlsplit(raw)
        _require(
            parsed.scheme in ("http", "https")
            and parsed.hostname
            and not parsed.hostname.startswith(".")
            and parsed.username is None
            and parsed.port != 0
        )
        _domain(
            parsed.hostname if ":" not in parsed.hostname else f"[{parsed.hostname}]"
        )
    except ValueError:
        raise Error("invalid_cookies") from None
    return parsed


def _cookie(raw, hostname, formatting):
    _require(isinstance(raw, dict) and raw.keys() <= _FIELDS)
    item = raw.copy()
    name, value = _text(item.get("name")), _text(item.get("value"))
    _require(_TOKEN.fullmatch(name) and ";" not in value)
    _require(len((name + value).encode()) <= 4096)
    for key in (
        "secure",
        "httpOnly",
        "_crHasCrossSiteAncestor",
        "session",
        "sameParty",
    ):
        if key in item:
            _require(type(item[key]) is bool)
    if "expires" in item:
        expiry = item["expires"]
        _require(
            type(expiry) in (int, float)
            and (expiry == -1 or 0 <= expiry <= 253402300799)
        )
    _require(item.get("sameSite", "Lax") in ("Lax", "None", "Strict"))
    # Ignore informational fields in BitBrowser exports only if doing so does
    # not silently turn a session cookie into a persistent one, or weaken it.
    _require(not item.pop("sameParty", False))
    _require(not item.pop("session", False) or item.get("expires", -1) == -1)
    if "url" in item:
        _require("domain" not in item and "path" not in item)
        parsed = _url(item["url"])
        secure = parsed.scheme == "https"
        if name.startswith("__Host-"):
            _require(parsed.path.rpartition("/")[0] in ("", "/"))
        _require(secure or not item.get("secure"))
    else:
        item["domain"] = _domain(item.get("domain", hostname))
        if formatting:
            item.setdefault("path", "/")
        path = _text(item.get("path"))
        _require(
            path.startswith("/") and ";" not in path and len(path.encode()) <= 1024
        )
        secure = item.get("secure", False)
    if item.get("sameSite") == "None" or name.startswith(("__Host-", "__Secure-")):
        _require(secure)
    if name.startswith("__Host-"):
        _require(
            not item.get("domain", "").startswith(".") and item.get("path", "/") == "/"
        )
    if "partitionKey" in item:
        site = _url(item["partitionKey"])
        _require(
            secure and site.path in ("", "/") and not site.query and not site.fragment
        )
    else:
        _require("_crHasCrossSiteAncestor" not in item)
    return item


def validate_cookies(items, *, hostname=None, formatting=False):
    _require(isinstance(items, list) and len(items) <= MAX_COOKIES)
    return [_cookie(item, hostname, formatting) for item in items]


def format_cookies(cookie, hostname=None):
    """Convert a Cookie header, JSON record or JSON array without browser access."""
    if hostname is not None:
        hostname = _domain(hostname)
    if isinstance(cookie, str):
        raw = cookie.strip(" \t")
        if raw.startswith(("[", "{")):
            try:
                cookie = json.loads(raw)
            except (ValueError, RecursionError):
                raise Error("invalid_cookies") from None
        else:
            raw = re.sub(r"^Cookie:[ \t]*", "", raw, flags=re.I).removesuffix(";")
            _require(raw.count(";") < MAX_COOKIES)
            cookie = []
            for pair in raw.split(";"):
                name, delimiter, value = pair.strip(" \t").partition("=")
                _require(delimiter)
                inner = (
                    value[1:-1]
                    if len(value) >= 2 and value[0] == value[-1] == '"'
                    else value
                )
                _require(_VALUE.fullmatch(inner))
                cookie.append({"name": name, "value": value})
    if isinstance(cookie, dict):
        cookie = [cookie]
    return validate_cookies(cookie, hostname=hostname, formatting=True)
