# SPDX-License-Identifier: GPL-3.0-only
"""Compare Python SDK memory for overlapping attachments to isolated resident browsers."""

import argparse
import asyncio
import json
import os
import platform
import re
import secrets
import statistics
import sys
import tempfile
import time
from contextlib import AsyncExitStack
from importlib.metadata import version
from pathlib import Path

from boringbrowser import Client
from boringbrowser.resources import cpu_percent, snapshot

CLOCK = time.perf_counter


class Fixture:
    """Only the two page operations used by this local measurement."""

    def __init__(self, link, session_id):
        self.link = link
        self.session_id = session_id

    @classmethod
    async def create(cls, link):
        targets = await link.send("Target.getTargets")
        (target,) = [
            t["targetId"] for t in targets["targetInfos"] if t["type"] == "page"
        ]
        attached = await link.send(
            "Target.attachToTarget", {"targetId": target, "flatten": True}
        )
        return cls(link, attached["sessionId"])

    async def set_content(self, html):
        tree = await self.link.send("Page.getFrameTree", session_id=self.session_id)
        await self.link.send(
            "Page.setDocumentContent",
            {"frameId": tree["frameTree"]["frame"]["id"], "html": html},
            session_id=self.session_id,
        )

    async def evaluate(self, function, *values):
        # Only the fixed functions and integer markers in this module.
        result = await self.link.send(
            "Runtime.evaluate",
            {
                "expression": f"({function})(...{json.dumps(values)})",
                "returnByValue": True,
                "awaitPromise": True,
            },
            session_id=self.session_id,
        )
        if "exceptionDetails" in result:
            raise RuntimeError("fixture_error")
        return result["result"].get("value")


def ms(duration):
    return round(duration * 1000, 2)


def view():
    pid = os.getpid()
    ticks, pss, _, now = snapshot([pid], memory=True)
    if not ticks or pss is None:
        raise RuntimeError("incomplete_sdk_tree")
    helpers = [i for (i, _) in ticks if i != pid]
    if any(Path(f"/proc/{i}/exe").resolve().name != "node" for i in helpers):
        raise RuntimeError("unexpected_helper")
    return {"sdk_tree_mib": pss, "node_count": len(helpers)}, (ticks, now)


async def worker(data):
    ids, steps = data["ids"], data["steps"]
    result = {"baseline": view()[0]}
    async with AsyncExitStack() as stack:
        client = await stack.enter_async_context(Client(data["url"], data["key"]))
        direct = data["mode"] == "cdp"
        attach_session = client.attach_cdp if direct else client.attach
        scopes = [AsyncExitStack() for _ in ids]
        for scope in scopes:
            await stack.enter_async_context(scope)

        async def attach(i):
            info = await client.connect(ids[i], instance_id=data["instances"][i])
            session = await scopes[i].enter_async_context(attach_session(info))
            if (
                session.info["id"] != ids[i]
                or session.info["instanceId"] != data["instances"][i]
            ):
                raise RuntimeError("wrong_instance")
            return await Fixture.create(session) if direct else session.page

        started = CLOCK()
        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(attach(i)) for i in range(len(ids))]
        pages = [t.result() for t in tasks]
        result["connected_ms"] = ms(CLOCK() - started)
        await asyncio.gather(*(page.set_content(data["page"]) for page in pages))
        await asyncio.gather(
            *(
                page.evaluate("(i) => {root.dataset.marker=String(i)}", i)
                for i, page in enumerate(pages)
            )
        )
        await asyncio.sleep(0.35)
        result["attached"], (begin, before) = view()
        latencies = []

        async def exercise(i, page):
            for tick in range(steps):
                start = CLOCK()
                info = await page.evaluate(
                    "() => {render();return [root.dataset.marker, ticks,root.childElementCount,root.lastChild.textContent]}"
                )
                latencies.append(ms(CLOCK() - start))
                if info != [str(i), tick + 2, 200, f"Row 199 | {(200 + tick) % 100}"]:
                    raise RuntimeError("incorrect_page_state")
                await asyncio.sleep(0.02)

        async with asyncio.TaskGroup() as tg:
            for i, p in enumerate(pages):
                tg.create_task(exercise(i, p))
        result["active"], (end, after) = view()
        result.update(
            completed=len(latencies),
            cpu_percent=cpu_percent(begin, end, after - before),
            elapsed_ms=ms(after - before),
            median_call_ms=round(statistics.median(latencies), 2),
            p95_call_ms=sorted(latencies)[-1 - len(latencies) // 20],
        )
        for scope in scopes[:-1]:
            await scope.aclose()
        if await pages[-1].evaluate("() => [root.dataset.marker,ticks]") != [
            str(len(pages) - 1),
            steps + 1,
        ]:
            raise RuntimeError("sibling_changed")
        result["one_left"] = view()[0]
        await scopes[-1].aclose()
        result["detached"] = view()[0]
        if result["detached"]["node_count"] or result["one_left"]["node_count"] != (
            0 if direct else 1
        ):
            raise RuntimeError("controller_leaked")
        if direct and "playwright" in sys.modules:
            raise RuntimeError("unexpected_playwright_import")
    return result


async def sample(mode, setup):
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-B",
        "-m",
        "tools.client_benchmark",
        "--worker",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(60):
            out, _ = await child.communicate(
                json.dumps(dict(setup, mode=mode)).encode()
            )
        if child.returncode:
            raise RuntimeError(
                "child_failure",
                child.returncode,
                out.decode()[:225] if out.startswith(b"SDK-FAIL") else "",
            )
        result = json.loads(out)
        expected = 0 if mode == "cdp" else len(setup["ids"])
        if result["active"]["node_count"] != expected:
            raise RuntimeError("controller_count")
        return result
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()


async def experiment(args, count):
    from aiohttp.test_utils import TestServer

    from boringbrowser.server import frontend, supervise
    from tools.benchmark import PAGE

    key = secrets.token_urlsafe(32)

    with tempfile.TemporaryDirectory(prefix="bb-client-") as tmp:
        root = Path(tmp)
        sock = root / "driver.sock"
        async with (
            supervise(root, sock, {key: "*"}, port=0) as api,
            TestServer(frontend(sock)) as server,
            Client(server.make_url("/"), key) as client,
        ):
            ids = [
                (await client.create(name=f"fixture-{i}", mode="resident"))["id"]
                for i in range(count)
            ]
            sessions = await asyncio.gather(*(client.launch(id) for id in ids))
            setup = {
                "url": str(server.make_url("/")),
                "key": key,
                "page": PAGE,
                "ids": ids,
                "instances": [s["instanceId"] for s in sessions],
                "steps": args.steps,
            }
            pids = [api.driver.running[i].pid for i in ids]
            if len(set(pids)) != count or None in pids:
                raise RuntimeError("independent_browsers_required")
            browser = api.driver.running[ids[0]].browser.version
            for cycle in range(args.rounds):
                modes = ("playwright", "cdp")
                for mode in modes if cycle % 2 == 0 else reversed(modes):
                    row = {
                        "round": cycle + 1,
                        "mode": mode,
                        "instances": count,
                        "steps": args.steps,
                        "arch": platform.machine(),
                        "playwright": version("playwright"),
                        "chromium": browser,
                    }
                    # document.open() can retain globals. Start a new Document for each arm.
                    await asyncio.gather(
                        *(
                            api.driver.running[env].page.goto("about:blank")
                            for env in ids
                        )
                    )
                    if any(
                        await asyncio.gather(
                            *(
                                api.driver.running[env].page.evaluate(
                                    "typeof ticks !== 'undefined'"
                                )
                                for env in ids
                            )
                        )
                    ):
                        raise RuntimeError("page_not_reset")
                    row.update(await sample(mode, setup))
                    running = api.driver.running
                    if any(
                        running[i].id != s["instanceId"]
                        or running[i].pid != pid
                        or not running[i].browser.is_connected()
                        for i, s, pid in zip(ids, sessions, pids)
                    ):
                        raise RuntimeError("resident_lost")
                    row["browser_pss_mib"] = snapshot(pids, memory=True)[1]
                    row["success"] = count
                    print(json.dumps(row, allow_nan=False), flush=True)
            await asyncio.gather(*(client.stop(s) for s in sessions))
            if api.driver.running:
                raise RuntimeError("resident_leaked")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--counts", nargs="+", type=int, default=[1, 4, 8])
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--steps", type=int, default=40)
    args = parser.parse_args()
    if (
        os.geteuid() == 0
        or not Path("/.dockerenv").is_file()
        or {
            p.name
            for p in Path("/sys/class/net").iterdir()
            if p.is_dir() and int((p / "flags").read_text(), 0) & 1
        }
        != {"lo"}
    ):
        parser.error("Run as non-root in Docker with --network none")
    if args.worker:
        data = json.load(sys.stdin)
        if not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/", data["url"]):
            raise ValueError("localhost_only")
        print(json.dumps(await worker(data), allow_nan=False))
        return
    if (
        not all(1 <= x <= 8 for x in args.counts)
        or not 1 <= args.rounds <= 10
        or not 1 <= args.steps <= 1000
    ):
        parser.error("invalid matrix")
    for count in args.counts:
        await experiment(args, count)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:  # noqa: BLE001 - never expose tickets or URLs in CI
        import traceback

        while isinstance(exc, BaseExceptionGroup):
            exc = exc.exceptions[0]
        frames = traceback.extract_tb(exc.__traceback__)
        where = [(Path(f.filename).stem, f.lineno) for f in frames[-3:]]
        print("SDK-FAIL", type(exc).__name__, where, flush=True)
        raise SystemExit(1) from None
