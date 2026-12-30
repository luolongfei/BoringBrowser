# SPDX-License-Identifier: GPL-3.0-only
"""BitBrowser wire types, applied only to records in the caller's scope."""

import os
import re
from urllib.parse import urlsplit

from .settings import Error, check, key_id, validate_profile


def paginate(rows, data, *, all_groups=False):
    page = data.get("page", 0)
    size = data.get("pageSize", 10)
    check(type(page) is int and page >= 0 and type(size) is int and size > 0)
    size = 100 if all_groups else min(size, 100)
    return dict(
        list=rows[page * size : (page + 1) * size],
        totalNum=len(rows),
        total=len(rows),
        page=page,
        pageSize=size,
    )


def selected_ids(data, field="ids", *, limit=1000, allow_empty=False):
    values = data.get(field)
    check(isinstance(values, list) and len(values) <= limit and (values or allow_empty))
    return dict.fromkeys(key_id(value) for value in values)


def group_view(groups, order, group):
    row = {"id": group, "groupName": groups[group]}
    if group in order:
        row["sortNum"] = order[group]
    return row


def group_page(groups, order, allowed, data):
    all_groups = data.get("all", False)
    check(type(all_groups) is bool)
    rows = [group_view(groups, order, g) for g in groups if allowed(g)]
    rows.sort(key=lambda row: row.get("sortNum", 0))
    return paginate(rows, data, all_groups=all_groups)


def window_page(profiles, opened, data, view):
    """Count and page profile references before building any public response."""
    sort = data.get("sort", "asc")
    check(sort in ("asc", "desc"))
    for field in ("ownedByMe", "opened"):
        check(field not in data or type(data[field]) is bool)
    for field in ("groupId", "name", "remark"):
        check(field not in data or isinstance(data[field], str))
    for field in ("seq", "minSeq", "maxSeq"):
        check(field not in data or (type(data[field]) is int and data[field] >= 0))
    check("seq" not in data or not ({"minSeq", "maxSeq"} & data.keys()))
    low = data.get("seq", data.get("minSeq", 0))
    high = data.get("seq", data.get("maxSeq"))
    check(high is None or high >= low)
    by_id = selected_ids(data, allow_empty=True) if "ids" in data else None
    name = data.get("name", "").casefold()
    # The local store has a single owner. ownedByMe never widens key scope.
    rows = [
        p
        for p in profiles
        if (by_id is None or p["id"] in by_id)
        and (not data.get("groupId") or p["groupId"] == data["groupId"])
        and (not name or name in p["name"].casefold())
        and (not data.get("remark") or p["remark"] == data["remark"])
        and p["seq"] >= low
        and (high is None or p["seq"] <= high)
        and ("opened" not in data or (p["id"] in opened) == data["opened"])
    ]
    rows.sort(key=lambda p: p["seq"], reverse=sort == "desc")
    page = paginate(rows, data)
    page["list"] = [view(p) for p in page["list"]]
    return page


def window_fields(item):
    """Only consume the redacted profile representation, never raw credentials."""
    proxy = item["proxy"]
    address = urlsplit(proxy["server"]) if proxy else None
    return {
        "url": ",".join(item["urls"]),
        "opened": bool(
            item["instance"]
            and item["instance"]["state"] not in ("starting", "stopping")
        ),
        "proxyMethod": 2,
        "proxyType": address.scheme if address else "noproxy",
        "host": address.hostname if address else "",
        "port": address.port if address else 0,
        "isIpv6": bool(address and ":" in address.hostname),
    }


def bit_proxy(data):
    t = data.get("proxyType", "noproxy")
    if t in ("noproxy", "direct"):
        return None
    host = data.get("host")
    port = data.get("port")
    check(
        t in ("http", "https", "socks5")
        and isinstance(host, str)
        and not any(c in host for c in "/?#@\\")
        and (
            type(port) is int
            or (isinstance(port, str) and port.isascii() and port.isdecimal())
        ),
        "invalid_proxy",
    )
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return {
        "server": f"{t}://{host}:{port}",
        "username": data.get("proxyUserName", ""),
        "password": data.get("proxyPassword", ""),
    }


def bit_options(data):
    p = {k: data[k] for k in ("name", "remark", "groupId") if k in data}
    if "url" in data:
        check(isinstance(data["url"], str))
        # The wire format separates URLs with commas. Preserve commas in paths.
        p["urls"] = [u for u in re.split(r",(?=\s*https?://)|\s+", data["url"]) if u]
    check(data.get("proxyMethod", 2) in (2, "2"), "unsupported_proxy_method", 422)
    if "proxyType" in data:
        p["proxy"] = bit_proxy(data)
    if "randomFingerprint" in data:
        check(type(data["randomFingerprint"]) is bool)
        p["policy"] = "random" if data["randomFingerprint"] else "fixed"
    check(not data.get("browserFingerPrint"), "unsupported_fingerprint_options", 422)
    check(
        not any(
            data.get(k)
            for k in ("userName", "password", "faSecretKey", "cookie", "otherCookie")
        ),
        "unsupported_credential_fields",
        422,
    )
    return p


def open_options(profile, data):
    args = data.get("args", [])
    check(isinstance(args, list))
    check(
        all(a in ("--incognito", "--headless", "--headless=new") for a in args),
        "unsupported_launch_argument",
        422,
    )
    ignore = data.get("ignoreDefaultUrls", False)
    check(type(ignore) is bool and type(data.get("queue", False)) is bool)
    options = {"ignore_urls": ignore}
    if "--incognito" in args:
        options["mode"] = "temporary"
    url = data.get("newPageUrl", "")
    check(isinstance(url, str), "invalid_url")
    if url:
        check(
            ignore
            and "\\" not in url
            and not any(c.isspace() or ord(c) < 32 for c in url),
            "invalid_url",
        )
        validate_profile({**profile, "urls": [url]})
        try:
            check(urlsplit(url).port != 0, "invalid_url")
        except ValueError:
            raise Error("invalid_url") from None
        options["start_url"] = url
    return options


def is_alive(session):
    browser = getattr(session, "browser", None)
    pid = getattr(session, "pid", None)
    if not browser or not browser.is_connected() or type(pid) is not int or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # A restricted runtime can deny the probe even for a live process.
        pass
    return True


LOG_FIELDS = (
    "log_key",
    "log_value",
    "log_name",
    "log_type",
    "log_desc",
    "log_remark",
    "log_extra_info",
    "log_result",
)


def log_page(entries, data):
    key = data.get("search_key", "")
    value = data.get("search_value", "")
    order = data.get("order_by", "desc")
    check(order in ("asc", "desc"))
    check(isinstance(value, str) and (key in LOG_FIELDS or (key == "" and not value)))
    if key and value:
        needle = value.casefold()
        entries = [row for row in entries if needle in str(row.get(key, "")).casefold()]
    entries.sort(key=lambda row: row["id"], reverse=order == "desc")
    if "page_size" in data:
        data = {**data, "pageSize": data["page_size"]}
    page = paginate(entries, data)
    return {**page, "page_size": page["pageSize"]}
