# SPDX-License-Identifier: GPL-3.0-only
"""Validate the names an operator reviewed before writing profile IDs."""

import re
from collections import Counter
from unicodedata import normalize

from .settings import check, key_id


def catalog_revision(db, revision):
    values = [db["groups"], db["tags"]]
    if db.get("groupSort"):
        values.append(db["groupSort"])
    return revision(values)


def label_key(name):
    return normalize("NFC", name.strip()).lower()


def validate_tag(entry, tags):
    ident = entry["id"]
    name = entry.get("tagName")
    color = entry.get("tagColor")
    check(len(tags) < 20 or ident in tags, "tag_limit")
    check(
        isinstance(name, str)
        and 0 < len(name.strip()) <= 50
        and name.strip().isprintable(),
        "invalid_tag_name",
    )
    check(
        isinstance(color, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", color),
        "invalid_tag_color",
    )
    # Keep color-only changes possible for older catalogs with duplicate names.
    if tags.get(ident, {}).get("tagName") != name:
        key = label_key(name)
        check(
            all(
                i == ident or label_key(tag["tagName"]) != key
                for i, tag in tags.items()
            ),
            "tag_name_taken",
            409,
        )
        entry["tagName"] = name.strip()


def tag_command(data, db, revision):
    op = data.get("op")
    check(op in ("create", "update", "delete"))
    fields = {"op", "catalogRevision"}
    if op != "create":
        fields.add("id")
        key_id(data.get("id"))
    if op != "delete":
        fields.update(("tagName", "tagColor"))
    check(data.keys() == fields)
    check(
        data["catalogRevision"] == catalog_revision(db, revision),
        "profile_changed",
        409,
    )
    return "/browserTag/" + op, {k: data[k] for k in fields - {"op", "catalogRevision"}}


def tag_list(db, revision):
    # Count a profile once even if its imported labels contain duplicate IDs.
    used = dict.fromkeys(db["tags"], 0)
    if used:
        for profile in db["profiles"].values():
            for tag in set(profile["tags"]):
                if tag in used:
                    used[tag] += 1
    return {
        "catalogRevision": catalog_revision(db, revision),
        "tags": [{**tag, "used": used[k]} for k, tag in db["tags"].items()],
    }


def reviewed_fields(data, db, admin, profile=None):
    """Check only the chosen labels. Unrelated catalog edits never block a save."""
    if "selectedCatalog" not in data:
        return data
    check(admin, "forbidden", 403)
    previous = profile or {}
    group = key_id(data.get("groupId", previous.get("groupId", "default")))
    old_tags = previous.get("tags", [])
    tags = data.get("tags", old_tags)
    check(
        isinstance(tags, list)
        and len(tags) <= 50
        and all(isinstance(tag, str) and 0 < len(tag) < 80 for tag in tags),
        "invalid_tags",
    )
    if len(tags) > 3 or len(tags) != len(set(tags)):
        # An imported list can exceed today's limits. Permit keeping or
        # removing entries, without ever increasing their multiplicity.
        check(Counter(tags) <= Counter(old_tags), "invalid_tags")
    # A missing tag may be retained by its original profile, never attached anew.
    check(
        group in db["groups"] and all(k in db["tags"] or k in old_tags for k in tags),
        "profile_changed",
        409,
    )
    expected = {
        "group": {"id": group, "groupName": db["groups"][group]},
        "tags": [
            {"id": k, "tagName": db["tags"].get(k, {}).get("tagName")} for k in tags
        ],
    }
    check(data["selectedCatalog"] == expected, "profile_changed", 409)
    return {k: v for k, v in data.items() if k != "selectedCatalog"}
