# SPDX-License-Identifier: GPL-3.0-only
"""The isolated Linux desktop worker runs this under xvfb-run."""

import os
import sys
import tempfile
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from boringbrowser import Driver
from boringbrowser.server import frontend, supervise

pytestmark = pytest.mark.skipif(
    os.getenv("BB_TEST_DESKTOP") != "1" or sys.platform != "linux",
    reason="Requires an isolated Linux desktop",
)


async def bounds(session):
    cdp = await session.context.new_cdp_session(session.page)
    try:
        return (await cdp.send("Browser.getWindowForTarget"))["bounds"]
    finally:
        await cdp.detach()


async def test_two_x11_windows_and_scope(tmp_path):
    async with Driver(tmp_path / "desktop") as driver:
        native = (await driver.displays())[0]
        assert native["source"] == "x11" and not driver.running
        assert native["colorDepth"] > 0 and native["workArea"]["width"] > 0
        first = driver.configure(name="first")
        second = driver.configure(name="second")
        async with (
            await driver.launch(first, headed=True) as a,
            await driver.launch(second, headed=True) as b,
        ):
            screen = (await driver.displays())[0]
            assert screen["source"] == "cdp" and screen["isPrimary"]
            if native["bounds"] == screen["bounds"] and screen["scaleFactor"] == 1:
                assert native["id"] == screen["id"]
            area = screen["workArea"]
            original = await bounds(b)
            box = dict(
                type="box", width=600, height=360, col=2, startX=8, startY=8, spaceX=8
            )
            await driver.arrange_windows(**box, screenId=screen["id"], ids=[first])
            assert await bounds(b) == original
            result = await driver.arrange_windows(**box)
            for i, s in enumerate((a, b)):
                actual = await bounds(s)
                assert actual["left"] == area["x"] + 8 + 608 * i
                assert actual["top"] == area["y"] + 8
                assert (actual["width"], actual["height"]) == (600, 360)
                actual.pop("windowState")
                assert result["windows"][i] == {"id": s.env, **actual}
            await driver.arrange_windows(seqlist=[], flexible=True)
            assert (await bounds(a))["left"] != (await bounds(b))["left"]


async def test_loopback_api_respects_group_scope_and_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("BB_DESKTOP", "1")
    keys = {"alpha": ["default"], "beta": ["second"], "both": "*"}
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        socket = Path(tmp) / "bb.sock"
        async with (
            supervise(tmp_path, socket, keys, port=0) as api,
            TestClient(
                TestServer(frontend(socket, desktop=True), host="127.0.0.1")
            ) as client,
            TestClient(TestServer(frontend(socket), host="127.0.0.1")) as other,
        ):

            async def call(path, data, key="alpha", expected=None):
                async with client.post(
                    path, json=data, headers={"X-Api-Key": key}
                ) as response:
                    payload = await response.json()
                    assert response.status == 200, payload
                    if expected:
                        assert (
                            payload["success"] is False and payload["code"] == expected
                        )
                        return
                    assert payload["success"], payload
                    return payload["data"]

            # A regular or incorrectly exposed gateway cannot use this desktop.
            async with other.post(
                "/health",
                json={},
                headers={"X-Internal-Desktop": "1", "X-Api-Key": "alpha"},
            ) as response:
                assert response.status == 403
            assert (await client.post("/health", json={})).status == 401
            await call("/alldisplays", {}, expected="no_desktop_window")
            driver = api.driver
            native = (await call("/alldisplays", {}, "both"))[0]
            assert native["source"] == "x11" and not driver.running
            await call("/alldisplays", {}, "beta", expected="no_desktop_window")
            driver.store.data["groups"]["second"] = "Secondary"
            first = driver.configure(name="A")
            second = driver.configure(name="B", groupId="second")
            hidden = driver.configure(name="C", mode="temporary")
            a = await call("/browser/open", {"id": first})
            b = await call("/v1/start", {"id": second}, "beta")
            c = await call("/browser/open", {"id": hidden, "args": ["--headless=new"]})
            assert a["headed"] and b["headed"] and not c.get("headed")
            screen = (await call("/alldisplays", {}))[0]
            assert screen["source"] == "cdp"
            assert set(screen) == set(native)
            box = dict(
                type="box",
                width=540,
                height=320,
                col=2,
                screenId=screen["id"],
                startX=12,
                startY=14,
            )
            before = [await bounds(driver.running[p]) for p in (first, second)]
            for disallowed in (second, hidden):
                await call(
                    "/windowbounds",
                    {**box, "ids": [first, disallowed]},
                    expected="not_found",
                )
            assert before == [await bounds(driver.running[p]) for p in (first, second)]
            placed = await call("/windowbounds", box)
            assert [w["id"] for w in placed["windows"]] == [first]
            assert before[1] == await bounds(driver.running[second])
            diagonal = await call(
                "/windowbounds",
                {
                    **box,
                    "type": "diagonal",
                    "offsetX": 20,
                    "offsetY": 40,
                    "orderBy": "desc",
                },
                "both",
            )
            assert [w["id"] for w in diagonal["windows"]] == [second, first]
            assert diagonal["windows"][1]["left"] - diagonal["windows"][0]["left"] == 20
            flex = await call("/windowbounds/flexable", {"seqlist": []}, "beta")
            assert [w["id"] for w in flex["windows"]] == [second]
            assert (await call("/browser/close/all", {}))["closed"] == 2
            assert list(driver.running) == [second]
            assert (await call("/browser/close/all", {}, "beta"))["closed"] == 1
