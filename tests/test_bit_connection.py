# SPDX-License-Identifier: GPL-3.0-only
"""No browser, traffic, host credentials or OS identity needed."""

import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from boringbrowser import Driver, Error, Session
from boringbrowser.api import API
from boringbrowser.server import Relay
from boringbrowser.settings import SIZES

SCOPE = ["default"]


@pytest.fixture
async def api(tmp_path, monkeypatch):
    async def ready(s, *_):
        s.phase = "running"
        s.browser = SimpleNamespace(version="161.0.42.1")

    monkeypatch.setattr(Session, "_open", ready)
    monkeypatch.setattr(Driver, "_ensure_runtime", AsyncMock())
    relay = Relay(public_url="wss://qa.test/")
    async with Driver(tmp_path) as driver:
        try:
            yield API(driver, relay)
        finally:
            if relay._expiry:
                relay._expiry.cancel()


async def test_one_shot_args_cannot_change_saved_settings(api):
    ident = api.driver.configure(browsing={"blockTranslation": True})
    saved = copy.deepcopy(api.driver.store.data)
    args = [
        "--incognito",
        "--headless=new",
        "--disable-notifications",
        "--disable-gpu",
        "--mute-audio",
    ]
    result = await api.dispatch("/browser/open", {"id": ident, "args": args}, SCOPE)
    assert result["mode"] == "temporary" and result["coreVersion"] == "161"
    assert result["browsing"] == dict(
        blockNotifications=True, disableGpu=True, muteAudio=True, blockTranslation=True
    )
    assert result["httpUrl"].startswith("https://qa.test/connect/")
    assert api.driver.store.data == saved
    assert not api.relay._unclaimed
    assert await api.dispatch("/browser/ports", {}, SCOPE) == {ident: "443"}
    assert await api.dispatch("/browser/ports", {}, ["private"]) == {}
    with pytest.raises(Error):
        await api.dispatch("/browser/ports", {"unknown": True}, SCOPE)


@pytest.mark.parametrize(
    "extra",
    [
        {"requireAttachment": 1},
        {"requireAttachment": None},
        {"args": [{}]},
        {"args": ["--disable-notifications=true"]},
        {"args": ["--no-sandbox"]},
        {"args": ["--disable-web-security"]},
        {"args": ["--remote-debugging-port=0"]},
    ],
)
async def test_invalid_open_is_side_effect_free(api, extra):
    ident = api.driver.configure()
    with pytest.raises(Error):
        await api.dispatch("/browser/open", {"id": ident, **extra}, SCOPE)
    assert not api.driver.running and not api.relay.tickets


async def test_failure_to_create_ticket_releases_only_the_new_instance(
    api, monkeypatch
):
    ident = api.driver.configure()
    other = await api.driver.launch(api.driver.configure())
    monkeypatch.setattr(api.relay, "grant", Mock(side_effect=RuntimeError("fixture")))
    with pytest.raises(RuntimeError, match="fixture"):
        await api.dispatch(
            "/browser/open", {"id": ident, "requireAttachment": True}, SCOPE
        )
    assert api.driver.running == {other.env: other}


async def test_preview_requires_its_own_scope_and_preserves_the_profile(
    api, monkeypatch
):
    prefs = {"isIpCreateLanguage": False, "languages": "fr-FR", "doNotTrack": "1"}
    row = await api.dispatch("/browser/add", {"browserFingerPrint": prefs}, SCOPE)
    before = copy.deepcopy(api.driver.store.data)
    preview = "/browser/fingerprint/random"
    sample = Mock(return_value=list(SIZES[0]))
    monkeypatch.setattr("boringbrowser.api.choose_size", sample)
    target = {"browserId": row["id"]}
    for payload, scope in [
        (target, ["elsewhere"]),
        ({}, SCOPE),
        ({"id": row["id"]}, SCOPE),
        (target | {"name": "other"}, SCOPE),
    ]:
        with pytest.raises(Error):
            await api.dispatch(preview, payload, scope)
    sample.assert_not_called()
    assert await api.dispatch(preview, target, SCOPE) == {
        **prefs,
        "size": list(SIZES[0]),
    }
    sample.assert_called_once()
    assert api.driver.store.data == before and not api.driver.running


async def test_explicit_viewport_policy_is_applied_on_each_open(api, monkeypatch):
    ident = api.driver.configure(mode="persistent")
    await api.dispatch(
        "/browser/modify", {"id": ident, "randomFingerprint": True}, SCOPE
    )
    initial = list(api.driver.store.data["profiles"][ident]["size"])
    choose = Mock(side_effect=[list(SIZES[0]), list(SIZES[1])])
    monkeypatch.setattr("boringbrowser.driver.choose_size", choose)
    for index in (0, 1):
        result = await api.dispatch("/browser/open", {"id": ident}, SCOPE)
        assert result["policy"] == "random" and result["size"] == list(SIZES[index])
        await api.dispatch("/browser/close", {"id": ident}, SCOPE)
    await api.dispatch(
        "/browser/modify", {"id": ident, "randomFingerprint": False}, SCOPE
    )
    result = await api.dispatch("/browser/open", {"id": ident}, SCOPE)
    assert result["policy"] == "fixed" and result["size"] == initial
    assert choose.call_count == 2


async def test_preview_can_be_applied_explicitly_as_a_fixed_viewport(api, monkeypatch):
    ident = api.driver.configure(mode="temporary", size=[1024, 768])
    monkeypatch.setattr("boringbrowser.api.choose_size", lambda: [1440, 900])
    selected = await api.dispatch(
        "/browser/fingerprint/random", {"browserId": ident}, SCOPE
    )
    assert api.driver.store.data["profiles"][ident]["size"] == [1024, 768]
    settings = {"browserFingerPrint": selected, "randomFingerprint": False}
    row = await api.dispatch("/browser/modify", {"id": ident, **settings}, SCOPE)
    assert row["size"] == [1440, 900] and not row["randomFingerprint"]
    result = await api.dispatch("/browser/open", {"id": ident}, SCOPE)
    assert result["size"] == row["size"]
    await api.dispatch("/browser/close", {"id": ident}, SCOPE)
    other = await api.dispatch("/browser/add", settings, SCOPE)
    assert other["size"] == result["size"]
    with pytest.raises(Error, match="invalid_size"):
        await api.dispatch(
            "/browser/update/partial",
            {"ids": [ident, other["id"]], "browserFingerPrint": {"size": [1, 1]}},
            SCOPE,
        )
    assert all(
        p["size"] == result["size"] for p in api.driver.store.data["profiles"].values()
    )
