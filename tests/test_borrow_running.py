# SPDX-License-Identifier: GPL-3.0-only
"""Borrow a native temporary instance twice through the loopback API."""

import asyncio
import tempfile
from pathlib import Path

from aiohttp.test_utils import TestServer

from boringbrowser import Client
from boringbrowser.server import frontend, supervise


async def test_borrow_running_temporary_browser(monkeypatch):
    monkeypatch.delenv("BB_TLS_CERT", raising=False)
    with tempfile.TemporaryDirectory(prefix="bb-borrow-", dir="/tmp") as directory:
        root = Path(directory)
        sock = root / "run" / "driver.sock"
        async with (
            supervise(root, sock, {"demo": "*"}, port=0) as service,
            TestServer(frontend(sock)) as server,
            Client(server.make_url("/"), "demo") as api,
        ):
            env = (await api.create(name="Borrow", mode="temporary"))["id"]
            # An accidental finish would close a temporary browser.
            async with await service.driver.launch(
                env, headed=False, ignore_urls=True
            ) as owner:
                page = owner.page
                assert page.url == "about:blank"
                await page.set_content('<input id="marker" value="native">')
                (row,) = await api.instances()
                assert (row["id"], row["instanceId"]) == (env, owner.id)

                async def check_returned(value):
                    # The relay releases its upstream after the client disconnects.
                    async with asyncio.timeout(5):
                        while owner.connections:
                            await asyncio.sleep(0.01)
                    assert service.driver.running[env] is owner
                    assert owner.page is page and not page.is_closed()
                    assert await page.input_value("#marker") == value

                async with api.connection(
                    row["id"], instance_id=row["instanceId"]
                ) as session:
                    assert await session.page.input_value("#marker") == "native"
                    await session.page.fill("#marker", "playwright")
                await check_returned("playwright")

                async with api.cdp_connection(
                    row["id"], instance_id=row["instanceId"]
                ) as link:
                    targets = (await link.send("Target.getTargets"))["targetInfos"]
                    (target,) = [t for t in targets if t["type"] == "page"]
                    attached = await link.send(
                        "Target.attachToTarget",
                        {"targetId": target["targetId"], "flatten": True},
                    )
                    await link.send(
                        "Runtime.evaluate",
                        {
                            "expression": "document.querySelector('#marker').value += '-cdp'"
                        },
                        session_id=attached["sessionId"],
                    )
                await check_returned("playwright-cdp")

            assert await api.instances() == []
