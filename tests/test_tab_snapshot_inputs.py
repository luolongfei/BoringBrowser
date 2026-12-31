# SPDX-License-Identifier: GPL-3.0-only
"""Check what reaches the cached URL parser, not just the saved list."""

from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from boringbrowser import settings
from boringbrowser.startup import local_tabs


@pytest.fixture
def parser(monkeypatch):
    spy = Mock(wraps=settings.urlsplit)
    monkeypatch.setattr(settings, "urlsplit", spy)
    return spy


def tabs(*urls):
    return local_tabs(SimpleNamespace(url=url) for url in urls)


def test_only_origin_and_path_reach_the_parser(parser):
    path = "https://example.test/@team/%3F%23%2F"
    ipv6 = "http://[2001:db8::1]:8080/report"
    host = "https://example.test"
    assert tabs(
        path + "?key=private#section",
        ipv6 + "#fragment?other",
        path + "?key=another",
        "HTTPS://example.test?email=user@example.test",
    ) == [path, ipv6, host]
    assert parser.call_args_list == [call(path), call(ipv6), call(host)]


def test_long_suffix_keeps_the_short_path_without_truncating_overlong_paths(parser):
    short = "https://example.test/"
    exact = short.ljust(4096, "a")
    suffix = "x" * 8192
    assert tabs(exact + "b", exact + "c#section") == []
    parser.assert_not_called()
    assert tabs(
        short + "?q=" + suffix,
        exact + "?" + suffix,
        short + "other#" + suffix,
    ) == [short, exact, short + "other"]
    assert parser.call_args_list == [call(short), call(exact), call(short + "other")]


def test_ignore_internal_pages_and_credentials_before_parsing(parser):
    assert tabs() == []
    ignored = tabs(
        None,
        "",
        "about:blank",
        "chrome://settings/",
        "data:text/plain," + "x" * 8192,
        "https://user:secret@example.test/",
        "http://user@[2001:db8::1]/",
        "https://@example.test/",
        "https://user%40team:secret@example.test/?q=value",
    )
    assert ignored == []
    parser.assert_not_called()


def test_malformed_addresses_do_not_hide_the_next_page():
    good = "https://example.test/ok"
    assert tabs(
        "http:///no-host",
        "http://[invalid/",
        "http://example.test:0/",
        "https://example.test:65536/",
        "https://example.test:bad/",
        "https://example.test/bad\\path",
        "https://example.test/two words",
        "https://example.test/bad\npath",
        good,
    ) == [good]


def test_stop_at_twelve_distinct_restorable_addresses(parser):
    expected = [f"https://example.test/{i}" for i in range(12)]

    def pages():
        for address in expected:
            yield SimpleNamespace(url="about:blank")
            yield SimpleNamespace(url=address + "?first")
            yield SimpleNamespace(url=address + "#duplicate")
        pytest.fail("read beyond the restore limit")

    assert local_tabs(pages()) == expected
    assert parser.call_args_list == [call(url) for url in expected]
