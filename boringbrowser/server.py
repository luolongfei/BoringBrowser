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
from urllib.parse import urlsplit

from aiohttp import (
    ClientSession,
    WSMsgType,
    web,
)

from . import context_proxy
from ._lifecycle import protected
from .api import API, CHECKED_SAVES
from .driver import Driver, StartOwner
from .gateway import api_error, desktop_mode, envelope, json_errors, request_json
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
        self._unclaimed = {}
        self._expiry = None
        self._lifetime = 60

    def _expire(self):
        # Constant TTL makes insertion order equal to expiration order.
        # One timer for the whole relay, including when the last client vanished.
        self._expiry = None
        now = time.monotonic()
        next_deadline = None
        # A ticket is consumed before the handshake. A launch is claimed only
        # after both WebSockets are established. Share one timer for both.
        for queue in (self.tickets, self._unclaimed):
            while queue:
                key = next(iter(queue))
                ref, deadline, binding = queue[key]
                if deadline > now:
                    if next_deadline is None or deadline < next_deadline:
                        next_deadline = deadline
                    break
                del queue[key]
                if queue is self._unclaimed and (s := ref()) is not None:
                    cleanup = s.driver.schedule(self._reclaim(s, binding))
                    cleanup.add_done_callback(s.driver._observe)
        if next_deadline is not None:
            self._expiry = asyncio.get_running_loop().call_later(
                next_deadline - now, self._expire
            )

    async def _reclaim(self, s, binding):
        # A reconnect, a handoff or a replacement may race the timer.
        if (
            s.driver.running.get(s.env) is s
            and self._binding(s) == binding
            and s.attachment_pending
            # A request without an acknowledged checkpoint owns no page.
            and s.phase in ("running", "pause_requested")
            and not s.connections
            and not s.stopping
        ):
            await s.stop()

    @staticmethod
    def _binding(s):
        # The API has already checked the caller's group at grant time.
        return s.id, getattr(s, "profile", {}).get("groupId")

    def _url(self, token):
        scheme, separator, target = self.url.rstrip("/").partition("://")
        return f"{scheme.lower()}{separator}{target}/connect/{token}"

    @property
    def public_port(self):
        """Report the client-facing CDP port without changing the listener."""
        try:
            base = urlsplit(self.url or "")
            return base.port or {"ws": 80, "wss": 443}.get(base.scheme, self.port)
        except ValueError:
            return self.port

    def grant(self, s, *, require_attachment=False, start=False):
        token = secrets.token_urlsafe(32)
        loop = asyncio.get_running_loop()
        binding = self._binding(s)

        def revoke(_):
            # Cyclic GC can run off the event-loop thread.
            if not loop.is_closed():
                loop.call_soon_threadsafe(self.tickets.pop, token, None)
                if require_attachment:
                    loop.call_soon_threadsafe(self._unclaimed.pop, binding, None)

        # Driver.running owns live sessions. An unused grant must never pin a
        # stopped browser's object graph for the rest of the discovery window.
        self.tickets[token] = (
            weakref.ref(s, revoke),
            time.monotonic() + self._lifetime,
            binding,
        )
        if require_attachment:
            s.attachment_pending = True
            self._unclaimed[binding] = self.tickets[token]
        if self._expiry is None:
            self._expire()
        result = {"ws": self._url(token)}
        if start:
            s.start_owner = StartOwner(token)
            result["startId"] = s.start_owner.id
        return result

    async def __aenter__(self):
        if not self.url:
            check(self.host == "127.0.0.1", "public_cdp_url_required")
        context = tls()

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
        site = web.TCPSite(self.runner, self.host, self.port, ssl_context=context)
        await site.start()
        self.port = self.runner.addresses[0][1]
        if not self.url:
            scheme = "wss" if context is not None else "ws"
            self.url = f"{scheme}://127.0.0.1:{self.port}"
        return self

    async def __aexit__(self, *exc):
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        self.tickets.clear()
        self._unclaimed.clear()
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
                            del wire
                        elif msg.type == WSMsgType.BINARY:
                            await dest.send_bytes(msg.data)
                        # The next read may block indefinitely. Drop both the
                        # original frame and any rewritten text after the send.
                        del msg

                streams = [
                    asyncio.create_task(pipe(downstream, upstream)),
                    asyncio.create_task(pipe(upstream, downstream)),
                ]
                s.connections.add(downstream)
                s.control_source = "automation"
                owner = getattr(s, "start_owner", None)
                if owner is not None:
                    # Issuing a second ticket or looking up its URL is not a
                    # transfer. Only an independently upgraded socket claims it.
                    if owner.ticket != request.match_info["ticket"]:
                        s.start_owner = None
                    else:
                        owner.ticket = None
                if getattr(s, "attachment_pending", False):
                    s.attachment_pending = False
                    self._unclaimed.pop(entry[2], None)
                try:
                    await asyncio.wait(streams, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for task in streams:
                        task.cancel()
                    await protected(self._disconnect(s, downstream, streams, auth))
        return downstream

    @staticmethod
    async def _disconnect(s, downstream, streams, auth):
        # Keep the slot reserved until both pipes and the private auth peer
        # have drained, even if the request is cancelled again during cleanup.
        try:
            await asyncio.gather(*streams, return_exceptions=True)
            if auth is not None:
                await auth.close()
        finally:
            s.connections.discard(downstream)
            await downstream.close()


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
        if (
            req.path == "/v1/environments/account" or req.path in CHECKED_SAVES
        ) and not (admin and req.headers.get("X-Internal-Verified") == "1"):
            raise web.HTTPForbidden()
        try:
            scope = "*" if admin else scope_for(keys, req.headers.get("X-Api-Key", ""))
            if req.content_type != "application/json":
                raise web.HTTPUnsupportedMediaType()
            data = await req.json(loads=request_json)
        except Error as e:
            return api_error(e.status, e.code)
        except (ValueError, LookupError, RecursionError):
            raise web.HTTPBadRequest() from None
        operation = handle(api, req.path, data, scope, admin)
        # Propagate abandoned launches, temporary probes and waits through both hops.
        # A delivery failure must not interrupt a committed stop or data edit.
        if req.path in (
            "/v1/start",
            "/v1/console/start",
            "/browser/open",
            "/v1/checkpoint",
            "/v1/ack-pause",
            "/v1/window/request",
            "/v1/window/snapshot",
            "/v1/proxy/check",
            "/checkagent",
            "/autopaste",
            "/v1/environments/cache-usage",
            "/v1/instances/resources",
            "/v1/console/resources",
            "/v1/console/sync",
            "/v1/health",
        ):
            res, status = await operation
        else:
            res, status = await protected(operation)
        return web.json_response(
            res, status=status, headers={"Cache-Control": "no-store"}
        )

    app = web.Application(handler_args={"handler_cancellation": True})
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
