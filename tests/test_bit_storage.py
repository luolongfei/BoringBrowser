# SPDX-License-Identifier: GPL-3.0-only
"""Isolated fixtures only. The offline clear path must never read a database."""

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from boringbrowser import Driver, Error
from boringbrowser.api import API
from boringbrowser.server import handle
from boringbrowser.settings import Store

SCOPE = ["default"]
BASE = "/browser/cookies/"
ITEM = {"name": "sample", "value": "one", "path": "/", "domain": "one.test"}


@pytest.fixture
async def api(tmp_path):
    driver = Driver(tmp_path)
    try:
        yield API(driver, relay=None)
    finally:
        driver.running.clear()
        await driver.close()


def stored(api, home, *, group="default"):
    ident = api.driver.configure(groupId=group, startupCookies=[ITEM])
    base = home / "profiles" / ident
    top = base / "Default"
    (top / "Network").mkdir(parents=True)
    (top / "History").write_bytes(b"preserve")
    for folder in (top, top / "Network"):
        for suffix in ("", "-journal", "-shm", "-wal"):
            (folder / ("Cookies" + suffix)).write_bytes(b"test")
        (folder / "Cookies.backup").write_bytes(b"untouched")
    return {"browserId": ident}, top


@pytest.mark.parametrize("options", [{}, {"saveSynced": True}, {"saveSynced": False}])
async def test_offline_clear_is_scoped_and_never_opens_a_database(
    api, tmp_path, options, monkeypatch
):
    ref, folder = stored(api, tmp_path)
    _, other = stored(api, tmp_path)
    real_open = Path.open

    def no_input(path, *args, **kwargs):
        assert not path.name.startswith("Cookies")
        return real_open(path, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "open", no_input)
        assert await api.dispatch(BASE + "clear", ref | options, SCOPE) == {}
        assert await api.dispatch(BASE + "clear", ref | options, SCOPE) == {}
    assert api.driver.pw is None
    expected = ["Cookies.backup", "Network/Cookies.backup"]
    assert (
        sorted(str(i.relative_to(folder)) for i in folder.rglob("Cookies*")) == expected
    )
    assert (folder / "History").read_bytes() == b"preserve"
    assert len(list(other.rglob("Cookies*"))) == 10
    assert not list(tmp_path.glob("bb-cookies-*"))
    p = Store(tmp_path).data["profiles"][ref["browserId"]]
    assert p["startupCookies"] == ([] if options.get("saveSynced", True) else [ITEM])


@pytest.mark.parametrize(
    "extra,scope,expected",
    [
        ({"context": "guest"}, SCOPE, "not_running"),
        ({"instanceId": "former"}, SCOPE, "not_running"),
        ({"saveSynced": 0}, SCOPE, "invalid_request"),
        ({"saveSynced": "false"}, SCOPE, "invalid_request"),
        ({"cookies": []}, SCOPE, "invalid_request"),
        ({}, ["other"], "not_found"),
    ],
)
async def test_stopped_clear_rejects_ambiguous_targets(
    api, tmp_path, extra, scope, expected
):
    ref, folder = stored(api, tmp_path)
    revision = api.driver.store.revision
    with pytest.raises(Error, match=expected):
        await api.dispatch(BASE + "clear", ref | extra, scope)
    assert api.driver.store.revision == revision
    assert len(list(folder.rglob("Cookies*"))) == 10


@pytest.mark.parametrize(
    "what", ["symlink", "hardlink", "directory", "Network", "lock", "busy"]
)
async def test_invalid_storage_keeps_all_cookie_files(api, tmp_path, what):
    ref, folder = stored(api, tmp_path)
    target = folder / "Network" / "Cookies-wal"
    other = tmp_path / "outside"
    other.write_bytes(b"keep")
    if what == "lock":
        (folder.parent / "SingletonLock").symlink_to("unknown")
    elif what == "busy":
        api.driver.running[ref["browserId"]] = SimpleNamespace(phase="starting")
    elif what == "Network":
        target.parent.rename(folder / "saved")
        (folder / "Network").symlink_to(folder / "saved", target_is_directory=True)
    else:
        target.unlink()
        if what == "symlink":
            target.symlink_to(other)
        elif what == "hardlink":
            os.link(other, target)
        else:
            target.mkdir()
    with pytest.raises(
        Error, match="environment_busy|not_running|cache_directory_unavailable"
    ):
        await api.dispatch(BASE + "clear", ref, SCOPE)
    assert other.read_bytes() == b"keep"
    assert (folder / "Cookies").read_bytes() == b"test"
    assert api.driver.store.data["profiles"][ref["browserId"]]["startupCookies"] == [
        ITEM
    ]


@pytest.mark.parametrize("action", ["clear", "delete"])
@pytest.mark.parametrize("when", ["move", "vault"])
async def test_file_and_vault_roll_back_together(
    api, tmp_path, monkeypatch, action, when
):
    first, a = stored(api, tmp_path)
    second, b = stored(api, tmp_path)
    keys = [first["browserId"], second["browserId"]]
    old = Store(tmp_path).data
    if when == "move":
        original = os.rename

        def fail(source, *args, **kw):
            if source in ("Cookies-wal", keys[1]):
                raise OSError("test")
            return original(source, *args, **kw)

        monkeypatch.setattr(os, "rename", fail)
    else:
        monkeypatch.setattr(api.driver.store, "save", Mock(side_effect=OSError("test")))
    with pytest.raises(OSError):
        if action == "clear":
            await api.dispatch(BASE + "clear", first, SCOPE)
        else:
            await api.dispatch("/browser/delete/ids", {"ids": keys}, SCOPE)
    assert old == api.driver.store.data == Store(tmp_path).data
    assert all(len(list(f.rglob("Cookies*"))) == 10 for f in (a, b))
    assert not list(tmp_path.glob("bb-*-*"))


@pytest.mark.parametrize("link", ["profiles", "profile"])
async def test_batch_delete_does_not_follow_links(api, tmp_path, link):
    first, a = stored(api, tmp_path)
    second, b = stored(api, tmp_path)
    keys = [first["browserId"], second["browserId"]]
    folder = tmp_path / "profiles" if link == "profiles" else b.parent
    destination = tmp_path / "saved"
    folder.rename(destination)
    folder.symlink_to(destination, target_is_directory=True)
    with pytest.raises(Error, match="cache_directory_unavailable"):
        await api.dispatch("/browser/delete/ids", {"ids": keys}, SCOPE)
    assert set(Store(tmp_path).data["profiles"]) == set(keys)
    assert all((f / "History").exists() for f in (a, b))


async def test_new_session_files_not_deleted_if_worker_is_cancelled(
    api, tmp_path, monkeypatch
):
    from boringbrowser import profile_files

    ref, folder = stored(api, tmp_path)
    ready = asyncio.Event()
    finish = asyncio.Event()
    original = asyncio.to_thread

    async def hold(operation, *args):
        ready.set()
        await finish.wait()
        return await original(operation, *args)

    monkeypatch.setattr(profile_files.asyncio, "to_thread", hold)
    request = asyncio.create_task(api.dispatch(BASE + "clear", ref, SCOPE))
    await asyncio.wait_for(ready.wait(), timeout=2)
    try:
        assert not (folder / "Cookies").exists()
        (folder / "Cookies").write_bytes(b"new")
        request.cancel()
    finally:
        finish.set()
    with pytest.raises(asyncio.CancelledError):
        await request
    assert (folder / "Cookies").read_bytes() == b"new"
    assert not list(tmp_path.glob("bb-cookies-*"))


async def test_delete_requires_exact_targets(api, tmp_path):
    refs = [stored(api, tmp_path)[0] for _ in range(2)]
    ids = [v["browserId"] for v in refs]
    for params in [
        {"ids": ids, "force": True},
        {"ids": ids, "seq": 1},
        {"ids": [ids[0], "missing"]},
    ]:
        with pytest.raises(Error):
            await api.dispatch("/browser/delete/ids", params, SCOPE)
    assert (await api.dispatch("/browser/delete/ids", {"ids": ids}, SCOPE)) == {}
    assert not list((tmp_path / "profiles").iterdir())
    assert not Store(tmp_path).data["profiles"] and not list(
        tmp_path.glob("bb-delete-*")
    )


async def test_bit_cookie_fields_roundtrip_in_an_authorized_context(api):
    ident = api.driver.configure()
    ctx = AsyncMock()
    other = AsyncMock()
    api.driver.running[ident] = SimpleNamespace(
        phase="running", id="current", contexts={"default": other, "selected": ctx}
    )
    ref = dict(browserId=ident, context="selected", instanceId="current")
    record = dict(
        ITEM,
        secure=True,
        httpOnly=True,
        session=False,
        sameParty=False,
        expires=2000000000,
        sameSite="None",
    )
    ctx.cookies.return_value = [
        {k: v for k, v in record.items() if k not in ("session", "sameParty")}
    ]
    result = await api.dispatch(BASE + "get", ref, SCOPE)
    assert result == [record]
    await api.dispatch(BASE + "set", ref | {"cookies": result}, SCOPE)
    ctx.add_cookies.assert_awaited_once_with(ctx.cookies.return_value)
    await api.dispatch(BASE + "clear", ref | {"saveSynced": False}, SCOPE)
    ctx.clear_cookies.assert_awaited_once()
    assert not other.mock_calls


@pytest.mark.parametrize("kind", ["array", "object", "json"])
async def test_cookie_format_supports_extension_exports(api, kind):
    record = dict(
        ITEM,
        secure=True,
        expirationDate=2000000000,
        hostOnly=True,
        storeId="0",
        sameSite="no_restriction",
        partitionKey={"topLevelSite": "https://top.test", "hasCrossSiteAncestor": True},
    )
    value = {"object": record, "array": [record], "json": json.dumps([record])}[kind]
    rows = await api.dispatch(BASE + "format", {"cookie": value}, SCOPE)
    assert rows == [
        {
            **ITEM,
            "secure": True,
            "sameSite": "None",
            "expires": 2000000000,
            "partitionKey": "https://top.test",
            "_crHasCrossSiteAncestor": True,
        }
    ]
    assert "expirationDate" in record
    assert (
        await api.dispatch(
            BASE + "format",
            {"cookie": [{"domain": "one.test", "name": "sample", "value": "one"}]},
            SCOPE,
        )
    ) == [ITEM]


@pytest.mark.parametrize(
    "bad",
    [
        {"hostOnly": False},
        {"storeId": "other"},
        {"expirationDate": 1, "expires": 2},
        {"partitionKey": {"topLevelSite": "https://top.test", "extra": True}},
        {"sameSite": "no_restriction"},
        {"session": True, "expirationDate": 123},
        {"sameSite": True},
    ],
)
async def test_bad_cookie_export_never_writes_or_logs(api, bad):
    ident = api.driver.configure()
    ctx = AsyncMock()
    api.driver.running[ident] = SimpleNamespace(
        phase="running", id="current", contexts={"default": ctx}
    )
    records = [ITEM, dict(ITEM, **bad)]
    records[1]["value"] = "sample-sensitive"
    for action, body in (
        ("set", {"browserId": ident, "cookies": records}),
        ("format", {"cookie": records}),
    ):
        result, status = await handle(api, BASE + action, body, SCOPE, False)
        assert status == 200 and result["code"] == "invalid_cookies"
        assert "sample-sensitive" not in json.dumps(result)
    assert not ctx.mock_calls


@pytest.mark.parametrize("target", ["/cache/clear", "/cache/clear/exceptExtensions"])
async def test_cache_refuses_external_singleton_lock_for_whole_batch(
    api, tmp_path, target
):
    first, folder = stored(api, tmp_path)
    other, second = stored(api, tmp_path)
    (folder / "Cache").mkdir()
    (second.parent / "SingletonLock").symlink_to("synthetic-owner-123")
    ids = [first["browserId"], other["browserId"]]
    with pytest.raises(Error, match="environment_busy"):
        await api.dispatch(target, {"ids": ids}, SCOPE)
    assert (folder / "Cache").is_dir()
    assert (second.parent / "SingletonLock").is_symlink()
    assert not list(tmp_path.glob("bb-cache-*"))


async def test_duplicate_fields_rejected_by_import_and_formatter(api):
    raw = '[{"domain":"first.test","domain":"second.test","name":"ok","value":"one"}]'
    for path, data in [
        (BASE + "format", {"cookie": raw}),
        ("/browser/add", {"cookie": raw}),
    ]:
        with pytest.raises(Error, match="invalid_cookies"):
            await api.dispatch(path, data, SCOPE)
    assert not api.driver.store.data["profiles"]
