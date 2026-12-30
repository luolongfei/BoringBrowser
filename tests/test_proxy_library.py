# SPDX-License-Identifier: GPL-3.0-only
"""Editor-only proxy records. Credentials stay in the driver's encrypted vault."""

import asyncio
from types import SimpleNamespace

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
UPDATE = "/v1/proxies/update"
REMOVE = "/v1/proxies/delete"
PROFILE = "/v1/environments/create"
EDIT = "/v1/environments/edit"
META = "/v1/editor"
CHECK = "/v1/proxy/check"


async def test_named_routes_are_admin_only_and_copied_not_linked(tmp_path, monkeypatch):
    async with Driver(tmp_path, idle_seconds=60) as driver:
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
            (UPDATE, {"id": entry["id"], "name": "anon"}),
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
    async with Driver(tmp_path, idle_seconds=60) as reopened:
        records = reopened.store.data["proxyLibrary"]
        assert list(records) == [copy["id"]] and records[copy["id"]]["proxy"] == ROUTE
        for p in reopened.store.data["profiles"].values():
            assert (
                p["proxy"] == ROUTE and p["proxy"] is not records[copy["id"]]["proxy"]
            )


async def test_update_rotates_ids_without_rewriting_copied_or_live_routes(
    tmp_path, monkeypatch
):
    async with Driver(tmp_path, idle_seconds=60) as driver:
        api = API(driver, None)

        async def send(path, **fields):
            return await api.dispatch(path, fields, "*", True)

        left, old, right = [
            await send(CREATE, name=name, proxy=ROUTE) for name in ("A", "Office", "Z")
        ]
        env = await send(PROFILE, proxyId=old["id"])
        profile = driver.store.data["profiles"][env["id"]]
        library = driver.store.data["proxyLibrary"]
        original = library[old["id"]]
        renamed = await send(UPDATE, id=old["id"], name="  OFFICE  ")
        assert renamed == {**old, "id": renamed["id"], "name": "OFFICE"}
        assert renamed["id"] != old["id"]
        saved = driver.store.data["proxyLibrary"][renamed["id"]]
        assert saved["proxy"] == ROUTE and saved["proxy"] is not original["proxy"]
        assert original["name"] == "Office" and original["proxy"] == ROUTE
        for path, fields in (
            (UPDATE, {"id": old["id"], "name": "Stale"}),
            (REMOVE, {"id": old["id"]}),
            (PROFILE, {"proxyId": old["id"]}),
            (EDIT, {"id": env["id"], "proxyId": old["id"]}),
        ):
            with pytest.raises(Error, match="proxy_missing"):
                await send(path, **fields)

        live = SimpleNamespace(profile=profile, proxy=profile["proxy"].copy())
        with monkeypatch.context() as running:
            running.setitem(driver.running, env["id"], live)
            server = "http://replacement.test:8080"
            changed = await send(
                UPDATE, id=renamed["id"], name="New", proxy={"server": server + "/"}
            )
            assert changed == dict(
                id=changed["id"], name="New", server=server, authenticated=False
            )
            assert driver.store.data["proxyLibrary"][changed["id"]]["proxy"] == {
                "server": server
            }
            restored = await send(
                UPDATE,
                id=changed["id"],
                name="Restored",
                profileId=env["id"],
                revision=env["revision"],
            )
            assert driver.running[env["id"]] is live
            assert live.proxy == profile["proxy"] == ROUTE
            assert driver.store.data["profiles"][env["id"]] is profile
        assert len({v["id"] for v in (old, renamed, changed, restored)}) == 4
        assert restored == {**old, "id": restored["id"], "name": "Restored"}
        assert (await send(META))["proxies"] == [left, restored, right]

    async with Driver(tmp_path, idle_seconds=60) as reopened:
        rows = reopened.store.data["proxyLibrary"]
        assert list(rows) == [left["id"], restored["id"], right["id"]]
        assert rows[restored["id"]]["proxy"] == ROUTE


async def test_full_library_allows_one_writer_per_snapshot(tmp_path):
    async with Driver(tmp_path, idle_seconds=60) as driver:
        api = API(driver, None)
        records = {
            str(i): {"id": str(i), "name": f"Route {i}", "proxy": dict(ROUTE)}
            for i in range(1000)
        }
        driver.store.data["proxyLibrary"] = records
        with pytest.raises(Error, match="proxy_library_full"):
            await api.dispatch(CREATE, {"name": "Extra", "proxy": ROUTE}, "*", True)
        replies = await asyncio.gather(
            *(
                handle(api, UPDATE, {"id": "500", "name": "Route 500"}, "*", True)
                for _ in range(2)
            )
        )
        assert sorted(status for _, status in replies) == [200, 404]
        (winner,) = [result["data"] for result, status in replies if status == 200]
        (error,) = [result["code"] for result, status in replies if status == 404]
        assert error == "proxy_missing" and winner["id"] != "500"
        expected = list(records)
        expected[500] = winner["id"]
        assert list(driver.store.data["proxyLibrary"]) == expected


async def test_invalid_or_ambiguous_proxy_records_never_mutate_the_vault(tmp_path):
    async with Driver(tmp_path, idle_seconds=60) as driver:
        api = API(driver, None)

        async def send(path, data, status):
            result, actual = await handle(api, path, data, "*", True)
            assert status == actual and result["success"] == (status == 200)
            return result

        first = await send(CREATE, {"name": "QA", "proxy": ROUTE}, 200)
        await send(CREATE, {"name": "Other", "proxy": ROUTE}, 200)
        before = driver.store.file.read_bytes()
        ref = {"proxyId": first["data"]["id"]}
        edit = {"id": ref["proxyId"], "name": "New"}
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
        await send(UPDATE, {**edit, "name": "OTHER "}, 409)
        await send(UPDATE, {**edit, "id": "missing"}, 404)
        for data in (
            {"name": "Missing ID", "proxy": ROUTE},
            {"id": edit["id"]},
            {**edit, "name": "  "},
            {**edit, "typo": True},
            {**edit, "proxy": None},
            {**edit, "proxy": dict(ROUTE, password="")},
            {**edit, "profileId": "missing"},
            {**edit, "revision": "missing"},
            {**edit, "proxy": ROUTE, "profileId": "missing", "revision": "bad"},
        ):
            await send(UPDATE, data, 400)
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
    async with Driver(tmp_path, idle_seconds=60) as driver:
        api = API(driver, None)

        async def send(path, data):
            return await api.dispatch(path, data, "*", True)

        item = await send(CREATE, {"name": "One", "proxy": ROUTE})
        before = driver.store.data["proxyLibrary"]
        with monkeypatch.context() as collision:
            collision.setattr("boringbrowser.proxy_library.new_id", lambda: item["id"])
            with pytest.raises(Error, match="operation_failed"):
                await send(UPDATE, {"id": item["id"], "name": "Same ID"})
            assert driver.store.data["proxyLibrary"] is before

        def fail():
            raise OSError("synthetic save failure")

        monkeypatch.setattr(driver.store, "save", fail)
        with pytest.raises(OSError):
            await send(REMOVE, {"id": item["id"]})
        with pytest.raises(OSError):
            await send(CREATE, {"name": "Two", "proxy": ROUTE})
        with pytest.raises(OSError):
            await send(UPDATE, {"id": item["id"], "name": "Renamed"})
        assert driver.store.data["proxyLibrary"] is before
        assert (await send(META, {}))["proxies"] == [item]


@pytest.mark.parametrize(
    "change",
    [{"remark": "new"}, {"proxy": {**ROUTE, "password": "changed-test-value"}}],
)
async def test_editor_snapshots_reject_stale_profile_data(tmp_path, change):
    async with Driver(tmp_path, idle_seconds=60) as driver:
        api = API(driver, None)
        env = await api.dispatch(PROFILE, {"proxy": ROUTE}, "*", True)
        entry = await api.dispatch(
            CREATE, {"name": "Original", "proxy": ROUTE}, "*", True
        )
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
            (UPDATE, {**copy, "id": entry["id"]}),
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
