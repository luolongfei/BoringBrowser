"""Remote SDK. HTTP manages instances. Use Playwright or direct CDP for pages.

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
from typing import Literal, NotRequired, TypedDict, get_args, overload
from urllib.parse import urlsplit

from aiohttp import (
    ClientError,
    ClientSession,
    ClientTimeout,
    ContentTypeError,
    DummyCookieJar,
)

from ._cdp import CDPConnection
from ._lifecycle import acquire_context, exit_scope, protected, rollback
from .preferences import context_options
from .settings import (
    IDENTIFIER,
    Error,
    check,
    key_id,
    proxy_config,
    validate_start_override,
)

_MAX_WAIT_MS = 3_600_000
_WAITS = {
    "/v1/start": "start",
    "/browser/open": "start",
    "/rpa/run": "rpa",
    "/v1/checkpoint": "pause",
    "/v1/ack-pause": "pause",
}


RpaState = Literal[
    "idle", "starting", "running", "stopping", "completed", "stopped", "failed"
]
_UNSET = object()


class RpaReceipt(TypedDict):
    id: str
    browserId: str
    state: RpaState
    runId: str | None
    instanceId: NotRequired[str]
    error: NotRequired[str]


def _run_id(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value)


def _ref(session):
    if isinstance(session, (RemoteSession, CDPConnection, _Snapshot)):
        return session._identity.copy()
    return {"id": session["id"], "instanceId": session["instanceId"]}


class _Snapshot(dict):
    """Keep client.stop(session.info) bound even when metadata was edited."""

    def __init__(self, info):
        super().__init__(deepcopy(info))
        self.pop("startId", None)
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
        self._one_shots = set()
        self._opening_cdp = {}
        self._unfinished: set[tuple[str, str]] = set()
        self._closing = None
        self._generation = object()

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
        """Withdraw pending work and keep already delivered CDP sessions alive."""
        # Even a one-shot start may have left HTTP and still be attaching.
        self._generation = object()
        if self._http is not None or self._one_shots or self._opening_cdp:
            stack = AsyncExitStack()
            if self._closing is not None:
                # A new one-shot request may start while a previous close drains.
                stack.push_async_callback(protected, self._closing)
            if self._opening_cdp:
                pending, self._opening_cdp = self._opening_cdp, {}
                # A transport callback cannot join its own handshake.
                pending.pop(asyncio.current_task(), None)
                for task in pending:
                    task.cancel()
                if pending:
                    stack.push_async_callback(
                        protected, asyncio.gather(*pending.values())
                    )
            if self._http is not None:
                for pool in (self._http, *self._wait_pools.values()):
                    stack.push_async_callback(pool.close)
            for http in self._one_shots:
                stack.push_async_callback(http.close)
            self._one_shots.clear()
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
        await exit_scope(self.close(), failure)

    def _public_code(self, code):
        from ._wire_codes import PUBLIC_CODES

        if isinstance(code, str) and code in PUBLIC_CODES and code != self.key.strip():
            return code
        return "request_failed"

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
        if pool is None:
            self._one_shots.add(http)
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
                    raise Error(self._public_code(result.get("code")), resp.status)
                return result.get("data")
        except TimeoutError:
            failure = Error("request_timeout", 504)
        except (ContentTypeError, ValueError, LookupError, RecursionError):
            failure = Error("invalid_response", 502)
        except (ClientError, OSError):
            failure = Error("driver_disconnected", 502)
        finally:
            if pool is None and http in self._one_shots:
                self._one_shots.remove(http)
                await http.close()
        # aiohttp exceptions can retain request headers. Leave the exception
        # handler first so even the new exception's context has no API key.
        raise failure

    async def _rpa(self, path: str, task_id: str, **options: str) -> RpaReceipt:
        row = await self.call(path, id=key_id(task_id), **options)

        def valid(value):
            return isinstance(value, str) and IDENTIFIER.fullmatch(value)

        check(
            isinstance(row, dict)
            and row.get("id") == task_id
            and row.get("state") in get_args(RpaState)
            and (path != "/rpa/run" or row["state"] != "idle")
            and valid(row.get("browserId"))
            and ("instanceId" not in row or valid(row["instanceId"]))
            and "runId" in row
            and (
                row["runId"] is None
                if row["state"] == "idle"
                else _run_id(row["runId"])
            ),
            "invalid_response",
            502,
        )
        if "ifRunId" in options:
            check(options["ifRunId"] == row["runId"], "instance_changed", 409)
        result: RpaReceipt = {
            "id": task_id,
            "browserId": row["browserId"],
            "state": row["state"],
            "runId": row["runId"],
        }
        if "instanceId" in row:
            result["instanceId"] = row["instanceId"]
        if "error" in row:
            result["error"] = self._public_code(row["error"])
        return result

    async def run_rpa(self, task_id: str) -> RpaReceipt:
        """Start a registered task. The receipt acknowledges page readiness."""
        return await self._rpa("/rpa/run", task_id)

    @overload
    async def stop_rpa(self, task_id: str) -> RpaReceipt: ...

    @overload
    async def stop_rpa(self, task_id: str, *, if_run_id: str) -> RpaReceipt: ...

    async def stop_rpa(self, task_id: str, *, if_run_id=_UNSET) -> RpaReceipt:
        """Pass the launch runId to avoid stopping a later run of this task."""
        if if_run_id is _UNSET:
            return await self._rpa("/rpa/stop", task_id)
        check(_run_id(if_run_id), "invalid_id")
        return await self._rpa("/rpa/stop", task_id, ifRunId=if_run_id)

    async def rpa_status(self, task_id: str) -> RpaReceipt:
        """Read the current or last state without changing the run."""
        return await self._rpa("/v1/rpa/status", task_id)

    async def groups(self):
        return await self.call("/v1/groups")

    async def create_group(self, name, *, sort_num=None):
        options = {} if sort_num is None else {"sortNum": sort_num}
        return await self.call("/group/add", groupName=name, **options)

    async def edit_group(self, group_id, name, *, sort_num=None):
        """Omit sort_num to keep the current order."""
        options = {} if sort_num is None else {"sortNum": sort_num}
        return await self.call("/group/edit", id=group_id, groupName=name, **options)

    async def delete_group(self, group_id):
        return await self.call("/group/delete", id=group_id)

    async def tags(self):
        return await self.call("/browserTag/list")

    async def create_tag(self, name, color):
        return await self.call("/browserTag/create", tagName=name, tagColor=color)

    async def edit_tag(self, tag_id, *, name=None, color=None):
        fields = {}
        if name is not None:
            fields["tagName"] = name
        if color is not None:
            fields["tagColor"] = color
        return await self.call("/browserTag/update", id=tag_id, **fields)

    async def delete_tag(self, tag_id):
        return await self.call("/browserTag/delete", id=tag_id)

    async def update_tags(self, env, *, add=(), remove=()):
        """Keep existing tag order and append new IDs in the order supplied."""
        return await self.call(
            "/browserTag/updateRelation",
            browserId=env,
            addTagIds=add,
            removeTagIds=remove,
        )

    async def environments(self, **filters):
        """Omit ids for all matches. An empty list or tuple selects none."""
        empty = False
        if "ids" in filters:
            ids = filters["ids"]
            check(isinstance(ids, (list, tuple)))
            filters["ids"] = [key_id(value) for value in ids]
            empty = not filters["ids"]
        rows = await self.call("/v1/environments", **filters)
        # Older drivers treated an empty selection as an unrestricted query.
        return [] if empty else rows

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
        validate_start_override(options)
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

    async def _end(self, path, session):
        ref = _ref(session)
        result = await self.call(path, **ref)
        # Only a successful explicit call for this exact generation replaces
        # the scope's cleanup. An unrelated disconnect is still an error.
        self._unfinished.discard((ref["id"], ref["instanceId"]))
        return result

    async def stop(self, session):
        return await self._end("/v1/stop", session)

    async def finish(self, session):
        """End a task using the instance's selected lifecycle."""
        return await self._end("/v1/finish", session)

    async def checkpoint(self, session):
        """Wait at a safe boundary before the next automated action."""
        return await self.call("/v1/checkpoint", **_ref(session))

    def _check_opening(self, generation):
        check(generation is self._generation, "driver_disconnected", 502)

    @asynccontextmanager
    async def attach(self, session):
        """Consume a one-time CDP ticket and disconnect on exit."""
        from playwright.async_api import async_playwright

        # The caller may edit the original response during the CDP handshake.
        generation = self._generation
        info = _Snapshot(_check_instance(session))
        stack = AsyncExitStack()
        try:
            pw = await protected(stack.enter_async_context(async_playwright()))
            self._check_opening(generation)
            try:
                browser = await protected(
                    pw.chromium.connect_over_cdp(info.pop("ws"), no_defaults=True),
                    lambda browser: browser.close(),
                )
            except Exception:  # noqa: BLE001 - Do not retain the one-time CDP URL.
                browser = None
            if browser is None:
                self._check_opening(generation)
                raise Error("cdp_connect_failed", 502)

            async def disconnect():
                if browser.is_connected():
                    await browser.close()

            stack.push_async_callback(disconnect)
            self._check_opening(generation)
            check(browser.is_connected(), "cdp_connect_failed", 502)
            yield RemoteSession(self, info, browser)
        except BaseException as primary:
            await rollback(stack.aclose(), primary)
            raise
        else:
            await protected(stack.aclose())

    @asynccontextmanager
    async def attach_cdp(self, session):
        """Borrow one ticket for direct CDP commands, disconnect on exit."""
        generation = self._generation
        link = CDPConnection(self, _Snapshot(_check_instance(session)))
        try:
            await link._open()
            self._check_opening(generation)
            yield link
        except BaseException as primary:
            await rollback(link._close(), primary)
            raise
        else:
            await protected(link._close())

    def connection(self, env, *, instance_id=None, proxy=None):
        """Borrow a running instance through Playwright. Disconnect on exit."""
        return self._connection(env, instance_id, proxy, self.attach)

    def cdp_connection(self, env, *, instance_id=None, proxy=None):
        """Borrow a running instance for direct CDP commands. Disconnect on exit."""
        return self._connection(env, instance_id, proxy, self.attach_cdp)

    @asynccontextmanager
    async def _connection(self, env, instance_id, proxy, attach):
        generation = self._generation
        info = await self.connect(env, instance_id=instance_id, proxy=proxy)
        # A late ticket from before close() must not initiate a fresh handshake.
        self._check_opening(generation)
        async with attach(info) as session:
            self._check_opening(generation)
            yield session

    def task(self, env, **options):
        """Launch and finish automatically. Release a failed new attachment."""
        return self._task(env, options, self.attach)

    def cdp_task(self, env, **options):
        """Launch a command-only task without a Playwright helper process."""
        return self._task(env, options, self.attach_cdp)

    @asynccontextmanager
    async def _task(self, env, options, attach):
        check(isinstance(env, str) and env)
        # Allow cancellation to withdraw a busy-environment wait. Once the
        # driver replies, cleanup must be joined even on a second cancellation.
        # If the receipt never arrives, the unused CDP ticket expires instead.
        options["requireAttachment"] = True
        generation = self._generation
        info = _check_instance(await self.launch(env, **options), env)
        identity = _ref(info)
        start = info.get("startId")
        if "startId" in info:
            check(
                isinstance(start, str) and re.fullmatch("[0-9a-f]{32}", start),
                "invalid_response",
                502,
            )

        key = (identity["id"], identity["instanceId"])

        async def release(delivered):
            if delivered and key not in self._unfinished:
                return
            self._unfinished.discard(key)
            if start is not None:
                path = "/v1/finish" if delivered else "/v1/stop"
                return await self.call(path, **identity, ifStartId=start)
            # Drivers before 0.3.6 only support generation-pinned cleanup.
            return await (self.finish if delivered else self.stop)(identity)

        attached = False
        try:
            self._check_opening(generation)
            async with attach(info) as session:
                self._check_opening(generation)
                attached = True
                self._unfinished.add(key)
                yield session
        except BaseException as primary:
            await rollback(release(attached), primary)
            raise
        else:
            await protected(release(True))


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
        from playwright.async_api import BrowserContext

        from .browsing import configure_context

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
