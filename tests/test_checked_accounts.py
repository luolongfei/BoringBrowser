# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in username checks use synthetic accounts and a disposable local vault."""

import asyncio
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from aiohttp import ClientSession, UnixConnector, web
from aiohttp.test_utils import TestClient, TestServer

from boringbrowser.api import API
from boringbrowser.gateway import frontend
from boringbrowser.server import unix_app
from boringbrowser.settings import Error, Store

CREATE = "/v1/console/create-checked"
EDIT = "/v1/console/edit-checked"
PLAIN = "/v1/environments/create"
LOGIN = "synthetic-confirmation-only"
KEY = "synthetic-program-all-groups"
USER = "synthetic-account-甲"
ACCOUNT = {"username": USER, "password": "synthetic-account-password"}
ENV = {"name": "Fixture", "account": ACCOUNT}
ADMIN = {"X-Internal-Admin": "1"}
VERIFIED = {"X-Internal-Verified": "1"}


@pytest.fixture
def api(tmp_path):
    store = Store(tmp_path / "vault")
    store.data["groups"]["extra"] = "Second group"
    return API(SimpleNamespace(store=store, running={}), None)


async def rejected(api, path, data, code, status=409, *, scope="*", admin=True):
    with pytest.raises(Error) as exc:
        await api.dispatch(path, data, scope, admin)
    assert (exc.value.status, exc.value.code, str(exc.value)) == (status, code, code)


async def test_create_receipt_precedes_duplicate_check_and_binds_operation(api):
    data = {**ENV, "createToken": api._new_create_token()}
    first, retry = await asyncio.gather(
        api.dispatch(CREATE, data, "*", True),
        api.dispatch(CREATE, dict(reversed(list(data.items()))), "*", True),
    )
    assert first == retry and first["hasAccount"]
    assert api.driver.store.data["seq"] == 1
    assert all(v not in repr((api._creates, first)) for v in ACCOUNT.values())
    await rejected(api, PLAIN, data, "create_conflict")
    await rejected(api, CREATE, {**data, "name": "Changed"}, "create_conflict")
    plain = {**ENV, "createToken": api._new_create_token()}
    await api.dispatch(PLAIN, plain, "*", True)
    await rejected(api, CREATE, plain, "create_conflict")
    assert await api.dispatch(CREATE, data, "*", True) == first
    await api.dispatch("/v1/environments/delete", {"id": first["id"]}, "*")
    await rejected(api, CREATE, data, "create_conflict")


async def test_cross_group_collision_retry_and_write_failure(api, monkeypatch):
    other = {**ENV, "groupId": "extra", "platform": "unrelated"}
    token = api._new_create_token()
    data = {**other, "createToken": token}
    store = api.driver.store
    first, second = await asyncio.gather(
        api.dispatch(CREATE, ENV, "*", True),
        api.dispatch(CREATE, data, "*", True),
        return_exceptions=True,
    )
    assert first["seq"] == 1
    assert isinstance(second, Error) and second.code == "account_name_taken"
    assert store.data["seq"] == 1 and api._creates[token] is None
    changed = {**data, "account": {"username": USER.upper()}}
    with monkeypatch.context() as patch:
        patch.setattr(store, "save", Mock(side_effect=OSError))
        with pytest.raises(OSError):
            await api.dispatch(CREATE, changed, "*", True)
    assert store.data["seq"] == 1 and api._creates[token] is None
    assert (await api.dispatch(CREATE, changed, "*", True))["seq"] == 2
    spaced = {"account": {"username": USER + " "}}
    assert (await api.dispatch(CREATE, spaced, "*", True))["seq"] == 3


async def test_edit_excludes_self_and_preserves_revision_on_rejection(api):
    first = await api.dispatch(CREATE, ENV, "*", True)
    fields = {"id": first["id"], "revision": first["revision"], "account": ACCOUNT}
    moved = await api.dispatch(EDIT, {**fields, "groupId": "extra"}, "*", True)
    assert moved["id"] == first["id"] and moved["groupId"] == "extra"
    await api.dispatch(PLAIN, ENV, "*", True)
    await rejected(api, EDIT, fields, "profile_changed")
    await rejected(api, EDIT, {"id": first["id"], **ENV}, "profile_changed")
    current = {**fields, "revision": moved["revision"]}
    api.driver.running[first["id"]] = object()
    await rejected(api, EDIT, current, "environment_busy")
    api.driver.running.clear()
    await rejected(api, EDIT, current, "account_name_taken")
    await rejected(api, EDIT, {**current, "groupId": "absent"}, "group_forbidden", 403)
    fixed = {**current, "account": {"username": "different"}}
    assert (await api.dispatch(EDIT, fixed, "*", True))["id"] == first["id"]


@pytest.mark.parametrize("path", [CREATE, EDIT])
async def test_checks_require_an_explicit_valid_account_and_global_admin(api, path):
    env = await api.dispatch(PLAIN, ENV, "*", True)
    fields = {k: env[k] for k in ("id", "revision")} if path == EDIT else {}
    for forbidden in ({"admin": False}, {"scope": ["default"]}):
        await rejected(api, path, {**fields, **ENV}, "forbidden", 403, **forbidden)
    await rejected(api, path, fields, "invalid_account", 400)
    for account in (
        {},
        None,
        {"password": "fixture"},
        *({"username": value} for value in ("", "   ", False, "x" * 1025, "a\n")),
    ):
        await rejected(
            api, path, {**fields, "account": account}, "invalid_account", 400
        )
    await rejected(api, path, {**fields, **ENV, "name": ""}, "invalid_request", 400)


async def failure(client, path, body, status, code, **kwargs):
    response = await client.post(path, json=body, **kwargs)
    assert response.status == status
    assert response.headers["Cache-Control"] == "no-store"
    assert await response.json() == {"success": False, "code": code, "msg": code}


@pytest.fixture
async def gateways(api, tmp_path, monkeypatch):
    monkeypatch.delenv("BB_SECURE_COOKIE", raising=False)
    (tmp_path / "assets").mkdir()
    received = []

    @web.middleware
    async def observe(request, handler):
        if request.headers.get("X-Internal-Verified") == "1":
            data = await request.json()
            assert LOGIN not in repr((data, request.headers))
            received.append((request.path, data))
        return await handler(request)

    app = unix_app(api, {KEY: "*"})
    app.middlewares.append(observe)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    with tempfile.TemporaryDirectory(dir="/tmp") as root:
        sock = Path(root) / "driver.sock"
        try:
            await web.UnixSite(runner, str(sock)).start()
            async with (
                TestClient(
                    TestServer(frontend(sock, tmp_path, LOGIN)),
                    headers={"X-BB-Request": "1"},
                ) as ui,
                TestClient(TestServer(frontend(sock))) as public,
                ClientSession(
                    base_url="http://localhost", connector=UnixConnector(path=str(sock))
                ) as internal,
            ):
                yield ui, public, internal, received
        finally:
            await runner.cleanup()


async def test_public_secret_and_forged_headers_never_authorize_checked_writes(
    gateways,
):
    ui, public, internal, received = gateways
    body = {"password": LOGIN, "environment": ENV}
    forged = {"X-Api-Key": KEY, **ADMIN, **VERIFIED}
    for path in (CREATE, EDIT):
        for prefix in ("", "/api"):
            await failure(public, prefix + path, body, 403, "forbidden", headers=forged)
        await failure(ui, "/api" + path, body, 401, "unauthorized", headers=forged)
    assert not received
    for path in (CREATE, EDIT):
        for partial in (ADMIN, VERIFIED, {"X-Api-Key": KEY}):
            await failure(internal, path, ENV, 403, "forbidden", headers=partial)


async def test_checked_save_reverifies_each_write_and_strips_admin_secret(
    gateways, caplog
):
    ui, _, _, received = gateways
    body = {"password": LOGIN, "environment": ENV}
    login = await ui.post("/api/login", json={"password": LOGIN})
    assert login.status == 200
    create = "/api" + CREATE
    await failure(ui, create, body, 403, "forbidden", headers={"X-BB-Request": "0"})
    for malformed in (
        {"password": LOGIN},
        {**body, "environment": []},
        {**body, "extra": 1},
        {**body, "environment": {"password": LOGIN}},
    ):
        await failure(ui, create, malformed, 400, "invalid_request")
    wrong = {**body, "password": "wrong"}
    await failure(ui, create, wrong, 403, "verification_failed", headers=VERIFIED)
    assert not received

    saved = await ui.post(create, json=body)
    assert saved.status == 200 and saved.headers["Cache-Control"] == "no-store"
    row = (await saved.json())["data"]
    assert all(v not in repr(row) for v in (LOGIN, *ACCOUNT.values()))
    edit = {**ENV, "id": row["id"], "revision": row["revision"]}
    edited = await ui.post("/api" + EDIT, json={**body, "environment": edit})
    assert edited.status == 200
    await failure(ui, create, body, 409, "account_name_taken")
    assert received == [(CREATE, ENV), (EDIT, edit), (CREATE, ENV)]

    # Existing login and reveal limits also apply across both checked actions.
    for _ in range(6):
        await failure(ui, "/api" + EDIT, wrong, 403, "verification_failed")
    await failure(ui, "/api/v1/environments/account", {}, 403, "verification_failed")
    await failure(ui, create, body, 429, "too_many_requests")
    assert len(received) == 3
    assert all(v not in caplog.text for v in (KEY, LOGIN, *ACCOUNT.values()))


async def test_logout_during_checked_save_stops_forwarding(gateways, monkeypatch):
    ui, _, _, received = gateways
    assert (await ui.post("/api/login", json={"password": LOGIN})).status == 200
    read = web.Request.read

    async def read_then_logout(request):
        raw = await read(request)
        if request.path == "/api" + CREATE:
            assert (await ui.post("/api/logout", json={})).status == 200
        return raw

    monkeypatch.setattr(web.Request, "read", read_then_logout)
    body = {"password": LOGIN, "environment": ENV}
    await failure(ui, "/api" + CREATE, body, 401, "unauthorized")
    assert not received
