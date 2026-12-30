# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the console against two real Chromium startup tabs without a server."""

import asyncio

import pytest

from boringbrowser import Driver, Error
from boringbrowser.api import API


async def red_minus_blue(page, snapshot):
    # Decode inside Chromium. Compare a background pixel away from the input
    # so font differences and JPEG rounding do not affect the assertion.
    return await page.evaluate(
        """async data => {
            const image = new Image();
            image.src = 'data:image/jpeg;base64,' + data;
            await image.decode();
            const ctx = document.createElement('canvas').getContext('2d');
            ctx.drawImage(image, 0, 0);
            const [r, g, b] = ctx.getImageData(4, 4, 1, 1).data;
            return r - b;
        }""",
        snapshot["image"],
    )


async def test_view_and_control_second_startup_tab(tmp_path, monkeypatch):
    # Let the driver create its startup tabs. Keep both documents on about:blank.
    async def document(page, url, proxied):
        color = url.rsplit("/", 1)[1]
        assert not proxied and color in ("red", "blue")
        await page.set_content(
            f"<body style='margin:0;background:{color}'>"
            "<input style='position:fixed;left:25%;top:25%;width:50%;height:50%'>"
        )

    monkeypatch.setattr("boringbrowser.driver._open_start_page", document)
    async with Driver(tmp_path) as driver:
        env = driver.configure(
            mode="temporary",
            policy="fixed",
            size=[640, 480],
            urls=["http://127.0.0.1/red", "http://127.0.0.1/blue"],
        )
        api = API(driver, None)
        launched = await api.dispatch("/v1/console/start", {"id": env}, "*", True)
        async with driver.running[env] as s:
            assert launched == s.info() and "ws" not in launched
            first, second = s.context.pages
            assert first.url == second.url == "about:blank"

            async def window(action, **fields):
                body = {"id": env, "instanceId": s.id, **fields}
                return await api.dispatch("/v1/window/" + action, body, "*", True)

            left = await window("snapshot", tabs=True)
            tab = left["tab"]["next"]
            right = await window("snapshot", tabs=True, tabId=tab)
            assert right["tab"]["position"] == 2 and right["tab"]["id"] == tab
            assert await red_minus_blue(first, left) > 180
            assert await red_minus_blue(first, right) < -180
            assert s.page is first

            assert left["operatorOnly"] and right["operatorOnly"]
            manual = await window("request", deferUntilHeartbeat=True)
            assert s.phase == "running"
            with pytest.raises(Error, match="pause_not_confirmed"):
                await window("key", **manual, tabId=tab, key="Enter")
            assert (await window("heartbeat", **manual))["state"] == "paused"
            await window("click", **manual, tabId=tab, x=0.5, y=0.5)
            await window("text", **manual, tabId=tab, text="manual")
            assert await second.input_value("input") == "manual"
            assert await first.input_value("input") == ""
            await window("release", **manual)
            assert s.phase == "running"

            # A program has claimed the same generation. The next handoff must wait.
            await s.checkpoint()
            await second.fill("input", "")
            assert "operatorOnly" not in await window("snapshot", tabs=True)
            lease = await window("request")
            assert s.phase == "pause_requested"
            paused = asyncio.create_task(s.checkpoint())
            try:
                async with asyncio.timeout(3):
                    while s.phase != "paused":
                        await asyncio.sleep(0)
                await window("click", **lease, tabId=tab, x=0.5, y=0.5)
                await window("text", **lease, tabId=tab, text="second only")
                assert await second.input_value("input") == "second only"
                assert await first.input_value("input") == ""
                assert s.page is first
                await second.close()
                with pytest.raises(Error, match="tab_missing"):
                    await window("snapshot", tabs=True, tabId=tab)
                with pytest.raises(Error, match="tab_missing"):
                    await window("text", **lease, tabId=tab, text="stale")
            finally:
                await window("release", **lease)
                await asyncio.wait_for(paused, 3)
            assert s.phase == "running" and s.page is first
            assert await first.input_value("input") == ""
            await s.page.fill("input", "automation")
            assert await first.input_value("input") == "automation"
