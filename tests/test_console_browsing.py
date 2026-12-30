# SPDX-License-Identifier: GPL-3.0-only
"""Sparse console updates on stopped profiles. No browser or HTTP server."""

from copy import deepcopy

import pytest

from boringbrowser import Driver, Error
from boringbrowser.api import API
from boringbrowser.settings import Store

PATH = "/v1/console/browsing"
FLAGS = (
    "muteAudio",
    "limitAutoplay",
    "blockMedia",
    "blockNotifications",
    "memorySaver",
    "blockTranslation",
    "blockPasswordPrompt",
    "disableGpu",
    "blockImages",
)
KEEP = {"blockCamera": True, "doNotTrack": True}


@pytest.fixture
async def api(tmp_path):
    async with Driver(tmp_path, idle_seconds=60) as driver:
        driver.configure(
            name="Saved",
            browsing={
                **KEEP,
                "muteAudio": True,
                "blockImages": True,
                "imageLimitKiB": 32,
            },
            startup={"clearCookies": True},
            account={"username": "synthetic", "password": "private"},
            proxy={
                "server": "http://proxy.test:80",
                "username": "test",
                "password": "fixture",
            },
        )
        driver.configure(name="Defaults")
        yield API(driver, None)


async def selection(api):
    state = await api.dispatch("/v1/console/sync", {}, "*", True)
    return [{"id": p["id"], "revision": p["revision"]} for p in state["environments"]]


async def send(api, items, browsing):
    return await api.dispatch(PATH, {"items": items, "browsing": browsing}, "*", True)


@pytest.mark.parametrize("scope,admin", [("*", False), (["default"], True)])
async def test_full_admin_required(api, scope, admin):
    data = {"items": await selection(api), "browsing": {"muteAudio": True}}
    with pytest.raises(Error, match="forbidden"):
        await api.dispatch(PATH, data, scope, admin)


async def test_only_changed_profiles_are_replaced_once(api, tmp_path):
    store = api.driver.store
    first, second = items = await selection(api)
    expected = deepcopy(store.data)
    saved = store.data["profiles"][first["id"]]
    rev = store.revision
    assert await send(api, items, {"muteAudio": True}) == {"updated": 1}
    expected["profiles"][second["id"]]["browsing"] = {"muteAudio": True}
    assert store.data["profiles"][first["id"]] is saved
    assert store.data == Store(tmp_path).data == expected
    assert store.revision == rev + 1
    fresh = await selection(api)
    assert fresh[0] == first and fresh[1] != second
    unchanged = store.file.read_bytes()
    with pytest.raises(Error, match="profile_changed"):
        await send(api, items, {"muteAudio": True})
    assert await send(api, fresh, {"muteAudio": True}) == {"updated": 0}
    assert store.revision == rev + 1 and store.file.read_bytes() == unchanged
    assert await send(api, fresh, {"muteAudio": False}) == {"updated": 2}
    assert store.data["profiles"][first["id"]]["browsing"] == {
        **KEEP,
        "blockImages": True,
        "imageLimitKiB": 32,
    }


async def test_selected_switches_are_independent_of_other_permissions(api):
    store = api.driver.store
    for enabled in (True, False):
        flags = dict.fromkeys(FLAGS, enabled)
        expected = deepcopy(store.data)
        a, b = expected["profiles"].values()
        a["browsing"] = {**KEEP, **flags} if enabled else KEEP
        b["browsing"] = flags if enabled else {}
        rev = store.revision
        assert await send(api, await selection(api), flags) == {"updated": 2}
        assert store.data == expected and store.revision == rev + 1
        assert flags == dict.fromkeys(FLAGS, enabled)


@pytest.mark.parametrize(
    "policy,expected",
    [
        ({"blockImages": True}, {"blockImages": True}),
        ({"blockImages": True, "imageLimitKiB": 0}, {"blockImages": True}),
        (
            {"blockImages": True, "imageLimitKiB": 2097151},
            {"blockImages": True, "imageLimitKiB": 2097151},
        ),
        ({"blockImages": False}, {}),
        ({"blockImages": False, "imageLimitKiB": 0}, {}),
    ],
)
async def test_image_policy_replaces_the_old_threshold(api, policy, expected):
    first, second = await selection(api)
    assert await send(api, [first], policy) == {"updated": 1}
    profiles = api.driver.store.data["profiles"]
    assert profiles[first["id"]]["browsing"] == {**KEEP, "muteAudio": True, **expected}
    assert "browsing" not in profiles[second["id"]]


async def test_bad_or_out_of_scope_fields_cannot_be_applied(api):
    items = await selection(api)
    store = api.driver.store
    rev = store.revision
    for patch in (
        None,
        [],
        {},
        {"imageLimitKiB": 0},
        {"imageLimitKiB": 2},
        *(
            {"diskCacheMiB": n, "muteAudio": True}
            for n in (-1, 2048, True, False, 1.5, "64", None)
        ),
        {"blockImages": False, "imageLimitKiB": 1},
        *(
            {"blockImages": True, "imageLimitKiB": n}
            for n in (-1, 2097152, True, False, 1.5, "42", None)
        ),
        *({flag: 1} for flag in FLAGS),
        *(
            {"muteAudio": True, key: True}
            for key in (
                "account",
                "proxy",
                "startup",
                "clearCookies",
                "password",
                "fingerprint",
                "doNotTrack",
                "blockCamera",
                "blockClipboard",
                "blockLocation",
                "blockMicrophone",
            )
        ),
    ):
        with pytest.raises(Error, match="invalid_browsing"):
            await send(api, items, patch)
    for extra in ({"id": "env"}, {"proxy": {}}, {"catalogRevision": ""}):
        with pytest.raises(Error, match="invalid_request"):
            await api.dispatch(
                PATH,
                {"items": items, "browsing": {"muteAudio": True}, **extra},
                "*",
                True,
            )
    assert rev == store.revision and items == await selection(api)


@pytest.mark.parametrize(
    "conflict,code",
    [
        ("busy", "environment_busy"),
        ("hidden", "profile_changed"),
        ("missing", "not_found"),
        ("duplicate", "invalid_request"),
        ("extra", "invalid_request"),
        ("unreviewed", "invalid_request"),
    ],
)
async def test_last_item_conflict_leaves_the_whole_selection_intact(
    api, conflict, code
):
    items = await selection(api)
    ident = items[-1]["id"]
    if conflict == "hidden":
        api.driver.configure(ident, account={"password": "changed"})
    elif conflict == "missing":
        items[-1]["id"] = "gone"
    elif conflict == "duplicate":
        items.append(items[0])
    elif conflict == "extra":
        items[-1]["proxy"] = {}
    elif conflict == "unreviewed":
        del items[-1]["revision"]
    else:
        api.driver.running[ident] = object()
    store = api.driver.store
    old = deepcopy(store.data)
    original = store.file.read_bytes()
    try:
        with pytest.raises(Error, match=code):
            await send(api, items, {"memorySaver": True})
        assert store.data == old and store.file.read_bytes() == original
    finally:
        api.driver.running.pop(ident, None)


async def test_batch_limit_and_failed_write_rollback(api, monkeypatch):
    store = api.driver.store
    template = list(store.data["profiles"].values())[-1]
    profiles = store.data["profiles"] = {
        str(i): {**template, "id": str(i), "seq": i + 1} for i in range(101)
    }
    store.data["seq"] = len(profiles)
    items = await selection(api)
    patch = {"memorySaver": True}
    rev = store.revision
    for invalid in (None, {}, [], items):
        with pytest.raises(Error, match="invalid_request"):
            await send(api, invalid, patch)

    def fail():
        raise OSError("synthetic full disk")

    with monkeypatch.context() as broken:
        broken.setattr(store, "save", fail)
        with pytest.raises(OSError):
            await send(api, items[:100], patch)
    assert store.revision == rev and store.data["profiles"] is profiles
    assert items == await selection(api)
    assert await send(api, items[:100], patch) == {"updated": 100}
    assert store.revision == rev + 1


async def test_disk_cache_target_and_reset_leave_image_policy_untouched(api, tmp_path):
    store = api.driver.store
    initial = deepcopy(store.data)
    items = await selection(api)
    assert await send(api, items, {"diskCacheMiB": 64}) == {"updated": 2}
    changed = deepcopy(initial)
    for item in items:
        changed["profiles"][item["id"]].setdefault("browsing", {})["diskCacheMiB"] = 64
    assert store.data == changed
    version = store.revision
    with pytest.raises(Error, match="profile_changed"):
        await send(api, items, {"diskCacheMiB": 0})
    current = await selection(api)
    assert await send(api, current, {"diskCacheMiB": 64}) == {"updated": 0}
    assert store.revision == version
    assert await send(api, current, {"diskCacheMiB": 0}) == {"updated": 2}
    for item in items:
        initial["profiles"][item["id"]].setdefault("browsing", {})
    assert store.data == Store(tmp_path).data == initial
