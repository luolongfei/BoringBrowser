# SPDX-License-Identifier: GPL-3.0-only
"""Real Chromium, a loopback relay and one in-memory document."""

import asyncio
import tempfile
from pathlib import Path

import pytest
from aiohttp.test_utils import TestServer

from boringbrowser import Client, Error
from boringbrowser.server import frontend, supervise


async def page_session(link):
    targets = (await link.send("Target.getTargets"))["targetInfos"]
    (page,) = [t["targetId"] for t in targets if t["type"] == "page"]
    reply = await link.send(
        "Target.attachToTarget", {"targetId": page, "flatten": True}
    )
    return reply["sessionId"]


async def detached(instance):
    # The relay may still be releasing its upstream after the client closes.
    async with asyncio.timeout(3):
        while instance.connections:
            await asyncio.sleep(0.01)


async def test_cdp_resident_reconnect_and_temporary_exit(monkeypatch):
    monkeypatch.delenv("BB_TLS_CERT", raising=False)
    with tempfile.TemporaryDirectory(prefix="bb-cdp-", dir="/tmp") as directory:
        root = Path(directory)
        sock = root / "run" / "driver.sock"
        async with (
            supervise(root, sock, {"demo": "*"}, port=0) as service,
            TestServer(frontend(sock)) as server,
            Client(server.make_url("/"), "demo") as api,
        ):
            env = (await api.create(name="Local CDP", mode="resident"))["id"]
            async with api.cdp_task(env, headed=False) as first:
                instance = service.driver.running[env]
                with pytest.raises(Error, match="instance_busy"):
                    await api.connect(env)
                with pytest.raises(Error, match="environment_busy"):
                    await api.launch(env, wait_ms=0)
                # A rejected command should leave this connection usable.
                with pytest.raises(Error, match="cdp_command_failed"):
                    await first.send("Fixture.unknown")
                sid = await page_session(first)
                tree = await first.send("Page.getFrameTree", session_id=sid)
                await first.send(
                    "Page.setDocumentContent",
                    {
                        "frameId": tree["frameTree"]["frame"]["id"],
                        "html": "<p id=marker>resident</p>",
                    },
                    session_id=sid,
                )

            await detached(instance)
            ticket = await api.connect(env, instance_id=first.info["instanceId"])
            async with api.attach_cdp(ticket) as again:
                result = await again.send(
                    "Runtime.evaluate",
                    {
                        "expression": "document.getElementById('marker').textContent",
                        "returnByValue": True,
                    },
                    session_id=await page_session(again),
                )
                assert result["result"]["value"] == "resident"

            await detached(instance)
            assert "ws" in ticket  # Replay the original ticket.
            with pytest.raises(Error, match="cdp_connect_failed"):
                async with api.attach_cdp(ticket):
                    pytest.fail("a used ticket was accepted")
            assert service.driver.running[env] is instance
            await api.stop(first)
            async with api.cdp_task(env, mode="temporary", headed=False) as fresh:
                with pytest.raises(Error, match="instance_changed"):
                    await api.stop(first)
                assert (await fresh.checkpoint())["state"] == "running"
            assert not await api.instances()
            assert not list(root.glob("bb-*"))
