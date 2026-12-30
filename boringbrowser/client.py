"""Remote SDK. HTTP manages instances and Playwright controls pages.

Use "async with Client(url, key) as client" to pool HTTP connections.
The original one-shot methods still return the server's JSON data::

    env = await client.create(name="Example", mode="resident")
    async with client.task(env["id"]) as session:
        await session.checkpoint()
        await session.page.set_content("<p>Example</p>")

Exiting a task preserves a resident browser. Use client.attach(await
client.connect(env["id"])) to reconnect without changing its lifetime.
"""

import asyncio
import re
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from copy import deepcopy
from urllib.parse import urlsplit

from aiohttp import (
    ClientError,
    ClientSession,
    ClientTimeout,
    ContentTypeError,
    DummyCookieJar,
)
from playwright.async_api import BrowserContext, async_playwright

from ._lifecycle import acquire_context, protected, rollback
from .browsing import configure_context
from .preferences import context_options
from .settings import Error, check, proxy_config

_MAX_WAIT_MS = 3_600_000
_WAITS = {
    "/v1/start": "start",
    "/browser/open": "start",
    "/v1/checkpoint": "pause",
    "/v1/ack-pause": "pause",
}


def _ref(session):
    if isinstance(session, (RemoteSession, _Snapshot)):
        return session._identity.copy()
    return {"id": session["id"], "instanceId": session["instanceId"]}


class _Snapshot(dict):
    """Keep client.stop(session.info) bound even when metadata was edited."""

    def __init__(self, info):
        super().__init__(deepcopy(info))
        self._identity = _ref(info)


def _check_instance(info, env=None, expected=None):
    # Never issue cleanup based on a mismatched environment or a missing
    # generation. Low-level launch() still returns the unmodified JSON.
    check(
        isinstance(info, dict)
        and isinstance(info.get("id"), str)
        and info["id"]
        and (env is None or info["id"] == env)
        and isinstance(info.get("instanceId"), str)
        and info["instanceId"],
        "invalid_response",
        502,
    )
    if expected is not None:
        check(info["instanceId"] == expected, "instance_changed", 409)
    return info


class Client:
    def __init__(self, url, api_key):
        self.url = str(url).rstrip("/")
        target = urlsplit(self.url)
        check(
            target.scheme in ("http", "https")
            and target.hostname
            and target.username is None
            and not target.query
            and not target.fragment,
            "invalid_api_url",
        )
        check(
            isinstance(api_key, str) and api_key.strip() and api_key.isprintable(),
            "invalid_api_key",
        )
        self.key = api_key
        self._http = None
        self._wait_pools = None
        self._closing = None

    def _open(self):
        return ClientSession(
            headers={"x-api-key": self.key},
            cookie_jar=DummyCookieJar(),
        )

    async def __aenter__(self):
        check(self._http is None and self._closing is None, "client_already_open")
        self._http = self._open()
        self._wait_pools = {}
        return self

    def _pool(self, wait):
        # A queue of starts must leave room for checkpoints and both must
        # leave room for the commands that can release their blockers.
        if wait is None or self._wait_pools is None:
            return self._http
        if wait not in self._wait_pools:
            self._wait_pools[wait] = self._open()
        return self._wait_pools[wait]

    async def close(self):
        """Release HTTP resources without stopping instances or CDP sessions."""
        if self._http is not None:
            stack = AsyncExitStack()
            for pool in (self._http, *(self._wait_pools or {}).values()):
                stack.push_async_callback(pool.close)
            self._http = self._wait_pools = None
            self._closing = asyncio.create_task(stack.aclose())
        closing = self._closing
        if closing is not None:
            try:
                await protected(closing)
            finally:
                if self._closing is closing:
                    self._closing = None

    async def __aexit__(self, _type, failure, _traceback):
        if failure is not None:
            await rollback(self.close(), failure)
        else:
            await self.close()

    async def call(self, path, **payload):
        check(
            isinstance(path, str)
            and path.startswith("/")
            and not path.startswith("//"),
            "invalid_api_path",
        )
        if path == "/v1/environments/account" or (
            path.startswith("/v1/environments/") and "account" in payload
        ):
            raise Error("forbidden", 403)
        # Let the driver end cooperative pauses. Do not replay commands on failure.
        timeout = ClientTimeout(total=300, sock_connect=20)
        wait_pool = _WAITS.get(path)
        if wait_pool == "pause":
            timeout = ClientTimeout(total=None, sock_connect=20)
        elif wait_pool == "start":
            # Only the driver knows the inherited wait. Budget for it without
            # sending an override or fetching a potentially stale profile.
            wait = (
                payload.get("wait_ms", _MAX_WAIT_MS)
                if path == "/v1/start"
                else _MAX_WAIT_MS
            )
            check(type(wait) is int and 0 <= wait <= _MAX_WAIT_MS, "invalid_wait")
            timeout = ClientTimeout(total=300 + wait / 1000, sock_connect=20)
        pool = self._pool(wait_pool)
        http = pool if pool is not None else self._open()
        try:
            async with http.post(
                self.url + path, json=payload, allow_redirects=False, timeout=timeout
            ) as resp:
                if 300 <= resp.status < 400:
                    raise Error("unexpected_redirect", resp.status)
                result = await resp.json()
                if (
                    not isinstance(result, dict)
                    or type(result.get("success")) is not bool
                ):
                    raise Error("invalid_response", 502)
                if resp.status >= 400 or not result["success"]:
                    code = result.get("code")
                    if (
                        not isinstance(code, str)
                        or not re.fullmatch(r"[A-Za-z0-9_]{1,80}", code)
                        or code == self.key
                    ):
                        code = "request_failed"
                    raise Error(code, resp.status)
                return result.get("data")
        except TimeoutError:
            failure = Error("request_timeout", 504)
        except (ContentTypeError, ValueError, LookupError, RecursionError):
            failure = Error("invalid_response", 502)
        except (ClientError, OSError):
            failure = Error("driver_disconnected", 502)
        finally:
            if pool is None:
                await http.close()
        # aiohttp exceptions can retain request headers. Leave the exception
        # handler first so even the new exception's context has no API key.
        raise failure

    async def groups(self):
        return await self.call("/v1/groups")

    async def environments(self, **filters):
        return await self.call("/v1/environments", **filters)

    async def create(self, **settings):
        """Save a profile with optional platform, tags, browsing and startup settings."""
        return await self.call("/v1/environments/create", **settings)

    async def edit(self, env, **settings):
        return await self.call("/v1/environments/edit", id=env, **settings)

    async def detail(self, env):
        return await self.call("/v1/environments/detail", id=env)

    async def clear_cache(self, *environments, include_extension_cache=False):
        return await self.call(
            "/v1/environments/clear-cache",
            ids=list(environments),
            includeExtensionCache=include_extension_cache,
        )

    async def cache_usage(self, *environments, include_extension_cache=False):
        """Measure stopped profiles' cache files on demand. See partial for truncation."""
        return await self.call(
            "/v1/environments/cache-usage",
            ids=list(environments),
            includeExtensionCache=include_extension_cache,
        )

    async def delete(self, env):
        return await self.call("/v1/environments/delete", id=env)

    async def instances(self):
        return await self.call("/v1/instances")

    async def resources(self, session):
        return await self.call("/v1/instances/resources", **_ref(session))

    async def displays(self):
        """List display work areas on an explicitly enabled X11 driver."""
        return await self.call("/alldisplays")

    async def arrange_windows(self, *, flexible=False, **options):
        """Arrange authorized windows by box, diagonal or automatic fit."""
        check(type(flexible) is bool)
        path = "/windowbounds/flexable" if flexible else "/windowbounds"
        return await self.call(path, **options)

    async def launch(self, env, **options):
        """Inherit desktop mode and startup.waitMs. Use headed=False or wait_ms=0 to override."""
        check(type(options.get("headed", False)) is bool)
        if "waitMs" in options:
            check("wait_ms" not in options, "invalid_wait")
            options["wait_ms"] = options.pop("waitMs")
        return await self.call("/v1/start", id=env, **options)

    async def connect(self, env, *, instance_id=None, proxy=None):
        check(isinstance(env, str) and env)
        options = {}
        if instance_id is not None:
            check(isinstance(instance_id, str) and instance_id)
            options["instanceId"] = instance_id
        if proxy is not None:
            options["proxy"] = proxy_config(proxy)
        info = await self.call("/v1/connect", id=env, **options)
        return _check_instance(info, env, instance_id)

    async def stop(self, session):
        return await self.call("/v1/stop", **_ref(session))

    async def finish(self, session):
        """End a task using the instance's selected lifecycle."""
        return await self.call("/v1/finish", **_ref(session))

    async def checkpoint(self, session):
        """Wait at a safe boundary before the next automated action."""
        return await self.call("/v1/checkpoint", **_ref(session))

    @asynccontextmanager
    async def attach(self, session):
        """Consume a one-time CDP ticket and disconnect on exit."""
        # The caller may edit the original response during the CDP handshake.
        info = _Snapshot(_check_instance(session))
        stack = AsyncExitStack()
        try:
            pw = await protected(stack.enter_async_context(async_playwright()))
            try:
                browser = await protected(
                    pw.chromium.connect_over_cdp(info.pop("ws"), no_defaults=True),
                    lambda browser: browser.close(),
                )
            except Exception:  # noqa: BLE001 - Never expose the one-time CDP URL.
                raise Error("cdp_connect_failed", 502) from None

            async def disconnect():
                if browser.is_connected():
                    await browser.close()

            stack.push_async_callback(disconnect)
            yield RemoteSession(self, info, browser)
        except BaseException as primary:
            await rollback(stack.aclose(), primary)
            raise
        else:
            await protected(stack.aclose())

    @asynccontextmanager
    async def task(self, env, **options):
        """Launch and finish automatically. Release a failed new attachment."""
        check(isinstance(env, str) and env)
        # Allow cancellation to withdraw a busy-environment wait. Once the
        # driver replies, cleanup must be joined even on a second cancellation.
        # If the receipt never arrives, the unused CDP ticket expires instead.
        options["requireAttachment"] = True
        info = _check_instance(await self.launch(env, **options), env)
        identity = _ref(info)
        attached = False
        try:
            async with self.attach(info) as session:
                attached = True
                yield session
        except BaseException as primary:
            cleanup = self.finish if attached else self.stop
            await rollback(cleanup(identity), primary)
            raise
        else:
            await protected(self.finish(identity))


class RemoteSession:
    """A Playwright attachment pinned to one instance generation."""

    def __init__(self, client, info, browser):
        # Public snapshots are convenient for callers, not authority for
        # later commands, delayed route cleanup or scoped task teardown.
        self.client = self._client = client
        self.info = info if isinstance(info, _Snapshot) else _Snapshot(info)
        for endpoint in ("ws", "http", "httpUrl"):
            self.info.pop(endpoint, None)
        self._identity = self.info._identity
        self._size = tuple(info.get("size", ()))
        self._preferences = dict(info.get("preferences", {}))
        self._browsing = dict(info.get("browsing", {}))
        self.browser = self._browser = browser
        check(browser.contexts, "missing_context", 502)
        self.context = self._context = browser.contexts[0]

    @property
    def page(self):
        check(self._context.pages, "missing_page", 409)
        return self._context.pages[0]

    async def resources(self):
        return await self._client.resources(self._identity)

    async def checkpoint(self):
        return await self._client.checkpoint(self._identity)

    async def new_context(self, proxy=None, *, preferences=None):
        client, identity = self._client, self._identity

        async def release(route):
            if route.get("routeId"):
                await client.call(
                    "/v1/context-route/release",
                    **identity,
                    routeId=route["routeId"],
                )

        overrides = context_options(self._preferences, preferences)
        route = proxy_config(proxy)
        width, height = self._size
        if route and route["server"].startswith("socks5://") and route.get("username"):
            pending = client.call("/v1/context-route", **identity, proxy=route)
            route = await protected(pending, release)
        routed = route and route.get("routeId")
        try:
            pending = self._browser.new_context(
                proxy={"server": route["server"]} if routed else route,
                viewport={"width": width, "height": height},
                **overrides,
            )
            ctx = await acquire_context(pending)
            try:
                await configure_context(ctx, self._browsing)
                # A close during setup precedes registration of the listener.
                if isinstance(ctx, BrowserContext):
                    check(not ctx.is_closed(), "task_ended", 409)
            except BaseException as failure:
                await rollback(ctx.close(), failure)
                raise
        except BaseException as failure:
            if routed:
                await rollback(release(route), failure)
            raise
        if routed:

            async def on_close(*_):
                with suppress(Exception):
                    await protected(release(route))

            ctx.once("close", on_close)
        return ctx
