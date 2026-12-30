# SPDX-License-Identifier: GPL-3.0-only
"""Standard locale, timezone and CSS media preferences on synthetic pages."""

import os

import pytest
from playwright.async_api import async_playwright

from boringbrowser import Error
from boringbrowser.preferences import (
    PREFERENCE_DEFAULTS,
    context_options,
    normalize_preferences,
)
from boringbrowser.settings import Store, public, validate_profile

SAVED = {
    "locale": "zh-Hant-TW",
    "timezoneId": "Asia/Shanghai",
    "colorScheme": "dark",
    "reducedMotion": "reduce",
}


def test_read_old_profile_without_rewriting_snapshot(tmp_path):
    store = Store(tmp_path)
    original = store.put({"name": "old"})
    for key, value in PREFERENCE_DEFAULTS.items():
        assert original.pop(key) == value
    store.save()
    before = store.file.read_bytes()

    reopened = Store(tmp_path)
    profile = reopened.data["profiles"][original["id"]]
    assert public(profile).items() >= PREFERENCE_DEFAULTS.items()
    assert reopened.file.read_bytes() == before
    assert context_options(profile) == {
        "color_scheme": "null",
        "reduced_motion": "null",
    }
    reopened.put({"locale": "zh-hant-tw"}, profile)
    current = Store(tmp_path).data["profiles"][original["id"]]
    assert current["locale"] == "zh-Hant-TW"
    assert current["name"] == "old"


def test_sparse_preference_overrides_and_reset(tmp_path):
    store = Store(tmp_path)
    saved = store.put(SAVED)
    raw = store.file.read_bytes()
    overrides = {"locale": "eS-419", "colorScheme": "light"}
    assert normalize_preferences(saved, overrides) == {
        **SAVED,
        "locale": "es-419",
        "colorScheme": "light",
    }
    assert context_options(saved, {"timezoneId": "", "reducedMotion": "system"}) == {
        "locale": "zh-Hant-TW",
        "color_scheme": "dark",
        "reduced_motion": "null",
    }
    assert context_options(saved, dict(PREFERENCE_DEFAULTS)) == context_options({})
    assert overrides == {"locale": "eS-419", "colorScheme": "light"}
    assert normalize_preferences(saved) == SAVED
    assert store.file.read_bytes() == raw


@pytest.mark.parametrize(
    "tag,expected",
    [
        ("fr", "fr"),
        ("EN-us", "en-US"),
        ("sr-latn", "sr-Latn"),
        ("zh-hans-Cn", "zh-Hans-CN"),
    ],
)
def test_locale_casing(tag, expected):
    assert context_options({"locale": tag})["locale"] == expected


@pytest.mark.parametrize(
    "field,value,code",
    [
        ("locale", None, "invalid_locale"),
        ("locale", "en_US", "invalid_locale"),
        ("locale", "en-US\r\ninvalid", "invalid_locale"),
        ("locale", "z", "invalid_locale"),
        ("timezoneId", 4, "invalid_timezone"),
        ("timezoneId", "../UTC", "invalid_timezone"),
        ("timezoneId", "Unknown/Zone", "invalid_timezone"),
        ("timezoneId", "asia/shanghai", "invalid_timezone"),
        ("timezoneId", "localtime", "invalid_timezone"),
        ("colorScheme", False, "invalid_color_scheme"),
        ("colorScheme", "null", "invalid_color_scheme"),
        ("reducedMotion", "dark", "invalid_reduced_motion"),
        ("reducedMotion", [], "invalid_reduced_motion"),
    ],
)
def test_saved_and_one_off_values_share_validation(field, value, code):
    with pytest.raises(Error, match=code):
        validate_profile({"id": "demo", "seq": 1, field: value})
    with pytest.raises(Error, match=code):
        context_options(SAVED, {field: value})


def test_host_timezone_files_are_never_profile_options(monkeypatch):
    from boringbrowser import preferences

    host = {"localtime", "posixrules", "Factory"}
    monkeypatch.setattr(preferences, "available_timezones", lambda: host | {"UTC"})
    preferences._timezones.cache_clear()
    try:
        assert preferences._timezones() == {"UTC"}
    finally:
        preferences._timezones.cache_clear()


def test_only_preference_options_reach_playwright():
    assert context_options({"server": "do-not-expose", "locale": "de-DE"}) == {
        "locale": "de-DE",
        "color_scheme": "null",
        "reduced_motion": "null",
    }
    for bad in ([], {"proxy": None}, {"id": "another"}, {"locale": "en", "args": []}):
        with pytest.raises(Error, match="invalid_preferences"):
            normalize_preferences(SAVED, bad)
    with pytest.raises(Error, match="unsupported_field"):
        validate_profile({"id": "demo", "seq": 1, "colour_scheme": "dark"})


async def test_real_context_options_are_isolated(tmp_path):
    async with async_playwright() as pw:
        primary = await pw.chromium.launch_persistent_context(
            str(tmp_path / "profile"),
            chromium_sandbox=True,
            executable_path=os.environ.get("BB_CHROME") or None,
            **context_options(SAVED),
        )
        try:
            other = await primary.browser.new_context(
                **context_options(
                    SAVED,
                    {
                        "locale": "en-us",
                        "timezoneId": "UTC",
                        "colorScheme": "light",
                        "reducedMotion": "no-preference",
                    },
                )
            )
            read = """() => [
                navigator.language,
                Intl.DateTimeFormat().resolvedOptions().timeZone,
                matchMedia('(prefers-color-scheme: dark)').matches,
                matchMedia('(prefers-reduced-motion: reduce)').matches
            ]"""
            first = await primary.new_page()
            expected = ["zh-Hant-TW", "Asia/Shanghai", True, True]
            assert await first.evaluate(read) == expected
            second = await other.new_page()
            assert await second.evaluate(read) == ["en-US", "UTC", False, False]
            await other.close()
            assert await first.evaluate(read) == expected
        finally:
            await primary.close()


@pytest.mark.parametrize(
    "value",
    [
        "posix/UTC",
        "right/UTC",
        "posixrules",
        "Factory",
        "localtime",
        "Asia//Shanghai",
        "/UTC",
        "UTC\x00",
        "UTC/",
        ".",
        "Asia/..",
        ".hidden",
    ],
)
def test_disallow_non_region_timezone_keys(value):
    with pytest.raises(Error, match="invalid_timezone"):
        normalize_preferences({"timezoneId": value})


def test_single_timezone_lookup_avoids_full_enumeration(monkeypatch):
    from pathlib import Path

    from boringbrowser import preferences

    if not any((Path(root) / "UTC").is_file() for root in preferences.zoneinfo.TZPATH):
        pytest.skip("tzdata supplies the only available time zones")

    def unexpected():
        pytest.fail("Lookup enumerated every zone file")

    preferences._valid_timezone.cache_clear()
    monkeypatch.setattr(preferences, "_timezones", unexpected)
    assert normalize_preferences({"timezoneId": "UTC"})["timezoneId"] == "UTC"
    with pytest.raises(Error, match="invalid_timezone"):
        normalize_preferences({"timezoneId": "BB/InvalidZone"})
