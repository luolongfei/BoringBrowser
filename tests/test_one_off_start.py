# SPDX-License-Identifier: GPL-3.0-only
"""A single navigation cannot edit a saved profile or silently select a different one."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from boringbrowser import Driver, Error
from boringbrowser.api import API

ONCE = "https://example.test/once?part=1,2#here"
ADDRESS = {"ignore_urls": True, "start_url": ONCE}


@pytest.fixture
async def setup(tmp_path, monkeypatch):
    driver = Driver(tmp_path)
    env = driver.configure(
        urls=["https://example.test/saved"], startup={"restoreTabs": True}
    )
    fake = SimpleNamespace(control_source=None, info=lambda: {"id": env})
    launch = AsyncMock(return_value=fake)
    monkeypatch.setattr(driver, "launch", launch)
    api = API(driver, SimpleNamespace(grant=Mock(return_value={})))
    saved = await api.dispatch("/v1/environments/detail", {"id": env}, "*", True)
    try:
        yield api, launch, {"id": env}, saved
    finally:
        await driver.close()


@pytest.mark.parametrize("once", [True, False])
async def test_only_the_current_launch_gets_the_override(setup, once):
    api, launch, ref, saved = setup
    options = ADDRESS if once else {"ignore_urls": True}
    result = await api.dispatch("/v1/start", {**ref, **options}, ["default"])
    launch.assert_awaited_once_with(ref["id"], **options)
    assert result == ref
    assert await api.dispatch("/v1/environments/detail", ref, "*", True) == saved
    await api.dispatch("/v1/start", ref, ["default"])
    launch.assert_awaited_with(ref["id"])


@pytest.mark.parametrize(
    "extra",
    [
        {"start_url": ONCE},
        {"ignore_urls": False, "start_url": ONCE},
        {"ignore_urls": 1, "start_url": ONCE},
        {"ignoreUrls": True, "startUrl": ONCE},
        {"startUrl": ONCE, "ignore_urls": True},
        {"start_url": None, "ignore_urls": True},
        {"start_url": [ONCE], "ignore_urls": True},
    ],
)
async def test_invalid_override_never_opens_the_saved_start_page(setup, extra):
    api, launch, ref, _ = setup
    with pytest.raises(Error, match="invalid_url_override"):
        await api.dispatch("/v1/start", {**ref, **extra}, "*")
    launch.assert_not_awaited()


@pytest.mark.parametrize(
    "url",
    [
        "",
        "file:///tmp/sample",
        "https://a:b@host.test",
        "https://example.test:0",
        "https://example.test:bad/",
        "https://test.invalid/a b",
        "https://example.test/\\run",
        "https://example.test/" + "x" * 4096,
    ],
)
async def test_controls_and_non_web_targets_are_rejected_before_allocation(setup, url):
    api, launch, ref, saved = setup
    for route in ("/v1/start", "/v1/console/start"):
        body = {**ref, "ignore_urls": True, "start_url": url}
        if "console" in route:
            body["revision"] = saved["revision"]
        with pytest.raises(Error, match="^invalid_url$"):
            await api.dispatch(route, body, "*", True)
    launch.assert_not_awaited()


@pytest.mark.parametrize("options", [ADDRESS, {"ignore_urls": True}])
async def test_one_off_console_start_requires_an_unmodified_profile(setup, options):
    api, launch, ref, saved = setup
    path = "/v1/console/start"
    request = {**ref, "revision": saved["revision"], **options}
    for scope, admin in (("*", False), (["default"], True)):
        with pytest.raises(Error, match="forbidden"):
            await api.dispatch(path, request, scope, admin)
    for extra in (
        {"proxy": {}},
        {"wait_ms": 0},
        {"headed": True},
        {"ignore_urls": False},
    ):
        with pytest.raises(Error):
            await api.dispatch(path, {**request, **extra}, "*", True)
    with pytest.raises(Error):
        await api.dispatch(path, {**ref, **options}, "*", True)
    launch.assert_not_awaited()
    assert await api.dispatch(path, request, "*", True) == ref
    launch.assert_awaited_once_with(ref["id"], **options)
    assert launch.return_value.control_source == "operator"
    api.relay.grant.assert_not_called()
    api.driver.configure(ref["id"], name="changed")
    with pytest.raises(Error, match="profile_changed"):
        await api.dispatch(path, request, "*", True)
    assert launch.await_count == 1


async def test_reconnect_cannot_change_the_active_url(setup):
    api, launch, ref, _ = setup
    for extra in (ADDRESS, {"ignore_urls": True}, {"startUrl": ONCE}):
        with pytest.raises(Error, match="invalid_url_override"):
            await api.dispatch("/v1/connect", {**ref, **extra}, "*")
    launch.assert_not_awaited()
    api.relay.grant.assert_not_called()
