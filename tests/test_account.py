# SPDX-License-Identifier: GPL-3.0-only
"""Real gateways, disposable vault, test-only account data. No browser or network site."""

import asyncio
import json
import tempfile
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from boringbrowser.gateway import frontend
from boringbrowser.server import supervise
from boringbrowser.settings import Error

LOGIN = "synthetic-admin-for-local-tests"
CSRF = {"X-BB-Request": "1"}
ACCOUNT = {
    "username": "sample-user-619",
    "password": "test-only-credential-2046",
    "totpSecret": "synthetic-2fa-field",
}
KEY = "example-local-test-key-07"
PROFILE = "/api/v1/environments/"
REVEAL = PROFILE + "account"


@pytest.fixture
async def gateways(monkeypatch):
    monkeypatch.delenv("BB_SECURE_COOKIE", raising=False)
    monkeypatch.delenv("BB_TLS_CERT", raising=False)
    with tempfile.TemporaryDirectory(dir="/tmp") as temp:
        root = Path(temp)
        sock = root / "run" / "test.sock"
        (root / "assets").mkdir()
        async with (
            supervise(root, sock, {KEY: "*"}, port=0),
            TestClient(TestServer(frontend(sock, root, LOGIN)), headers=CSRF) as ui,
            TestClient(
                TestServer(frontend(sock)),
                headers={
                    "X-Api-Key": KEY,
                    "X-Internal-Admin": "1",
                    "X-Internal-Verified": "1",
                },
            ) as client,
        ):
            assert (await ui.post("/api/login", json={"password": LOGIN})).status == 200
            yield ui, client, root


async def post(client, path, payload):
    response = await client.post(path, json=payload)
    assert response.status == 200
    assert response.headers["Cache-Control"] == "no-store"
    raw = await response.text()
    assert all(secret not in raw for secret in (*ACCOUNT.values(), LOGIN))
    return json.loads(raw)["data"]


async def test_admin_write_and_separate_confirmation(gateways):
    ui, client, root = gateways
    profile = await post(
        ui, PROFILE + "create", {"platform": "example.test", "account": ACCOUNT}
    )
    ident = profile["id"]
    assert profile["hasAccount"] and "account" not in profile
    assert all(
        secret.encode() not in (root / "settings.bin").read_bytes()
        for secret in (*ACCOUNT.values(), LOGIN)
    )
    other = await post(ui, PROFILE + "create", {"name": "unrelated"})
    assert not other["hasAccount"]
    for path, payload in [
        ("/v1/environments", {}),
        ("/v1/environments/detail", {"id": ident}),
        ("/browser/detail", {"id": ident}),
    ]:
        result = await post(client, path, payload)
        assert "hasAccount" not in json.dumps(result)
    for key, value in (
        ("password", "incorrect"),
        ("password", ["invalid"]),
        ("token", LOGIN),
        ("password", "\ud800"),
    ):
        denied = await ui.post(
            REVEAL, json={"id": ident, key: value}, headers={"X-Internal-Verified": "1"}
        )
        assert denied.status == 403
        assert (await denied.json())["code"] == "verification_failed"
        assert denied.headers["Cache-Control"] == "no-store"
    # An authentication error must not invalidate the editor session.
    await post(ui, "/api/v1/environments", {})
    await post(client, "/v1/environments/edit", {"id": ident, "name": "renamed"})
    for target, expected in ((other["id"], {}), (ident, ACCOUNT)):
        response = await ui.post(REVEAL, json={"id": target, "password": LOGIN})
        assert response.status == 200 and (await response.json())["data"] == expected
        assert response.headers["Cache-Control"] == "no-store"
    assert (await ui.post(REVEAL, json={"id": ident})).status == 403
    for updated in ({"username": "new-test-name"}, {}):
        detail = await post(ui, PROFILE + "edit", {"id": ident, "account": updated})
        assert detail["hasAccount"] == bool(updated)
        assert "account" not in detail
        reveal = await ui.post(REVEAL, json={"id": ident, "password": LOGIN})
        assert (await reveal.json())["data"] == updated
    await ui.post("/api/logout", json={})
    assert (await ui.post(REVEAL, json={"id": ident, "password": LOGIN})).status == 401


async def test_internal_roles_are_never_forwarded_from_programs(gateways):
    ui, client, _ = gateways
    ident = (await post(ui, PROFILE + "create", {"account": ACCOUNT}))["id"]
    for path, data in (
        ("editor", {}),
        ("proxy/check", {"id": ident}),
        ("environments/account", {"id": ident, "password": LOGIN}),
        ("environments/create", {"account": ACCOUNT}),
        ("environments/edit", {"id": ident, "account": {}}),
    ):
        response = await client.post("/v1/" + path, json=data)
        assert response.status == 403
        assert "synthetic" not in await response.text()
    for data in (
        [],
        {"unrecognized": "ignored"},
        {"username": "a" * 1025},
        {"password": "\n"},
        {"totpSecret": "\ud800"},
    ):
        response = await ui.post(PROFILE + "edit", json={"id": ident, "account": data})
        assert (await response.json())["code"] == "invalid_account"
    response = await ui.post(REVEAL, json={"id": ident, "password": LOGIN})
    assert (await response.json())["data"] == ACCOUNT


async def test_verification_rate_limit_and_logout_during_upload(gateways):
    ui, _, _ = gateways
    ident = (await post(ui, PROFILE + "create", {"account": ACCOUNT}))["id"]
    started, done = asyncio.Event(), asyncio.Event()

    async def stream():
        yield b'{"id":'
        started.set()
        await done.wait()
        yield (json.dumps(ident) + ',"password":' + json.dumps(LOGIN) + "}").encode()

    pending = asyncio.create_task(
        ui.post(REVEAL, data=stream(), headers={"Content-Type": "application/json"})
    )
    try:
        await asyncio.wait_for(started.wait(), 3)
        assert (await ui.post("/api/logout", json={})).status == 200
    finally:
        done.set()
    assert (await pending).status == 401
    assert (await ui.post("/api/login", json={"password": LOGIN})).status == 200
    for _ in range(8):
        assert (
            await ui.post(REVEAL, json={"id": ident, "password": "no"})
        ).status == 403
    assert (await ui.post(REVEAL, json={"id": ident, "password": LOGIN})).status == 429
    assert (await ui.post("/api/login", json={"password": LOGIN})).status == 429
    assert (await ui.post("/api/v1/environments", json={})).status == 200


@pytest.mark.parametrize("grace", ["-2", "0", "invalid"])
async def test_invalid_grace_is_rejected(grace, monkeypatch, tmp_path):
    monkeypatch.setenv("BB_RECONNECT_SECONDS", grace)
    with pytest.raises(Error, match="invalid_reconnect_timeout"):
        async with supervise(tmp_path, tmp_path / "run" / "bb.sock", {}, port=0):
            pytest.fail("invalid settings must fail on startup")
