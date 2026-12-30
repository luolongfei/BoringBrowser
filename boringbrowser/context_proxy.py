# SPDX-License-Identifier: GPL-3.0-only
"""Keep inherited HTTP proxy authentication on the driver side of CDP."""

import asyncio
import json
from collections import deque
from contextlib import suppress

from aiohttp import ClientError, WSMsgType
from yarl import URL


def clean_event(wire):
    """Drop proxy authentication headers from browser-to-client CDP events.

    Network events can carry raw wire headers after Chromium answered a 407.
    Never modify origin authorization, page data, response bodies or commands.
    """
    if (
        "headers" not in wire and "Headers" not in wire
    ) or "proxy-authorization" not in wire.lower():
        return wire
    event = json.loads(wire)
    method = event.get("method", "")
    params = event.get("params", {})
    if method == "Target.receivedMessageFromTarget":
        params["message"] = clean_event(params["message"])
    elif method.startswith(("Network.", "Fetch.")):
        for record in (params, params.get("request"), params.get("response")):
            if not isinstance(record, dict):
                continue
            for field in ("headers", "requestHeaders"):
                headers = record.get(field)
                if isinstance(headers, dict):
                    record[field] = {
                        k: v
                        for k, v in headers.items()
                        if k.lower() != "proxy-authorization"
                    }
            for field in ("headersText", "requestHeadersText"):
                if isinstance(record.get(field), str):
                    record[field] = "".join(
                        line
                        for line in record[field].splitlines(keepends=True)
                        if line.partition(":")[0].strip().lower()
                        != "proxy-authorization"
                    )
    else:
        return wire
    return json.dumps(event, separators=(",", ":"))


def _origin(address):
    parsed = URL(address)
    # CDP omits the default port, whereas a saved route always supplies one.
    return parsed.scheme, parsed.raw_host, parsed.port


def for_session(client, session):
    proxy = getattr(session, "proxy", None)
    if not proxy or not proxy.get("username"):
        return None
    origin = _origin(proxy["server"])
    if origin[0] not in ("http", "https"):
        return None
    return InheritedAuth(client, session.endpoint, origin, proxy)


class InheritedAuth:
    """Observe successful new contexts, never assume all targets use one route.

    Chromium inherits the process proxy, but the external Playwright process
    has no access to its login. One private CDP connection handles challenges
    only while this peer has contexts created without a proxy override.
    """

    def __init__(self, client, endpoint, origin, proxy):
        self.client, self.endpoint = client, endpoint
        self.origin, self.proxy = origin, proxy
        self.pending = {}
        self.contexts = set()
        self.peers = {}
        self.worker = None

    def request(self, wire):
        if self.peers and "Fetch.continueWithAuth" in wire:
            command = json.loads(wire)
            peer = self.peers.get(command.get("sessionId"))
            if peer and command.get("method") == "Fetch.continueWithAuth":
                _, _, pending = peer
                params = command["params"]
                action = pending.pop(params["requestId"], None)
                if (
                    action
                    and params["authChallengeResponse"].get("response") == "Default"
                ):
                    params["authChallengeResponse"] = self._reply(action)
                    return json.dumps(command, separators=(",", ":"))
            return wire
        if (
            "Target.createBrowserContext" not in wire
            and "Target.disposeBrowserContext" not in wire
        ):
            return wire
        command = json.loads(wire)
        method = command.get("method")
        params = command.get("params", {})
        key = command.get("sessionId"), command["id"]
        if key in self.pending or len(self.pending) >= 128:
            raise ValueError("invalid_context_request")
        if method == "Target.createBrowserContext" and "proxyServer" not in params:
            self.pending[key] = None
        if (
            method == "Target.disposeBrowserContext"
            and params.get("browserContextId") in self.contexts
        ):
            self.pending[key] = params["browserContextId"]
        return wire

    async def response(self, wire):
        if not self.pending and (
            not self.contexts
            or not (
                "Target.attachedToTarget" in wire
                or "Target.detachedFromTarget" in wire
                or "Fetch.authRequired" in wire
            )
        ):
            return
        response = json.loads(wire)
        method = response.get("method")
        params = response.get("params", {})
        if method == "Target.attachedToTarget":
            context = params["targetInfo"].get("browserContextId")
            if context in self.contexts:
                self.peers[params["sessionId"]] = (context, deque(maxlen=256), {})
            return
        if method == "Target.detachedFromTarget":
            self.peers.pop(params["sessionId"], None)
            return
        if method == "Fetch.authRequired":
            # A client using route() or site auth may own Fetch first. Only
            # answer its Default for a real proxy challenge from Chromium on
            # the same session and request. Never keep request content here.
            peer = self.peers.get(response.get("sessionId"))
            if peer:
                _, attempts, pending = peer
                action = self._action(params, attempts)
                if action != "Default":
                    if len(pending) >= 256:
                        pending.pop(next(iter(pending)))
                    pending[params["requestId"]] = action
            return
        key = response.get("sessionId"), response.get("id")
        if key not in self.pending:
            return
        closing = self.pending.pop(key)
        if "result" not in response:
            return
        if closing:
            self.contexts.discard(closing)
            self.peers = {k: v for k, v in self.peers.items() if v[0] != closing}
            if not self.contexts:
                await self.close()
        elif context := response["result"].get("browserContextId"):
            self.contexts.add(context)
            # Arm before returning the ID, including the first newPage().
            if self.worker is None or self.worker.done():
                ready = asyncio.Event()
                self.worker = asyncio.create_task(self._listen(ready))
                async with asyncio.timeout(10):
                    await ready.wait()
                if self.worker.done():
                    raise ConnectionError("context_proxy_unavailable")

    async def close(self):
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
            self.worker = None

    def _action(self, event, attempts):
        challenge = event["authChallenge"]
        if challenge.get("source") != "Proxy":
            return "Default"
        request = event["requestId"]
        with suppress(ValueError):
            if _origin(challenge["origin"]) == self.origin and request not in attempts:
                attempts.append(request)
                return "ProvideCredentials"
        return "CancelAuth"

    def _reply(self, action):
        if action == "ProvideCredentials":
            return {
                "response": action,
                "username": self.proxy["username"],
                "password": self.proxy["password"],
            }
        return {"response": action}

    def _challenge(self, event, attempts):
        return self._reply(self._action(event, attempts))

    async def _listen(self, ready):
        try:
            async with self.client.ws_connect(
                self.endpoint, max_msg_size=64 * 1024**2
            ) as socket:
                await self._run(socket, ready)
        except (ClientError, ConnectionError, TimeoutError):
            # A detached session cannot answer a challenge. Never retry direct.
            pass
        finally:
            ready.set()

    async def _run(self, socket, ready):
        sequence = 0
        attempts = {}

        async def send(method, target=None, **params):
            nonlocal sequence
            sequence += 1
            msg = {"method": method, "id": sequence, "params": params}
            if target:
                msg["sessionId"] = target
            await socket.send_json(msg)

        await send(
            "Target.setAutoAttach",
            autoAttach=True,
            flatten=True,
            waitForDebuggerOnStart=True,
            filter=[
                {"type": kind}
                for kind in ("page", "iframe", "service_worker", "shared_worker")
            ],
        )
        async for msg in socket:
            if msg.type != WSMsgType.TEXT:
                break
            obj = msg.json()
            if obj.get("id") == 1:
                if "error" in obj:
                    return
                ready.set()
            method = obj.get("method")
            target = obj.get("sessionId")
            params = obj.get("params", {})
            if method == "Target.attachedToTarget":
                child = params["sessionId"]
                if params["targetInfo"].get("browserContextId") not in self.contexts:
                    await send("Target.detachFromTarget", target, sessionId=child)
                    continue
                # Bound memory per target without a lifetime cap on challenges.
                attempts[child] = deque(maxlen=256)
                await send("Fetch.enable", child, handleAuthRequests=True)
                if params["waitingForDebugger"]:
                    await send("Runtime.runIfWaitingForDebugger", child)
            elif method == "Target.detachedFromTarget":
                attempts.pop(params["sessionId"], None)
            elif method == "Fetch.requestPaused":
                await send(
                    "Fetch.continueRequest", target, requestId=params["requestId"]
                )
            elif method == "Fetch.authRequired" and target in attempts:
                await send(
                    "Fetch.continueWithAuth",
                    target,
                    requestId=params["requestId"],
                    authChallengeResponse=self._challenge(params, attempts[target]),
                )
