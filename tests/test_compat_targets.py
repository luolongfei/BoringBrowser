# SPDX-License-Identifier: GPL-3.0-only
"""Ambiguous compatibility requests must fail before touching a window or tag."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from boringbrowser.api import API
from boringbrowser.settings import Error


@pytest.fixture
def api():
    profiles = {}
    running = {}
    for seq, env in enumerate(("a", "b"), 1):
        profiles[env] = {"id": env, "groupId": env, "seq": seq, "tags": []}
        running[env] = SimpleNamespace(
            profile=profiles[env],
            id=f"{env}-live",
            phase="running",
            stop=AsyncMock(),
            contexts={key: AsyncMock() for key in ("default", "secondary")},
        )
    store = SimpleNamespace(
        data={
            "groups": {"a": "A", "b": "B"},
            "profiles": profiles,
            "tags": {name: {"id": name} for name in ("red", "blue", "1")},
        },
        save=Mock(),
    )
    return API(SimpleNamespace(store=store, running=running), relay=None)


async def test_close_rejects_conflicting_or_unsupported_targets(api):
    for suffix, params in [
        ("", {"id": "a", "ids": ["b"]}),
        ("", {"id": "a", "browserId": "b"}),
        ("/all", {"groupId": "a"}),
        ("/all", {"ids": []}),
        ("/byseqs", {"seqs": [1], "id": "b"}),
        ("/byseqs", {"seqs": [True]}),
    ]:
        with pytest.raises(Error, match="invalid_request"):
            await api.dispatch("/browser/close" + suffix, params, "*")
    with pytest.raises(Error, match="instance_changed"):
        await api.dispatch("/browser/close", {"id": "a", "instanceId": "old"}, "*")
    for session in api.driver.running.values():
        session.stop.assert_not_called()


async def test_close_respects_authorization_and_single_instance(api):
    a, b = api.driver.running.values()
    ref = {"id": "a", "instanceId": a.id}
    assert await api.dispatch("/browser/close", ref, "*") == {}
    a.stop.assert_awaited_once_with()
    del api.driver.running["a"]
    assert await api.dispatch("/browser/close", ref, "*") == {}
    api.driver.running["a"] = a
    a.stop.reset_mock()
    result = await api.dispatch("/browser/close/byseqs", {"seqs": [1, 2]}, ["a"])
    assert result == {"closed": 1}
    a.stop.assert_awaited_once_with()
    b.stop.assert_not_called()
    assert await api.dispatch("/browser/close/all", {}, ["b"]) == {"closed": 1}
    a.stop.assert_awaited_once_with()
    b.stop.assert_awaited_once_with()


async def test_cookie_operations_reject_ambiguous_targets_before_context_access(api):
    for action in ("clear", "get", "set"):
        extra = {"cookies": []} if action == "set" else {}
        for params in [
            {"id": "a", "browserId": "b"},
            {"id": "a", "browserId": "a"},
            {"id": "a", "contextId": "secondary"},
            {"browserId": "b", "domain": "fixture.test"},
            {"browserId": "b", "ids": ["a"]},
        ]:
            with pytest.raises(Error, match="invalid_request"):
                await api.dispatch("/browser/cookies/" + action, params | extra, "*")
    for path, params in [
        ("clear", {"id": "a", "cookies": []}),
        ("get/clear", {"id": "a"}),
    ]:
        with pytest.raises(Error, match="invalid_request"):
            await api.dispatch("/browser/cookies/" + path, params, "*")
    for session in api.driver.running.values():
        for context in session.contexts.values():
            assert not context.mock_calls


async def test_cookie_context_and_instance_are_preserved(api):
    contexts = api.driver.running["a"].contexts
    target = contexts["secondary"]
    target.cookies.return_value = []
    ref = {"browserId": "a", "context": "secondary", "instanceId": "a-live"}
    with pytest.raises(Error, match="instance_changed"):
        await api.dispatch("/browser/cookies/clear", ref | {"instanceId": "old"}, "*")
    assert await api.dispatch("/browser/cookies/get", ref, "*") == []
    assert await api.dispatch("/browser/cookies/set", ref | {"cookies": []}, "*") == {}
    assert await api.dispatch("/browser/cookies/clear", ref, "*") == {}
    target.cookies.assert_awaited_once_with()
    target.add_cookies.assert_awaited_once_with([])
    target.clear_cookies.assert_awaited_once_with()
    assert not contexts["default"].mock_calls
    assert await api.dispatch("/browser/cookies/clear", {"id": "a"}, "*") == {}
    contexts["default"].clear_cookies.assert_awaited_once_with()


async def test_tag_delete_requires_one_explicit_selector(api):
    store = api.driver.store
    path = "/browserTag/delete"
    for params in [
        {"id": "red", "ids": ["blue"]},
        {"id": "red", "ids": ["red"]},
        {"ids": ["red"], "browserIds": ["a"]},
        {"id": 1},
    ]:
        with pytest.raises(Error, match="invalid_request|invalid_id"):
            await api.dispatch(path, params, "*")
    store.save.assert_not_called()
    assert set(store.data["tags"]) == {"red", "blue", "1"}
    assert await api.dispatch(path, {"id": "red"}, "*") == {}
    assert await api.dispatch(path, {"ids": ["blue", "1"]}, "*") == {}
    assert not store.data["tags"]


@pytest.mark.parametrize("path", ["/v1/stop-all", "/browser/close/all"])
async def test_close_all_never_silently_ignores_partial_targets(api, path):
    a, b = api.driver.running.values()
    for params in ({"ids": ["a"]}, {"groupId": "a"}, {"confirm": False}):
        with pytest.raises(Error, match="invalid_request"):
            await api.dispatch(path, params, "*")
    a.stop.assert_not_called()
    b.stop.assert_not_called()
    assert await api.dispatch(path, {}, ["b"]) == {"closed": 1}
    a.stop.assert_not_called()
    b.stop.assert_awaited_once_with()
