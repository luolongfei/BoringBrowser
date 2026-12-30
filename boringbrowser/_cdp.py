# SPDX-License-Identifier: GPL-3.0-only
"""Command-only CDP for a single driver ticket. No Playwright helper process."""

import asyncio
import json
import re
from contextlib import suppress
from urllib.parse import urlsplit

from aiohttp import (
    ClientError,
    ClientSession,
    ClientWSTimeout,
    DummyCookieJar,
    WSMsgType,
)

from ._lifecycle import rollback
from .settings import Error, check

_LIMIT = 64 * 1024**2  # Same upper bound as Relay.
_TICKET = re.compile(r"(?:/[\w.~-]+)*/connect/[A-Za-z0-9_-]{43}", re.ASCII)


def _endpoint(url, secure):
    if not isinstance(url, str) or re.search(r"[\s\\?#\x00-\x1f\x7f]", url):
        return False
    target = urlsplit(url)
    # Docker can advertise driver:8830 separately from api:8831.
    return (
        target.scheme in (("wss",) if secure else ("ws", "wss"))
        and target.hostname
        and target.username is None
        and "%" not in target.netloc
        and not target.netloc.endswith(":")
        and target.port != 0
        and _TICKET.fullmatch(target.path)
        and not {".", ".."}.intersection(target.path.split("/"))
    )


def _once():
    # aiohttp can retry a disconnected GET, including a WebSocket upgrade.
    used = False

    async def request(req, handler):
        nonlocal used
        if used:
            raise ValueError("ticket_consumed")
        used = True
        response = await handler(req)
        if 300 <= response.status < 400:
            response.close()
            raise ValueError("unexpected_redirect")
        return response

    return request


class CDPConnection:
    """One serialized command stream. Events are discarded, never queued."""

    def __init__(self, client, info):
        self._client, self.info = client, info
        self._identity = info._identity
        self._http = self._ws = None
        self._lock = asyncio.Lock()
        self._seq = 0

    async def _open(self):
        generation = self._client._generation
        pending = self._client._opening_cdp
        task = asyncio.create_task(self._handshake(generation))
        done = pending[task] = asyncio.get_running_loop().create_future()
        try:
            # wait() keeps cancellation of the caller distinct from withdrawal
            # of the private handshake task by Client.close().
            await asyncio.wait({task})
            self._client._check_opening(generation)
            task.result()
        except BaseException as primary:
            task.cancel()
            await rollback(asyncio.gather(task, return_exceptions=True), primary)
            await rollback(self._close(), primary)
            raise
        finally:
            # Stop waiting before the caller's own stop/finish or task body.
            pending.pop(task, None)
            done.set_result(None)

    async def _handshake(self, generation):
        url = self.info.pop("ws", None)
        for key in ("http", "httpUrl"):
            self.info.pop(key, None)
        with suppress(ClientError, Error, OSError, ValueError, RuntimeError):
            if _endpoint(url, urlsplit(self._client.url).scheme == "https"):
                async with asyncio.timeout(20):
                    self._http = ClientSession(
                        cookie_jar=DummyCookieJar(),
                        trust_env=False,
                        middlewares=(_once(),),
                    )
                    self._ws = await self._http.ws_connect(
                        url, max_msg_size=_LIMIT, timeout=ClientWSTimeout(ws_close=1)
                    )
                    self._client._check_opening(generation)
                    # The driver rechecks the lease *after* sending HTTP 101.
                    await self.send("Browser.getVersion")
                    return
        # Do not retain a handshake exception containing the ticket.
        raise Error("cdp_connect_failed", 502)

    async def _close(self):
        ws, self._ws = self._ws, None
        http, self._http = self._http, None
        try:
            if ws is not None:
                with suppress(Exception):
                    async with asyncio.timeout(1):
                        await ws.close()
        finally:
            if http is not None:
                await http.close()

    async def resources(self):
        return await self._client.resources(self._identity)

    async def checkpoint(self):
        return await self._client.checkpoint(self._identity)

    async def send(self, method, params=None, *, session_id=None, timeout=30.0):
        """Send once. Timeout in seconds includes waiting for earlier commands."""
        check(isinstance(method, str) and method.strip())
        check(params is None or isinstance(params, dict))
        check(session_id is None or (isinstance(session_id, str) and session_id))
        check(type(timeout) in (int, float) and 0 < timeout <= 3600)
        deadline = asyncio.get_running_loop().time() + timeout
        try:
            async with asyncio.timeout_at(deadline):
                async with self._lock:
                    ws = self._ws
                    check(ws is not None and not ws.closed, "driver_disconnected", 502)
                    self._seq += 1
                    data = {"id": self._seq, "method": method, "params": params or {}}
                    if session_id is not None:
                        data["sessionId"] = session_id
                    wire = json.dumps(data, allow_nan=False, separators=(",", ":"))
                    check(len(wire) <= _LIMIT, "request_too_large", 413)
                    if asyncio.get_running_loop().time() >= deadline:
                        raise TimeoutError
                    try:
                        await ws.send_str(wire)
                        result = await self._reply(ws, session_id, deadline)
                    except BaseException as failure:
                        # Once sent the command may have executed. Never replay
                        # it or let a late reply reach the next caller.
                        await rollback(self._close(), failure)
                        raise
                    check("error" not in result, "cdp_command_failed", 502)
                    return result["result"]
        except TimeoutError:
            failure = Error("request_timeout", 504)
        except (TypeError, ValueError, OverflowError, RecursionError):
            failure = Error("invalid_request")
        except (ClientError, OSError, RuntimeError):
            failure = Error("driver_disconnected", 502)
        raise failure

    async def _reply(self, ws, session_id, deadline):
        loop = asyncio.get_running_loop()
        while loop.time() < deadline:
            msg = await ws.receive()
            check(msg.type == WSMsgType.TEXT, "driver_disconnected", 502)
            try:
                item = json.loads(msg.data)
            except (ValueError, RecursionError):
                item = None
            check(isinstance(item, dict), "invalid_response", 502)
            if "id" not in item and isinstance(item.get("method"), str):
                continue
            check(
                type(item.get("id")) is int
                and item["id"] == self._seq
                and item.get("sessionId") == session_id
                and ("result" in item) != ("error" in item)
                and isinstance(item.get("result", item.get("error")), dict),
                "invalid_response",
                502,
            )
            return item
        raise TimeoutError
