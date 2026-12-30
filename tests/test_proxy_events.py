# SPDX-License-Identifier: GPL-3.0-only
"""CDP event filtering must leave ordinary web and protocol data alone."""

import json
from collections import deque
from types import SimpleNamespace

import pytest

from boringbrowser.context_proxy import clean_event, for_session


def test_keep_website_headers_and_page_data():
    message = {
        "method": "Network.requestWillBeSentExtraInfo",
        "params": {
            "headers": {
                "Authorization": "example",
                "Proxy-AUTHORIZATION": "remove",
                "DNT": "1",
            }
        },
    }
    envelope = {
        "method": "Target.receivedMessageFromTarget",
        "params": {"message": json.dumps(message)},
    }
    cleaned = json.loads(clean_event(json.dumps(envelope)))
    payload = json.loads(cleaned["params"]["message"])
    assert payload["params"]["headers"] == {"Authorization": "example", "DNT": "1"}
    response = {
        "method": "Network.responseReceived",
        "params": {
            "response": {
                "requestHeaders": {
                    "Proxy-Authorization": "omit",
                    "Accept": "text/html",
                },
                "requestHeadersText": "GET / HTTP/1.1\r\nProxy-Authorization: omit\r\nAccept: text/html\r\n\r\n",
            }
        },
    }
    record = json.loads(clean_event(json.dumps(response)))["params"]["response"]
    assert record["requestHeaders"] == {"Accept": "text/html"}
    assert record["requestHeadersText"] == "GET / HTTP/1.1\r\nAccept: text/html\r\n\r\n"
    untouched = json.dumps(
        {"id": 1, "result": {"body": "headers: Proxy-Authorization"}}
    )
    assert clean_event(untouched) == untouched


def make_proxy(url):
    return SimpleNamespace(
        endpoint="ws://127.0.0.1:1",
        proxy={"server": url, "username": "fixture", "password": "local"},
    )


def test_auth_is_scoped_to_the_expected_proxy_origin():
    auth = for_session(None, make_proxy("https://proxy.test:443"))
    history = deque(maxlen=256)

    def answer(origin, source="Proxy"):
        return auth._challenge(
            {
                "requestId": "sample",
                "authChallenge": {"source": source, "origin": origin},
            },
            history,
        )["response"]

    assert answer("https://proxy.test", "Server") == "Default"
    assert answer("http://proxy.test:443") == "CancelAuth"
    assert answer("https://proxy.test:8443") == "CancelAuth"
    assert answer("https://other.test") == "CancelAuth"
    assert answer("https://proxy.test") == "ProvideCredentials"
    assert answer("https://proxy.test") == "CancelAuth"
    for session in [
        SimpleNamespace(proxy=None),
        SimpleNamespace(proxy={"server": "http://proxy.test:80"}),
        make_proxy("socks5://proxy.test:1080"),
    ]:
        assert for_session(None, session) is None


async def test_unrelated_or_failed_contexts_do_not_open_an_auth_session():
    auth = for_session(None, make_proxy("http://proxy.test:8080"))
    auth.request(
        json.dumps(
            {
                "id": 1,
                "method": "Target.createBrowserContext",
                "params": {"proxyServer": "http://proxy.test:8080"},
            }
        )
    )
    await auth.response(
        json.dumps({"id": 1, "result": {"browserContextId": "explicit"}})
    )
    auth.request(json.dumps({"id": 2, "method": "Target.createBrowserContext"}))
    await auth.response(
        json.dumps(
            {"id": 2, "sessionId": "unrelated", "result": {"browserContextId": "other"}}
        )
    )
    with pytest.raises(ValueError):
        auth.request(json.dumps({"id": 2, "method": "Target.createBrowserContext"}))
    await auth.response(json.dumps({"id": 2, "error": {"message": "failed"}}))
    assert not auth.pending and not auth.contexts and auth.worker is None
