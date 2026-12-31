# SPDX-License-Identifier: GPL-3.0-only
"""One sandboxed Chromium at a time, using only a synthetic loopback page."""

import asyncio
import json
import tempfile
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from boringbrowser.server import frontend, supervise


async def test_registered_rpa_click_and_stop_after_http_restart(monkeypatch):
    async def page(_):
        return web.Response(
            content_type="text/html",
            text="""<!doctype html><title>Start</title>
            <button data-testid="show" onclick="document.title='Done';
              document.querySelector('output').hidden=false">Show</button>
            <output data-testid="done" hidden>ok</output>""",
        )

    async def request(http, path, task, key="qa", **options):
        async with http.post(
            path, json={"id": task, **options}, headers={"X-Api-Key": key}
        ) as reply:
            return await reply.json()

    site = web.Application()
    site.router.add_get("/", page)
    keys = {"qa": ["default"], "outside": ["elsewhere"]}
    with tempfile.TemporaryDirectory(prefix="bb-rpa-", dir="/tmp") as directory:
        root = Path(directory)
        sock = root / "run" / "driver.sock"
        async with (
            TestServer(site, host="127.0.0.1") as server,
            supervise(root, sock, keys, port=0) as service,
        ):
            profile = service.driver.configure(mode="temporary")
            base = {"browserId": profile, "url": str(server.make_url("/"))}
            monkeypatch.setenv(
                "BB_RPA_TASKS",
                json.dumps(
                    {
                        "check": {
                            **base,
                            "steps": [
                                {"click": "show"},
                                {"waitFor": "done"},
                                {"assertTitle": "Done"},
                            ],
                        },
                        "hold": {**base, "steps": [{"waitFor": "absent"}]},
                    }
                ),
            )
            async with TestClient(TestServer(frontend(sock))) as http:
                reply = await request(http, "/rpa/run", "check")
                assert reply["success"] and reply["data"]["state"] == "running"
                async with asyncio.timeout(20):
                    while True:
                        status = await request(http, "/v1/rpa/status", "check")
                        if status["data"]["state"] != "running":
                            break
                        await asyncio.sleep(0.025)
                assert status["data"] == {**reply["data"], "state": "completed"}
                assert not service.driver.running
                run = await request(http, "/rpa/run", "hold")
                assert run["success"] and run["data"]["state"] == "running"

            async with TestClient(TestServer(frontend(sock))) as http:
                denied = await request(http, "/rpa/stop", "hold", "outside")
                assert not denied["success"] and denied["code"] == "not_found"
                assert await request(http, "/v1/rpa/status", "hold") == run
                stale = await request(
                    http, "/rpa/stop", "hold", ifRunId=reply["data"]["runId"]
                )
                assert not stale["success"] and stale["code"] == "instance_changed"
                assert await request(http, "/v1/rpa/status", "hold") == run
                stopped = await request(
                    http, "/rpa/stop", "hold", ifRunId=run["data"]["runId"]
                )
                assert stopped["data"] == {**run["data"], "state": "stopped"}
            assert not service.driver.running and not list(root.glob("bb-*"))
