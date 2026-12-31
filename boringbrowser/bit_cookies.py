# SPDX-License-Identifier: GPL-3.0-only
"""Map Cookie JSON at the BitBrowser boundary. Never read an inactive profile."""

import json

from .control import cookies
from .cookies import MAX_COOKIES, format_cookies, validate_cookies
from .settings import Error, check

_SAME_SITE = {
    "lax": "Lax",
    "strict": "Strict",
    "none": "None",
    "no_restriction": "None",
}


def _field(ok):
    check(ok, "invalid_cookies")


def unique_keys(items):
    result = dict(items)
    _field(len(result) == len(items))
    return result


def _normalize(record):
    _field(isinstance(record, dict))
    item = record.copy()
    if "expirationDate" in item:
        _field("expires" not in item)
        item["expires"] = item.pop("expirationDate")
    if "sameSite" in item:
        value = item.pop("sameSite")
        _field(isinstance(value, str))
        if value.lower() != "unspecified":
            _field(value.lower() in _SAME_SITE)
            item["sameSite"] = _SAME_SITE[value.lower()]
    if "hostOnly" in item:
        flag = item.pop("hostOnly")
        # Never widen a Cookie to include subdomains to satisfy a flag.
        _field(type(flag) is bool and isinstance(item.get("domain"), str))
        _field(flag != item["domain"].startswith("."))
    if "storeId" in item:
        # An exported store ID is not a selector or permission to switch context.
        _field(item.pop("storeId") == "0")
    if isinstance(key := item.get("partitionKey"), dict):
        _field(
            "topLevelSite" in key
            and key.keys() <= {"topLevelSite", "hasCrossSiteAncestor"}
            and "_crHasCrossSiteAncestor" not in item
        )
        item["partitionKey"] = key["topLevelSite"]
        if "hasCrossSiteAncestor" in key:
            item["_crHasCrossSiteAncestor"] = key["hasCrossSiteAncestor"]
    return item


def prepare_batch(records):
    _field(isinstance(records, list) and len(records) <= MAX_COOKIES)
    return validate_cookies([_normalize(row) for row in records], formatting=True)


def format_batch(data):
    check("cookie" in data and data.keys() <= {"cookie", "hostname"})
    value = data["cookie"]
    if isinstance(value, str) and value.lstrip().startswith(("[", "{")):
        try:
            value = json.loads(value, object_pairs_hook=unique_keys)
        except (ValueError, RecursionError):
            raise Error("invalid_cookies") from None
        _field(isinstance(value, (dict, list)))
    if isinstance(value, dict):
        value = [value]
    if isinstance(value, list):
        _field(len(value) <= MAX_COOKIES)
        value = [_normalize(row) for row in value]
    return format_cookies(value, data.get("hostname"))


async def dispatch_cookies(driver, action, data, get, target):
    if action == "format":
        return format_batch(data)
    check(action in ("get", "set", "clear"), "unknown_action", 404)
    check(len(data.keys() & {"id", "browserId"}) == 1)
    fields = {"id", "browserId", "instanceId", "context"}
    if action == "set":
        fields.add("cookies")
    elif action == "clear":
        fields.add("saveSynced")
    check(data.keys() <= fields)
    profile = get(data.get("browserId", data.get("id")))
    if action == "clear":
        synced = data.get("saveSynced", True)
        check(type(synced) is bool)
        if profile["id"] not in driver.running:
            # An instance- or context-bound request must never fall back to
            # clearing a different database after its target has exited.
            check(
                "instanceId" not in data
                and data.get("context", "default") == "default",
                "not_running",
                409,
            )
            from .profile_files import finish_change, stage_cookies

            batch = stage_cookies(driver, profile["id"], save_synced=synced)
            del profile
            await finish_change(batch)
            return {}
    session = target(profile)
    result = await cookies(session, action, data, validate=prepare_batch)
    if action == "get":
        # Playwright's cookies are already scoped by browser context.
        return [
            {
                **record,
                "session": record.get("expires", -1) == -1,
                "sameParty": record.get("sameParty", False),
            }
            for record in result
        ]
    return result
