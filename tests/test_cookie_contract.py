# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic .test cookies only. No network requests or existing profiles."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from boringbrowser import Driver, Error
from boringbrowser.api import API
from boringbrowser.control import cookies
from boringbrowser.cookies import format_cookies, validate_cookies
from boringbrowser.server import unix_app

BASE = {"name": "sample", "value": "demo", "domain": "test.example", "path": "/"}


def test_header_and_json_round_trip_without_mutation():
    expected = [
        {"name": "lang", "value": "en", "domain": ".example.test", "path": "/"},
        {"name": "x", "value": "a=b==", "domain": ".example.test", "path": "/"},
        {"name": "empty", "value": "", "domain": ".example.test", "path": "/"},
    ]
    assert (
        format_cookies("Cookie: lang=en; x=a=b==; empty=;", ".Example.TEST") == expected
    )
    assert format_cookies(json.dumps(expected)) == expected
    assert format_cookies(json.dumps(expected[0])) == expected[:1]
    assert format_cookies(expected) == expected
    record = {
        "name": "a",
        "value": "b",
        "domain": "Example.TEST",
        "session": True,
        "sameParty": False,
    }
    result = format_cookies(record, "fallback.test")
    assert result == [
        {"name": "a", "value": "b", "domain": "example.test", "path": "/"}
    ]
    assert record["domain"] == "Example.TEST" and "path" not in record
    assert result[0] is not record


@pytest.mark.parametrize(
    "bad",
    [
        "missing",
        "=value",
        "x\n=x",
        "a=b;\rx=y",
        "name=value; flag",
        'name="unclosed',
        "name=bad value",
        "x=y;;a=b",
        "Set-Cookie: sample=demo",
        "[bad json",
        '{"key": 1}',
        None,
        0,
    ],
)
def test_reject_malformed_header_or_json(bad):
    with pytest.raises(Error, match="^invalid_cookies$"):
        format_cookies(bad, "example.test")


@pytest.mark.parametrize(
    "invalid",
    [
        {"url": "https://example.test/"},
        {"name": "x y"},
        {"value": "s;flag"},
        {"value": "\ud800"},
        {"value": "x" * 4097},
        {"path": "relative"},
        {"path": "/a\nb"},
        {"domain": "bad..test"},
        {"domain": "example.test:8080"},
        {"domain": "."},
        {"domain": "../data"},
        {"expires": True},
        {"expires": -2},
        {"expires": float("nan")},
        {"expires": 10**80},
        {"sameSite": "unknown"},
        {"sameSite": "None"},
        {"secure": 1},
        {"httpOnly": "true"},
        {"sameParty": True},
        {"expires": 2000000000, "session": True},
        {"partitionKey": "https://top.test"},
        {"partitionKey": "file:///etc", "secure": True},
        {"_crHasCrossSiteAncestor": False},
        {"name": "__Host-sample", "domain": ".example.test", "secure": True},
        {"name": "__Secure-sample"},
        {"unrecognized": "ignore-me"},
    ],
)
def test_reject_invalid_scope_types_and_attributes(invalid):
    with pytest.raises(Error, match="^invalid_cookies$"):
        validate_cookies([{**BASE, **invalid}])


@pytest.mark.parametrize(
    "url",
    [
        "about:blank",
        "file:///tmp/x",
        "https://a.test:98765",
        "https://user@example.test/",
        "http://",
        "https://bad host.test",
    ],
)
def test_reject_unusable_cookie_url(url):
    with pytest.raises(Error, match="^invalid_cookies$"):
        format_cookies({"name": "x", "value": "sample", "url": url})


def test_explicit_scope_required():
    assert validate_cookies([]) == []
    with pytest.raises(Error, match="invalid_cookies"):
        format_cookies("a=b;" * 5001, "example.test")
    assert format_cookies('x="quoted"', "example.test")[0]["value"] == '"quoted"'
    assert (
        format_cookies({"name": "x", "value": "y", "url": "https://example.test/"})[0][
            "url"
        ]
        == "https://example.test/"
    )
    with pytest.raises(Error, match="invalid_cookies"):
        format_cookies("foo=demo")
    with pytest.raises(Error, match="invalid_cookies"):
        validate_cookies([BASE] * 5001)
    with pytest.raises(Error, match="invalid_cookies"):
        validate_cookies([{"name": "x", "value": "demo", "domain": "example.test"}])


async def test_bad_input_never_reaches_chromium():
    context = AsyncMock()
    session = SimpleNamespace(contexts={"default": context})
    with pytest.raises(Error) as invalid:
        await cookies(
            session, "set", {"cookies": [BASE, {**BASE, "value": "redacted\ntext"}]}
        )
    assert invalid.value.code == "invalid_cookies" and "redacted" not in str(
        invalid.value
    )
    context.add_cookies.assert_not_called()
    for ident in ("missing", [], None):
        with pytest.raises(Error, match="context_not_found"):
            await cookies(session, "clear", {"context": ident})
    context.clear_cookies.assert_not_called()


async def test_isolated_export_and_restore(tmp_path):
    async with Driver(tmp_path) as driver, await driver.launch() as session:
        extra = await session.new_context()
        ident = next(k for k, v in session.contexts.items() if v is extra)
        items = [
            {
                "name": "example",
                "value": "one",
                "url": "https://example.test/",
                "httpOnly": True,
            },
            {
                **BASE,
                "name": "chip",
                "secure": True,
                "sameSite": "None",
                "partitionKey": "https://top.test",
            },
        ]
        assert await cookies(session, "set", {"context": ident, "cookies": items}) == {}
        assert await cookies(session, "get", {}) == []
        data = await cookies(session, "get", {"context": ident})
        assert {c["name"] for c in data} == {"example", "chip"}
        restored = format_cookies(json.dumps(data))
        await cookies(session, "set", {"cookies": restored})
        await cookies(session, "clear", {"context": ident})
        assert await cookies(session, "get", {"context": ident}) == []
        export = await cookies(session, "get", {})
        assert sorted(export, key=lambda c: c["name"]) == sorted(
            data, key=lambda c: c["name"]
        )
        await extra.close()


async def test_format_needs_authorization_but_no_profile(tmp_path):
    driver = Driver(tmp_path)
    endpoint = "/browser/cookies/format"
    body = {"cookie": "feature=enabled", "hostname": "example.test"}
    try:
        app = unix_app(API(driver, relay=None), {"test": ["default"]})
        async with TestClient(TestServer(app)) as client:
            assert (await client.post(endpoint, json=body)).status == 401
            headers = {"X-Api-Key": "test"}
            response = await client.post(endpoint, json=body, headers=headers)
            assert await response.json() == {
                "success": True,
                "data": [
                    {
                        "name": "feature",
                        "value": "enabled",
                        "domain": "example.test",
                        "path": "/",
                    }
                ],
            }
            failed = await client.post(
                endpoint, json={"cookie": "private=synthetic"}, headers=headers
            )
            error = await failed.json()
            assert error["code"] == "invalid_cookies" and "synthetic" not in str(error)
            assert (
                driver.pw is None
                and not driver.running
                and not driver.store.data["profiles"]
            )
    finally:
        await driver.close()
