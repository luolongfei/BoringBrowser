# SPDX-License-Identifier: GPL-3.0-only
"""Editor-only proxy records. Credentials stay in the driver's encrypted vault."""

import pytest

from boringbrowser import Driver
from boringbrowser.api import API
from boringbrowser.server import handle
from boringbrowser.settings import Error

ROUTE = {
    "server": "socks5://proxy.test:1080",
    "username": "library-user-test",
    "password": "library-pass-test",
}
CREATE = "/v1/proxies/create"
REMOVE = "/v1/proxies/delete"
PROFILE = "/v1/environments/create"
EDIT = "/v1/environments/edit"
META = "/v1/editor"
CHECK = "/v1/proxy/check"


async def test_named_routes_are_admin_only_and_copied_not_linked(tmp_path, monkeypatch):
    async with Driver(tmp_path) as driver:
        api = API(driver, None)

        async def call(path, data=None, admin=True):
            body = await api.dispatch(path, data or {}, "*", admin)
            assert all(
                v not in repr(body) for v in (ROUTE["username"], ROUTE["password"])
            )
            return body

        assert (await call(META))["proxies"] == []
        entry = await call(CREATE, {"name": "  Office  ", "proxy": ROUTE})
        assert entry == dict(
            id=entry["id"], server=ROUTE["server"], authenticated=True, name="Office"
        )
        assert (await call(META))["proxies"] == [entry]
        source = {"proxyId": entry["id"]}
        env = await call(PROFILE, source)
        other = await call(PROFILE, {"name": "Other"})
        for path, payload in [
            (CREATE, {"name": "anon", "proxy": ROUTE}),
            (REMOVE, {"id": entry["id"]}),
            (META, {}),
            (PROFILE, source),
            (EDIT, dict(id=other["id"], **source)),
            (CHECK, source),
        ]:
            with pytest.raises(Error, match="forbidden"):
                await call(path, payload, False)
        assert "proxyId" not in env and env["proxy"] == {
            "server": ROUTE["server"],
            "authenticated": True,
        }
        assert driver.store.data["profiles"][env["id"]]["proxy"] == ROUTE
        await call(EDIT, dict(id=other["id"], **source))
        copy = await call(
            CREATE,
            {"name": "Second", "profileId": env["id"], "revision": env["revision"]},
        )
        assert copy["authenticated"] and copy["id"] != entry["id"]

        async def probe(driver, proxy):
            assert proxy == ROUTE
            return {"ok": True, "elapsedMs": 5}

        monkeypatch.setattr("boringbrowser.proxy_check.check_proxy", probe)
        assert (await call(CHECK, source))["ok"]
        await call(REMOVE, {"id": entry["id"]})
        assert (await call(META))["proxies"] == [copy]
        for path, values in (
            (PROFILE, source),
            (EDIT, dict(id=env["id"], **source)),
            (CHECK, source),
        ):
            with pytest.raises(Error, match="proxy_missing"):
                await call(path, values)
        assert not any(
            x.encode() in driver.store.file.read_bytes() for x in ROUTE.values()
        )
    async with Driver(tmp_path) as reopened:
        records = reopened.store.data["proxyLibrary"]
        assert list(records) == [copy["id"]] and records[copy["id"]]["proxy"] == ROUTE
        for p in reopened.store.data["profiles"].values():
            assert (
                p["proxy"] == ROUTE and p["proxy"] is not records[copy["id"]]["proxy"]
            )


async def test_invalid_or_ambiguous_proxy_records_never_mutate_the_vault(tmp_path):
    async with Driver(tmp_path) as driver:
        api = API(driver, None)

        async def send(path, data, status):
            result, actual = await handle(api, path, data, "*", True)
            assert status == actual and result["success"] == (status == 200)
            return result

        first = await send(CREATE, {"name": "QA", "proxy": ROUTE}, 200)
        before = driver.store.file.read_bytes()
        ref = {"proxyId": first["data"]["id"]}
        for name in ("", "   ", "a\nb", "x" * 81, None, {}, []):
            assert (await send(CREATE, {"name": name, "proxy": ROUTE}, 400))[
                "code"
            ] == "invalid_proxy_name"
        for data in (
            {"name": "invalid", "proxy": None},
            {"name": "invalid", "proxy": ROUTE, "profileId": "missing"},
            {"name": "invalid", "proxy": dict(ROUTE, password="")},
            {"name": "invalid", "proxy": ROUTE, "typo": 1},
        ):
            await send(CREATE, data, 400)
        await send(CREATE, {"name": "qa ", "proxy": ROUTE}, 409)
        await send(
            CREATE,
            {"name": "unknown", "profileId": "missing", "revision": "missing"},
            404,
        )
        await send(REMOVE, {"id": "missing"}, 404)
        await send(REMOVE, {"id": first["data"]["id"], "typo": 1}, 400)
        await send(PROFILE, {**ref, "proxy": None}, 400)
        await send(CHECK, {**ref, "proxy": ROUTE}, 400)
        assert before == driver.store.file.read_bytes()


async def test_library_write_failure_rolls_back_snapshot(tmp_path, monkeypatch):
    async with Driver(tmp_path) as driver:
        api = API(driver, None)

        async def send(path, data):
            return await api.dispatch(path, data, "*", True)

        item = await send(CREATE, {"name": "One", "proxy": ROUTE})

        def fail():
            raise OSError("synthetic save failure")

        monkeypatch.setattr(driver.store, "save", fail)
        with pytest.raises(OSError):
            await send(REMOVE, {"id": item["id"]})
        with pytest.raises(OSError):
            await send(CREATE, {"name": "Two", "proxy": ROUTE})
        assert (await send(META, {}))["proxies"] == [item]


@pytest.mark.parametrize(
    "change",
    [{"remark": "new"}, {"proxy": {**ROUTE, "password": "changed-test-value"}}],
)
async def test_editor_snapshots_reject_stale_profile_data(tmp_path, change):
    async with Driver(tmp_path) as driver:
        api = API(driver, None)
        env = await api.dispatch(PROFILE, {"proxy": ROUTE}, "*", True)
        ref = {"id": env["id"]}
        snapshot = dict(ref, revision=env["revision"])
        copy = dict(profileId=env["id"], revision=env["revision"], name="Route A")
        assert "revision" not in await api.dispatch("/v1/environments/detail", ref, "*")
        assert (await api.dispatch("/v1/environments", {}, "*", True))[0][
            "revision"
        ] == env["revision"]
        await api.dispatch(EDIT, {**ref, **change}, "*")
        original = driver.store.file.read_bytes()
        for path, payload in (
            (CREATE, copy),
            (CHECK, snapshot),
            (EDIT, dict(snapshot, remark="old")),
            ("/v1/environments/delete", snapshot),
        ):
            result, status = await handle(api, path, payload, "*", True)
            assert status == 409 and result["code"] == "profile_changed"
        assert driver.store.file.read_bytes() == original
        current = await api.dispatch("/v1/environments/detail", ref, "*", True)
        assert env["revision"] != current["revision"]
        updated = await api.dispatch(
            EDIT, dict(ref, revision=current["revision"], remark="latest"), "*", True
        )
        assert updated["remark"] == "latest"
        assert updated["revision"] != current["revision"]
        assert driver.store.data["profiles"][ref["id"]]["proxy"] == change.get(
            "proxy", ROUTE
        )
