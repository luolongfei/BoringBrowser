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

from contextlib import asynccontextmanager, suppress
from urllib.parse import urlsplit

from aiohttp import ClientSession, ClientTimeout, DummyCookieJar
from playwright.async_api import async_playwright

from ._lifecycle import acquire_context, protected, rollback
from .browsing import configure_context
from .preferences import context_options
from .settings import Error, check, proxy_config

_MAX_WAIT_MS = 3_600_000


def _ref(session):
    return {"id": session["id"], "instanceId": session["instanceId"]}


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
        self.key = api_key
        self._http = None

    def _open(self):
        return ClientSession(
            headers={"x-api-key": self.key},
            cookie_jar=DummyCookieJar(),
        )

    async def __aenter__(self):
        check(self._http is None, "client_already_open")
        self._http = self._open()
        return self

    async def close(self):
        """Release HTTP resources without stopping instances or CDP sessions."""
        if self._http is not None:
            await self._http.close()
            self._http = None

    async def __aexit__(self, *_):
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
        if path in ("/v1/checkpoint", "/v1/ack-pause"):
            timeout = ClientTimeout(total=None, sock_connect=20)
        elif path == "/v1/start":
            # Only the driver knows the inherited wait. Budget for it without
            # sending an override or fetching a potentially stale profile.
            wait = payload.get("wait_ms", _MAX_WAIT_MS)
            check(type(wait) is int and 0 <= wait <= _MAX_WAIT_MS, "invalid_wait")
            timeout = ClientTimeout(total=300 + wait / 1000, sock_connect=20)
        pool = self._http
        http = pool if pool is not None else self._open()
        try:
            async with http.post(
                self.url + path, json=payload, allow_redirects=False, timeout=timeout
            ) as resp:
                if 300 <= resp.status < 400:
                    raise Error("unexpected_redirect", resp.status)
                result = await resp.json()
                if not isinstance(result, dict):
                    raise Error("invalid_response", resp.status)
                if resp.status >= 400 or result.get("success") is not True:
                    raise Error(result.get("code", "request_failed"), resp.status)
                return result.get("data")
        finally:
            if pool is None:
                await http.close()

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
        options = {}
        if instance_id is not None:
            options["instanceId"] = instance_id
        if proxy is not None:
            options["proxy"] = proxy_config(proxy)
        return await self.call("/v1/connect", id=env, **options)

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
        async with async_playwright() as pw:
            try:
                browser = await pw.chromium.connect_over_cdp(
                    session["ws"], no_defaults=True
                )
            except Exception:
                raise Error("cdp_connect_failed", 502) from None
            try:
                yield RemoteSession(self, session, browser)
            finally:
                if browser.is_connected():
                    await browser.close()

    @asynccontextmanager
    async def task(self, env, **options):
        """Launch and finish automatically. Release a failed new attachment."""
        info = await self.launch(env, **options)
        attached = False
        try:
            async with self.attach(info) as session:
                attached = True
                yield session
        except BaseException as primary:
            try:
                if attached:
                    await self.finish(info)
                else:
                    await self.stop(info)
            except Exception as cleanup:
                primary.add_note(f"Cleanup failed: {type(cleanup).__name__}")
            raise
        else:
            await self.finish(info)


class RemoteSession:
    """A Playwright attachment pinned to one instance generation."""

    def __init__(self, client, info, browser):
        self.client = client
        self.info = info
        self.browser = browser
        check(browser.contexts, "missing_context", 502)
        self.context = browser.contexts[0]

    @property
    def page(self):
        check(self.context.pages, "missing_page", 409)
        return self.context.pages[0]

    async def resources(self):
        return await self.client.resources(self.info)

    async def checkpoint(self):
        return await self.client.checkpoint(self.info)

    async def new_context(self, proxy=None, *, preferences=None):
        async def release(route):
            if route.get("routeId"):
                await self.client.call(
                    "/v1/context-route/release",
                    **_ref(self.info),
                    routeId=route["routeId"],
                )

        overrides = context_options(self.info.get("preferences", {}), preferences)
        route = proxy_config(proxy)
        width, height = self.info["size"]
        if route and route["server"].startswith("socks5://") and route.get("username"):
            pending = self.client.call(
                "/v1/context-route", **_ref(self.info), proxy=route
            )
            route = await protected(pending, release)
        routed = route and route.get("routeId")
        try:
            pending = self.browser.new_context(
                proxy={"server": route["server"]} if routed else route,
                viewport={"width": width, "height": height},
                **overrides,
            )
            ctx = await acquire_context(pending)
            try:
                await configure_context(ctx, self.info.get("browsing", {}))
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
