# SPDX-License-Identifier: GPL-3.0-only
"""BitBrowser wire types, applied only to records in the caller's scope."""

import json
import os
import re
from ipaddress import IPv6Address
from urllib.parse import urlsplit

from .browsing import MAX_IMAGE_KIB, merge_browsing
from .cookies import MAX_COOKIES
from .preferences import normalize_preferences
from .settings import Error, check, key_id, proxy_config, validate_start_url
from .startup import normalize_startup

_BROWSING_FIELDS = {
    "abortImage": "blockImages",
    "abortMedia": "limitAutoplay",
    "disableClipboard": "blockClipboardRead",
    "muteAudio": "muteAudio",
    "credentialsEnableService": "blockPasswordPrompt",
    "disableGpu": "disableGpu",
    "disableTranslatePopup": "blockTranslation",
    "disableNotifications": "blockNotifications",
    "memorySaver": "memorySaver",
}
_STARTUP_FIELDS = {
    "stopWhileNetError": "requireNetwork",
    "clearCookiesBeforeLaunch": "clearCookies",
    "clearHistoriesBeforeLaunch": "clearHistory",
}
_CACHE_FIELDS = {
    "all": "clearCacheFilesBeforeLaunch",
    "resources": "clearCacheWithoutExtensions",
}
_BROWSER_FIELDS = {
    "size",
    "openWidth",
    "openHeight",
    "doNotTrack",
    "position",
    "isIpCreateTimeZone",
    "timeZone",
    "isIpCreateLanguage",
    "languages",
    "ignoreHttpsErrors",
}
_CREDENTIAL_FIELDS = {"userName", "password", "faSecretKey", "otherCookie"}
# Static routes have no refresh or extraction channel. Clients often send a
# complete form even when all of those options are off.
_ROUTE_OFF = (
    "enableSocks5Udp",
    "isDynamicIpChangeIp",
    "isGlobalProxyInfo",
)
_ROUTE_EMPTY = {"refreshProxyUrl", "dynamicIpUrl", "country", "province", "city"}
_ROUTE_DEFAULTS = {
    *_ROUTE_OFF,
    *_ROUTE_EMPTY,
    "dynamicIpChannel",
    "duplicateCheck",
}
_WINDOW_OFF = (
    "stopWhileIpChange",
    "stopWhileCountryChange",
    "syncTabs",
    "syncCookies",
    "syncIndexedDb",
    "syncLocalStorage",
    "syncBookmarks",
    "syncAuthorization",
    "syncHistory",
    "syncExtensions",
    "syncSessions",
    "syncUserExtensions",
    "syncPaymentsAndAddress",
    "isValidUsername",
)
_OFF_FLAGS = dict.fromkeys(_WINDOW_OFF + _ROUTE_OFF, False)
_PROXY_FIELDS = {
    "host",
    "port",
    "proxyUserName",
    "proxyPassword",
    "ipCheckService",
    "isIpv6",
}
_PROXY_PATCH = {
    "id",
    "ids",
    "browserIds",
    "proxyMethod",
    "proxyType",
    *_PROXY_FIELDS,
    *_ROUTE_DEFAULTS,
}
_WINDOW_FIELDS = {
    *_PROXY_PATCH,
    *_WINDOW_OFF,
    "name",
    "remark",
    "groupId",
    "platform",
    "cookie",
    "url",
    "isSynOpen",
    "workbench",
    "abortImageMaxSize",
    "randomFingerprint",
    "browserFingerPrint",
    *_CREDENTIAL_FIELDS,
    *_BROWSING_FIELDS,
    *_STARTUP_FIELDS,
    *_CACHE_FIELDS.values(),
}
_WINDOW_QUERY = {
    "page",
    "pageSize",
    "ids",
    "groupId",
    "name",
    "remark",
    "seq",
    "minSeq",
    "maxSeq",
    "sort",
    "ownedByMe",
    "opened",
}


def window_assertion(data):
    """A validated request can confirm fixed local settings without a write."""
    return (
        "isSynOpen" in data
        or "duplicateCheck" in data
        or "ignoreHttpsErrors" in data.get("browserFingerPrint", {})
        or not data.keys().isdisjoint(_OFF_FLAGS)
    )


def _proxy_endpoint(proxy):
    address = urlsplit(proxy_config(proxy)["server"])
    host = address.hostname
    if ":" in host:
        try:
            host = IPv6Address(host)
        except ValueError:
            raise Error("invalid_proxy") from None
    return address.scheme, host, address.port


def merge_window_fields(profile, params, data):
    """Apply a BitBrowser patch to one profile, preserving unspecified settings."""
    result = {**profile, **params}
    # Detail and list omit credentials. Reuse only this profile's original
    # route, never copy its secrets into a new address or the shared patch.
    saved = profile.get("proxy")
    if (
        params.get("proxy")
        and saved
        and saved.get("username")
        and "proxyUserName" not in data
        and "proxyPassword" not in data
        and _proxy_endpoint(saved) == _proxy_endpoint(params["proxy"])
    ):
        result["proxy"] = saved.copy()
    # A URL can itself contain ",https://". Only the original array tells us
    # where its entries end, and each window in a batch can differ.
    if "urls" in params and data["url"] == ",".join(profile["urls"]):
        result["urls"] = profile["urls"]
    if "browsing" in params:
        result["browsing"] = merge_browsing(
            profile.get("browsing", {}), params["browsing"]
        )
    if "startup" in params:
        result["startup"] = {**profile.get("startup", {}), **params["startup"]}
    if params.get("startup", {}).get("cache") == "keep":
        old = profile.get("startup", {}).get("cache")
        if old in _CACHE_FIELDS and _CACHE_FIELDS[old] not in data:
            result["startup"]["cache"] = old
    return result


def _page_params(data, *, all_groups=False):
    page = data.get("page", 0)
    size = data.get("pageSize", 10)
    check(type(page) is int and page >= 0 and type(size) is int and size > 0)
    return page, 100 if all_groups else min(size, 100)


def _page(items, total, page, size):
    return {
        "list": items,
        "totalNum": total,
        "total": total,
        "page": page,
        "pageSize": size,
    }


def paginate(rows, data, *, all_groups=False):
    page, size = _page_params(data, all_groups=all_groups)
    return _page(rows[page * size : (page + 1) * size], len(rows), page, size)


def selected_ids(data, field="ids", *, limit=1000, allow_empty=False):
    values = data.get(field)
    check(isinstance(values, list) and len(values) <= limit and (values or allow_empty))
    return dict.fromkeys(key_id(value) for value in values)


def merge_tags(current, add, remove):
    """Keep imported tags in order and append only genuinely new labels."""
    kept = [tag for tag in current if tag not in remove]
    added = [tag for tag in add if tag not in kept]
    # A legacy profile above the editor limit can still shed labels.
    check(not added or len(kept) + len(added) <= 3, "invalid_tags")
    kept.extend(added)
    return kept


def group_view(groups, order, group):
    row = {"id": group, "groupName": groups[group]}
    if group in order:
        row["sortNum"] = order[group]
    return row


def ordered_groups(groups, order, allowed):
    rows = [group_view(groups, order, g) for g in groups if allowed(g)]
    if order:
        rows.sort(key=lambda row: row.get("sortNum", 0))
    return rows


def group_page(groups, order, allowed, data):
    all_groups = data.get("all", False)
    check(type(all_groups) is bool)
    return paginate(ordered_groups(groups, order, allowed), data, all_groups=all_groups)


def window_page(profiles, running, data, view, authorized):
    """Count authorized matches, keeping only the requested page in store order."""
    check(data.keys() <= _WINDOW_QUERY)
    page, size = _page_params(data)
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
    remark = data.get("remark")
    group = data.get("groupId")
    active = data.get("opened")

    def is_open(ident):
        session = running.get(ident)
        return bool(
            session
            and authorized(session.profile)
            and session.phase not in ("starting", "stopping", "stopped")
        )

    # The local store has a single owner. ownedByMe never widens key scope.
    def matches(rows):
        return (
            p
            for p in rows
            if authorized(p)
            and (not group or p["groupId"] == group)
            and (not name or name in p["name"].casefold())
            and (remark is None or p["remark"] == remark)
            and p["seq"] >= low
            and (high is None or p["seq"] <= high)
            and (active is None or is_open(p["id"]) == active)
        )

    # Profile order is unrelated to explicit ID order or launch order. Only
    # look up requested rows, filter by scope, then sort before slicing.
    keys = by_id if by_id is not None else running if active else None
    if keys is not None:
        selected = (p for key in keys if (p := profiles.get(key)) is not None)
        ordered = sorted(
            matches(selected), key=lambda row: row["seq"], reverse=sort == "desc"
        )
        start = page * size
        return _page(
            [view(p) for p in ordered[start : start + size]], len(ordered), page, size
        )

    profiles = profiles.values()
    # Store.put appends increasing sequence numbers. A reordered snapshot can
    # still be served correctly by sorting its authorized matches on demand.
    descending = sort == "desc"
    start = page * size
    stop = start + size
    items = []
    total = 0
    previous = None
    for p in matches(reversed(profiles) if descending else profiles):
        seq = p["seq"]
        if previous is not None and (
            seq >= previous if descending else seq <= previous
        ):
            ordered = sorted(
                matches(profiles), key=lambda row: row["seq"], reverse=descending
            )
            items = ordered[start:stop]
            total = len(ordered)
            break
        previous = seq
        if start <= total < stop:
            items.append(p)
        total += 1
    return _page([view(p) for p in items], total, page, size)


def window_fields(item):
    """Only consume the redacted profile representation, never raw credentials."""
    proxy = item["proxy"]
    address = urlsplit(proxy["server"]) if proxy else None
    browsing = item.get("browsing", {})
    startup = item.get("startup", {})
    platform = item.get("platform", "")
    opened = bool(
        item["instance"]
        and item["instance"]["state"] not in ("starting", "stopping", "stopped")
    )
    fields = {
        "platform": platform if _public_platform(platform) else "",
        "url": ",".join(item["urls"]),
        "isSynOpen": 0,
        "randomFingerprint": item["effectivePolicy"] == "random",
        # Single-admin profiles are never shared and deleted rows are removed.
        "belongToMe": True,
        "isShare": 0,
        "isDelete": 0,
        "isRemove": 0,
        "workbench": "localserver" if startup.get("showHome") else "disable",
        "abortImageMaxSize": browsing.get("imageLimitKiB", 0),
        **{key: browsing.get(name, False) for key, name in _BROWSING_FIELDS.items()},
        # A native read/write ban also prevents reads. Patching this adapter's
        # narrower switch must never lift a separately configured write ban.
        "disableClipboard": browsing.get("blockClipboard", False)
        or browsing.get("blockClipboardRead", False),
        **{key: startup.get(name, False) for key, name in _STARTUP_FIELDS.items()},
        **{key: startup.get("cache") == mode for mode, key in _CACHE_FIELDS.items()},
        "opened": opened,
        "status": int(opened),
        **_OFF_FLAGS,
        "duplicateCheck": 0,
        "proxyMethod": 2,
        "proxyType": address.scheme if address else "noproxy",
        "host": address.hostname if address else "",
        "port": address.port if address else 0,
        "isIpv6": bool(address and ":" in address.hostname),
    }
    options = {}
    if size := startup.get("windowSize"):
        options.update(openWidth=size[0], openHeight=size[1])
    if browsing.get("doNotTrack"):
        options["doNotTrack"] = "1"
    if browsing.get("blockLocation"):
        options["position"] = "2"
    if zone := item.get("timezoneId"):
        options.update(isIpCreateTimeZone=False, timeZone=zone)
    if locale := item.get("locale"):
        options.update(isIpCreateLanguage=False, languages=locale)
    if options:
        fields["browserFingerPrint"] = options
    return fields


def _public_platform(value):
    # A platform is a public label or site address, never login information.
    return isinstance(value, str) and not any(c in value for c in "@?#\\")


def check_agent_proxy(data):
    exists = data.get("checkExists", 0)
    check(
        data.keys() <= {"proxyType", "checkExists", *_PROXY_FIELDS}
        and type(exists) is int
        and exists in (0, 1),
        "invalid_proxy",
    )
    return bit_proxy(data)


def bit_proxy(data):
    t = data.get("proxyType", "noproxy")
    check(isinstance(data.get("ipCheckService", ""), str), "invalid_proxy")
    if "isIpv6" in data:
        flag = data["isIpv6"]
        check(type(flag) is bool or flag in ("true", "false"), "invalid_proxy")
        host = data.get("host", "")
        check(
            isinstance(host, str) and (flag in (True, "true")) == (":" in host),
            "invalid_proxy",
        )
    if t in ("noproxy", "direct"):
        port = data.get("port", 0)
        check(
            ((type(port) is int and port == 0) or port in ("0", ""))
            and all(
                data.get(key, "") == ""
                for key in ("host", "proxyUserName", "proxyPassword")
            ),
            "invalid_proxy",
        )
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


def _switches(data, fields):
    result = {}
    for key, name in fields.items():
        if key in data:
            check(type(data[key]) is bool)
            result[name] = data[key]
    return result


def _browser_options(options):
    """Accept explicit local choices, never infer region from the network."""
    check(
        isinstance(options, dict)
        and options.keys() <= _BROWSER_FIELDS
        and ("openWidth" in options) == ("openHeight" in options)
        and ("isIpCreateTimeZone" in options) == ("timeZone" in options)
        and options.get("isIpCreateTimeZone", False) is False
        and ("isIpCreateLanguage" in options) == ("languages" in options)
        and options.get("isIpCreateLanguage", False) is False
        and options.get("ignoreHttpsErrors", False) is False
        and options.get("doNotTrack", "0") in ("0", "1")
        and options.get("position", "0") in ("0", "2"),
        "unsupported_fingerprint_options",
        422,
    )
    return options


def _queued_cookies(raw, targets):
    from .bit_cookies import prepare_batch, unique_keys

    # Limit fan-out to one request's worth of data before copying entries to
    # distinct profiles. An empty JSON array intentionally clears the queue.
    check(
        isinstance(raw, str) and len(raw) * targets <= 1024**2,
        "invalid_cookies",
    )
    try:
        check(len(raw.encode()) * targets <= 1024**2, "invalid_cookies")
        records = json.loads(raw, object_pairs_hook=unique_keys)
    except (ValueError, RecursionError):
        raise Error("invalid_cookies") from None
    check(
        isinstance(records, list) and len(records) * targets <= MAX_COOKIES,
        "invalid_cookies",
    )
    return prepare_batch(records)


def bit_options(data, *, path=None, targets=1):
    check(data.get("proxyMethod", 2) in (2, "2"), "unsupported_proxy_method", 422)
    fields = _PROXY_PATCH if path == "/browser/proxy/update" else _WINDOW_FIELDS
    check(data.keys() <= fields, "unsupported_field", 422)
    check(
        all(data[name] is False for name in data.keys() & _OFF_FLAGS.keys())
        and all(data[name] == "" for name in data.keys() & _ROUTE_EMPTY)
        and data.get("dynamicIpChannel", "") in ("", "common")
        and type(data.get("duplicateCheck", 0)) is int
        and data.get("duplicateCheck", 0) == 0,
        "unsupported_field",
        422,
    )
    if "isSynOpen" in data:
        check(
            type(data["isSynOpen"]) is int and data["isSynOpen"] == 0,
            "unsupported_field",
            422,
        )
    p = {k: data[k] for k in ("name", "remark", "groupId", "platform") if k in data}
    creating = data.get("id") in ("", None) and not {"ids", "browserIds"} & data.keys()
    if creating:
        # Empty fields in a creation form request the usual local defaults.
        # Never infer a group move or a direct route on a sparse edit.
        for name in ("name", "groupId"):
            if p.get(name) == "":
                del p[name]
    if "platform" in p:
        check(_public_platform(p["platform"]), "invalid_platform")
    if data.get("cookie", "") != "":
        check(
            path not in ("/browser/remark/update", "/browser/group/update"),
            "unsupported_field",
        )
        p["startupCookies"] = _queued_cookies(data["cookie"], targets)
    if "url" in data:
        check(isinstance(data["url"], str))
        # The wire format separates URLs with commas. Preserve commas in paths.
        p["urls"] = [u for u in re.split(r",(?=\s*https?://)|\s+", data["url"]) if u]
    if "proxyType" in data or creating:
        p["proxy"] = bit_proxy(data)
    else:
        check(not _PROXY_FIELDS & data.keys(), "invalid_proxy")

    options = _browser_options(data.get("browserFingerPrint", {}))
    if "size" in options:
        # The preview may be saved as a fixed headless viewport. The normal
        # profile validator checks both dimensions before the batch commits.
        p["size"] = options["size"]
    if "timeZone" in options:
        zone = options["timeZone"]
        check(zone, "invalid_timezone")
        p["timezoneId"] = normalize_preferences({"timezoneId": zone})["timezoneId"]
    if "languages" in options:
        p["locale"] = normalize_preferences({"locale": options["languages"]})["locale"]
    browsing = _switches(data, _BROWSING_FIELDS)
    if "doNotTrack" in options:
        browsing["doNotTrack"] = options["doNotTrack"] == "1"
    if "position" in options:
        browsing["blockLocation"] = options["position"] == "2"
    if "abortImageMaxSize" in data:
        size = data["abortImageMaxSize"]
        check(
            type(size) in (int, float)
            and 0 <= size <= MAX_IMAGE_KIB
            and size == int(size)
        )
        browsing["imageLimitKiB"] = int(size)
    if browsing:
        p["browsing"] = browsing

    startup = _switches(data, _STARTUP_FIELDS)
    if "openWidth" in options:
        size = [options["openWidth"], options["openHeight"]]
        startup.update(normalize_startup({"windowSize": size}))
    if "workbench" in data:
        check(data["workbench"] in ("localserver", "disable"), "invalid_startup")
        startup["showHome"] = data["workbench"] == "localserver"
    cache = _switches(data, {key: mode for mode, key in _CACHE_FIELDS.items()})
    if cache:
        check(sum(cache.values()) <= 1, "invalid_startup")
        startup["cache"] = next((mode for mode, on in cache.items() if on), "keep")
    if startup:
        p["startup"] = startup

    if "randomFingerprint" in data:
        check(type(data["randomFingerprint"]) is bool)
        p["policy"] = "random" if data["randomFingerprint"] else "fixed"
    check(
        all(data.get(key, "") == "" for key in _CREDENTIAL_FIELDS),
        "unsupported_credential_fields",
        422,
    )
    return p


def open_options(data):
    check(
        data.keys()
        <= {
            "id",
            "args",
            "queue",
            "ignoreDefaultUrls",
            "newPageUrl",
            "requireAttachment",
        },
        "unsupported_field",
        422,
    )
    args = data.get("args", [])
    check(isinstance(args, list) and type(data.get("requireAttachment", False)) is bool)
    overrides = {
        "--mute-audio": "muteAudio",
        "--disable-notifications": "blockNotifications",
        "--disable-gpu": "disableGpu",
    }
    check(
        all(
            isinstance(a, str)
            and (a in ("--incognito", "--headless", "--headless=new") or a in overrides)
            for a in args
        ),
        "unsupported_launch_argument",
        422,
    )
    ignore = data.get("ignoreDefaultUrls", False)
    check(type(ignore) is bool and type(data.get("queue", False)) is bool)
    options = {"ignore_urls": ignore}
    if flags := {option: True for arg, option in overrides.items() if arg in args}:
        options["browsing"] = flags
    if "--incognito" in args:
        options["mode"] = "temporary"
    url = data.get("newPageUrl", "")
    check(isinstance(url, str), "invalid_url")
    if url:
        check(ignore, "invalid_url")
        validate_start_url(url)
        options["start_url"] = url
    return options


def is_alive(session):
    browser = getattr(session, "browser", None)
    pid = getattr(session, "pid", None)
    if not browser or not browser.is_connected() or type(pid) is not int or pid <= 0:
        return False
    if (birth := getattr(session, "_pid_start", None)) is not None:
        from .resources import process_start

        # A successful zero-signal probe could belong to a reused PID.
        return process_start(pid) == birth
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
