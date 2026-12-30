"""A private supervisor owns browsers and CDP. The restartable HTTP frontend owns neither."""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import secrets
import time
import weakref
from contextlib import asynccontextmanager
from pathlib import Path

from aiohttp import (
    ClientSession,
    WSMsgType,
    web,
)

from . import context_proxy
from .api import API
from .driver import Driver
from .gateway import api_error, desktop_mode, envelope, json_errors
from .gateway import frontend as frontend
from .gateway import secret as secret
from .gateway import tls as tls
from .settings import Error, check, key_id, private_dir


def keyring():
    keys = json.loads(secret("BB_KEYS") or "{}")
    check(isinstance(keys, dict), "invalid_keys")
    for token, groups in keys.items():
        check(
            isinstance(token, str)
            and token.isascii()
            and len(token) >= 24
            and (
                groups == "*"
                or (
                    isinstance(groups, list)
                    and groups
                    and all(key_id(g) for g in groups)
                )
            ),
            "invalid_keys",
        )
    return keys


def scope_for(keys, token):
    if token.isascii():
        for k, groups in keys.items():
            if secrets.compare_digest(k, token):
                return groups
    raise Error("unauthorized", 401)


class Relay:
    def __init__(self, host="127.0.0.1", port=8830, public_url=None):
        self.host, self.port, self.url = host, port, public_url
        self.tickets = {}
        self._expiry = None
        self._lifetime = 60

    def _expire(self):
        # Constant TTL makes insertion order equal to expiration order.
        # One timer for the whole relay, including when the last client vanished.
        self._expiry = None
        now = time.monotonic()
        while self.tickets:
            token = next(iter(self.tickets))
            deadline = self.tickets[token][1]
            if deadline > now:
                self._expiry = asyncio.get_running_loop().call_later(
                    deadline - now, self._expire
                )
                break
            del self.tickets[token]

    @staticmethod
    def _binding(s):
        # The API has already checked the caller's group at grant time.
        return s.id, getattr(s, "profile", {}).get("groupId")

    def _url(self, token):
        return f"{self.url.rstrip('/')}/connect/{token}"

    def grant(self, s):
        token = secrets.token_urlsafe(32)
        loop = asyncio.get_running_loop()

        def revoke(_):
            # Cyclic GC can run off the event-loop thread.
            if not loop.is_closed():
                loop.call_soon_threadsafe(self.tickets.pop, token, None)

        # Driver.running owns live sessions. An unused grant must never pin a
        # stopped browser's object graph for the rest of the discovery window.
        self.tickets[token] = (
            weakref.ref(s, revoke),
            time.monotonic() + self._lifetime,
            self._binding(s),
        )
        if self._expiry is None:
            self._expire()
        return {"ws": self._url(token)}

    async def __aenter__(self):
        async def protect(request, response):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"

        app = web.Application()
        app.on_response_prepare.append(protect)
        app.router.add_get("/connect/{ticket}", self.connect, allow_head=False)
        for suffix in ("/json/version", "/json/version/"):
            app.router.add_get(
                "/connect/{ticket}" + suffix, self.discover, allow_head=False
            )
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        site = web.TCPSite(self.runner, self.host, self.port, ssl_context=tls())
        await site.start()
        self.port = self.runner.addresses[0][1]
        if not self.url:
            check(self.host == "127.0.0.1", "public_cdp_url_required")
            self.url = f"ws://127.0.0.1:{self.port}"
        return self

    async def __aexit__(self, *exc):
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        self.tickets.clear()
        await self.runner.cleanup()

    def _valid(self, entry):
        session, deadline, binding = entry
        return (
            deadline > time.monotonic()
            and binding == self._binding(session)
            and session.phase == "running"
            and not getattr(session, "stopping", False)
            and not session.connections
        )

    def _ticket(self, request, *, consume=False):
        # CDP clients are native processes. Never allow web origins to attach.
        if (
            "Origin" in request.headers
            or request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
        ):
            raise web.HTTPForbidden()
        token = request.match_info["ticket"]
        grant = self.tickets.pop(token, None) if consume else self.tickets.get(token)
        if grant is None or (s := grant[0]()) is None:
            raise web.HTTPForbidden()
        # Keep a strong reference across both sides of the WebSocket handshake.
        entry = (s, grant[1], grant[2])
        if not self._valid(entry):
            raise web.HTTPForbidden()
        return entry

    async def discover(self, request):
        self._ticket(request)
        return web.json_response(
            {"webSocketDebuggerUrl": self._url(request.match_info["ticket"])}
        )

    async def connect(self, request):
        downstream = web.WebSocketResponse(max_msg_size=64 * 1024**2)
        if not downstream.can_prepare(request):
            raise web.HTTPUpgradeRequired(headers={"Upgrade": "websocket"})
        # Claim once, before the first await. Discovery never changes the lease.
        entry = self._ticket(request, consume=True)
        s = entry[0]
        async with ClientSession() as client:
            async with client.ws_connect(
                s.endpoint, max_msg_size=64 * 1024**2
            ) as upstream:
                await downstream.prepare(request)
                # The lease may have expired or another client attached during the handshake.
                if not self._valid(entry):
                    await downstream.close(code=1008)
                    return downstream

                auth = context_proxy.for_session(client, s)

                async def pipe(source, dest):
                    async for msg in source:
                        if msg.type == WSMsgType.TEXT:
                            wire = msg.data
                            if source is downstream:
                                if auth is not None:
                                    wire = auth.request(wire)
                            else:
                                if auth is not None:
                                    await auth.response(wire)
                                wire = context_proxy.clean_event(wire)
                            await dest.send_str(wire)
                        elif msg.type == WSMsgType.BINARY:
                            await dest.send_bytes(msg.data)

                streams = [
                    asyncio.create_task(pipe(downstream, upstream)),
                    asyncio.create_task(pipe(upstream, downstream)),
                ]
                s.connections.add(downstream)
                try:
                    await asyncio.wait(streams, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for task in streams:
                        task.cancel()
                    await asyncio.gather(*streams, return_exceptions=True)
                    if auth is not None:
                        await auth.close()
                    s.connections.discard(downstream)
                    await downstream.close()
        return downstream


async def handle(api, path, body, scope, admin):
    try:
        return envelope(await api.dispatch(path, body, scope, admin)), 200
    except Error as e:
        return envelope(err=e), e.status if path.startswith(
            "/v1/"
        ) or e.status == 401 else 200
    except (ValueError, KeyError, TypeError, AttributeError):
        return envelope(err=Error("invalid_request")), 400
    except Exception:
        # Exceptions may expose launch arguments, environment data or proxy credentials.
        return envelope(err=Error("operation_failed")), 502


def unix_app(api, keys):
    desktop = getattr(api, "desktop", False)

    @json_errors
    async def route(req):
        admin = req.headers.get("X-Internal-Admin") == "1"
        if (desktop and admin) or desktop != (
            req.headers.get("X-Internal-Desktop") == "1"
        ):
            raise web.HTTPForbidden()
        if req.path == "/v1/environments/account" and not (
            admin and req.headers.get("X-Internal-Verified") == "1"
        ):
            raise web.HTTPForbidden()
        try:
            scope = "*" if admin else scope_for(keys, req.headers.get("X-Api-Key", ""))
            if req.content_type != "application/json":
                raise web.HTTPUnsupportedMediaType()
            data = await req.json()
        except Error as e:
            return api_error(e.status, e.code)
        except (ValueError, LookupError, RecursionError):
            raise web.HTTPBadRequest() from None
        res, status = await handle(api, req.path, data, scope, admin)
        return web.json_response(
            res, status=status, headers={"Cache-Control": "no-store"}
        )

    app = web.Application()
    app.router.add_post("/{path:.*}", route)
    return app


@asynccontextmanager
async def supervise(root, sock, keys, port=8830, host="127.0.0.1", url=None):
    desktop = desktop_mode(host, url)
    # The default socket lives under root. Create root privately before its children.
    private_dir(Path(root))
    path = Path(sock).absolute()
    private_dir(path.parent)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path.unlink(missing_ok=True)
        idle = int(os.getenv("BB_IDLE_SECONDS", "60"))
        check(idle > 0, "invalid_idle_timeout")
        try:
            grace = int(os.getenv("BB_RECONNECT_SECONDS", "300"))
        except ValueError:
            raise Error("invalid_reconnect_timeout") from None
        check(grace > 0, "invalid_reconnect_timeout")
        async with (
            Relay(host, port, url) as relay,
            Driver(root, idle_seconds=idle, external_cdp=True) as driver,
        ):
            api = API(driver, relay, grace, desktop=desktop)
            runner = web.AppRunner(unix_app(api, keys), access_log=None)
            await runner.setup()
            try:
                await web.UnixSite(runner, str(path)).start()
                path.chmod(0o600)
                yield api
            finally:
                await runner.cleanup()
                path.unlink(missing_ok=True)
