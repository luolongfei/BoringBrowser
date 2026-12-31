# SPDX-License-Identifier: GPL-3.0-only
"""Whole local forms must not expose or overwrite a private account."""

import copy
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from boringbrowser.api import API
from boringbrowser.server import handle
from boringbrowser.settings import Store

SCOPE = ["default"]
PRIVATE = "synthetic-private-value"
CREDENTIALS = ("userName", "password", "faSecretKey", "otherCookie")
# Keep the wire names independent of the adapter's own field tables.
FIXED_OFF = (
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
    "enableSocks5Udp",
    "isDynamicIpChangeIp",
    "isGlobalProxyInfo",
)
EMPTY = ("refreshProxyUrl", "dynamicIpUrl", "country", "province", "city")
DEFAULTS = {
    **dict.fromkeys(FIXED_OFF, False),
    **dict.fromkeys(EMPTY + CREDENTIALS, ""),
    "isSynOpen": 0,
    "duplicateCheck": 0,
    "dynamicIpChannel": "common",
    "browserFingerPrint": {"ignoreHttpsErrors": False},
}


@pytest.fixture
def api():
    store = Store.__new__(Store)
    store.data = {"seq": 0, "profiles": {}, "groups": {"default": "Local"}}
    store.save = Mock()
    return API(SimpleNamespace(store=store, running={}), relay=None)


async def test_disabled_form_roundtrips_and_preserves_private_values(api):
    form = {
        **DEFAULTS,
        "name": "Window",
        "proxyType": "noproxy",
        "proxyMethod": 2,
        "isIpv6": False,
        "host": "",
        "port": "",
        "proxyUserName": "",
        "proxyPassword": "",
        "cookie": "",
    }
    new = await api.dispatch("/browser/add", form, SCOPE)
    store = api.driver.store
    account = {"username": PRIVATE, "password": PRIVATE, "totpSecret": PRIVATE}
    queued = [{"name": "sample", "value": PRIVATE, "domain": "qa.test", "path": "/"}]
    old = store.put({"account": account, "startupCookies": queued})
    ref = {"id": old["id"]}
    changed = await api.dispatch("/browser/modify", {**form, **ref}, SCOPE)
    assert changed["pendingCookieCount"] == 1
    raw = store.data["profiles"][old["id"]]
    assert raw["account"] == account and raw["startupCookies"] == queued
    detail = await api.dispatch("/browser/detail", ref, SCOPE)
    listed = (await api.dispatch("/browser/list", {}, SCOPE))["list"]
    assert changed == detail and len(listed) == 2
    for row in (new, changed, *listed):
        assert all(row[field] is False for field in FIXED_OFF)
        assert row["isSynOpen"] == row["duplicateCheck"] == 0
        assert not row.keys() & {*CREDENTIALS, "account", "startupCookies", "cookie"}
        assert PRIVATE not in json.dumps(row)

    store.save.reset_mock()
    ids = [new["id"], old["id"]]
    result = await api.dispatch(
        "/browser/update/partial", {**DEFAULTS, "ids": ids}, SCOPE
    )
    assert result == [new, changed]
    store.save.assert_not_called()


async def rejected_without_write(api, fields, code):
    store = api.driver.store
    ids = [store.put({"name": name})["id"] for name in ("One", "Two")]
    before = copy.deepcopy(store.data)
    store.save.reset_mock()
    for route, target in (
        ("/browser/add", {}),
        ("/browser/modify", {"id": ids[0]}),
        ("/browser/update/partial", {"ids": ids}),
    ):
        body = {**DEFAULTS, "name": "Uncommitted", **fields, **target}
        result, status = await handle(api, route, body, SCOPE, False)
        assert status == 200 and result == {"success": False, "code": code, "msg": code}
        assert PRIVATE not in json.dumps(result)
        assert store.data == before
        store.save.assert_not_called()


@pytest.mark.parametrize("field", CREDENTIALS)
@pytest.mark.parametrize("value", [PRIVATE, None, False])
async def test_nonblank_credentials_never_write_or_echo(api, field, value):
    await rejected_without_write(api, {field: value}, "unsupported_credential_fields")


@pytest.mark.parametrize("field", FIXED_OFF)
async def test_unsupported_enabled_flags_cannot_commit_other_changes(api, field):
    await rejected_without_write(api, {field: True}, "unsupported_field")


@pytest.mark.parametrize(
    "fields",
    [
        *({key: PRIVATE} for key in EMPTY),
        {"duplicateCheck": True},
        {"isSynOpen": False},
        {"dynamicIpChannel": "unknown"},
        {"allowedSignin": True},
        {"syncBookmarks": 0},
        {"unknown": PRIVATE},
    ],
)
async def test_unknown_or_mistyped_defaults_are_atomic(api, fields):
    await rejected_without_write(api, fields, "unsupported_field")
