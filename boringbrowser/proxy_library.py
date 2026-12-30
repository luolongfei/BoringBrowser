# SPDX-License-Identifier: GPL-3.0-only
"""Named, immutable proxy snapshots owned by the single administrator."""

from .settings import check, key_id, new_id, proxy_config


def record_view(record):
    route = record["proxy"]
    return {
        "id": record["id"],
        "name": record["name"],
        "server": route["server"],
        "authenticated": bool(route.get("username")),
    }


def lookup(records, ident):
    item = records.get(key_id(ident))
    check(item, "proxy_missing", 404)
    return item


def create_record(records, data, get_profile, *, previous=None):
    if previous is not None and data.keys() == {"name"}:
        data = {**data, "proxy": previous["proxy"]}
    check(data.keys() in ({"name", "proxy"}, {"name", "profileId", "revision"}))
    name = data["name"]
    check(
        isinstance(name, str) and name.isprintable() and 1 <= len(name.strip()) <= 80,
        "invalid_proxy_name",
    )
    name = name.strip()
    folded = name.casefold()
    check(
        not any(
            entry is not previous and entry["name"].casefold() == folded
            for entry in records.values()
        ),
        "proxy_name_taken",
        409,
    )
    check(previous is not None or len(records) < 1000, "proxy_library_full", 409)
    route = proxy_config(
        get_profile(data["profileId"])["proxy"]
        if "profileId" in data
        else data["proxy"]
    )
    check(route, "invalid_proxy")
    ident = new_id()
    check(ident not in records, "operation_failed", 502)
    return {"id": ident, "name": name, "proxy": route}


def update_record(records, data, get_profile):
    # Drafts refer to an immutable snapshot. Rotate its ID even for a rename,
    # retaining the display position and all other snapshots.
    check("id" in data)
    fields = data.copy()
    previous = lookup(records, fields.pop("id"))
    record = create_record(records, fields, get_profile, previous=previous)
    updated = dict(
        (record["id"], record) if item is previous else (ident, item)
        for ident, item in records.items()
    )
    return record, updated


def resolve(data, records, admin):
    # The environment receives its own copy. Removing a library entry never
    # rewrites existing profiles or changes the route of a running browser.
    if "proxyId" not in data:
        return data
    check(admin, "forbidden", 403)
    check("proxy" not in data, "invalid_proxy")
    fields = data.copy()
    route = lookup(records, fields.pop("proxyId"))["proxy"]
    fields["proxy"] = dict(route)
    return fields
