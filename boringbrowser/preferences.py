# SPDX-License-Identifier: GPL-3.0-only
"""Explicit regional and accessibility settings for standard browser contexts."""

import re
from functools import cache
from types import MappingProxyType
from zoneinfo import available_timezones

PREFERENCE_DEFAULTS = MappingProxyType(
    {
        "locale": "",
        "timezoneId": "",
        "colorScheme": "system",
        "reducedMotion": "system",
    }
)

# Limit locale input to language, optional script and optional region.
_LOCALE = re.compile(r"([A-Za-z]{2,3})(?:-([A-Za-z]{4}))?(?:-([A-Za-z]{2}|[0-9]{3}))?")


@cache
def _timezones():
    # Do not scan the timezone database for the default environment. Matching
    # exact keys also gives consistent results on case-insensitive filesystems.
    # Some Linux tzdata packages expose host-specific files as time zones.
    return available_timezones() - {"localtime", "posixrules", "Factory"}


def normalize_preferences(profile, overrides=None):
    """Resolve a sparse launch override without modifying the saved profile."""
    # Settings validates profiles through this module and owns the shared error.
    from .settings import check

    check(isinstance(profile, dict), "invalid_preferences")
    values = {k: profile.get(k, v) for k, v in PREFERENCE_DEFAULTS.items()}
    if overrides is not None:
        check(
            isinstance(overrides, dict)
            and overrides.keys() <= PREFERENCE_DEFAULTS.keys(),
            "invalid_preferences",
        )
        values.update(overrides)

    tag = values["locale"]
    if tag != "":
        match = _LOCALE.fullmatch(tag) if isinstance(tag, str) else None
        check(match, "invalid_locale")
        language, script, region = match.groups("")
        values["locale"] = "-".join(
            part for part in (language.lower(), script.title(), region.upper()) if part
        )
    zone = values["timezoneId"]
    check(
        isinstance(zone, str)
        and (not zone or (len(zone) <= 128 and zone in _timezones())),
        "invalid_timezone",
    )
    check(values["colorScheme"] in ("system", "light", "dark"), "invalid_color_scheme")
    check(
        values["reducedMotion"] in ("system", "reduce", "no-preference"),
        "invalid_reduced_motion",
    )
    return values


def context_options(profile, overrides=None):
    """Return Playwright kwargs for both persistent and additional contexts."""
    values = normalize_preferences(profile, overrides)
    # Omitting these media preferences would impose Playwright's light and
    # no-preference defaults. The Python binding uses "null" for OS settings.
    options = {
        "color_scheme": "null"
        if values["colorScheme"] == "system"
        else values["colorScheme"],
        "reduced_motion": "null"
        if values["reducedMotion"] == "system"
        else values["reducedMotion"],
    }
    if values["locale"]:
        options["locale"] = values["locale"]
    if values["timezoneId"]:
        options["timezone_id"] = values["timezoneId"]
    return options
