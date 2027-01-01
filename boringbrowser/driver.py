# SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import asyncio
import os
import re
import shutil
import tempfile
import time
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass, field
from pathlib import Path

from ._lifecycle import acquire_context, exit_scope, protected, rollback
from .browsing import (
    configure_context,
    launch_options,
    merge_browsing,
    normalize_browsing,
    prepare_browsing,
)
from .desktop import (
    browser_options,
    extension_paths,
    on_demand_renderer,
    verify_extensions,
)
from .preferences import context_options, normalize_preferences
from .proxy import AuthSocks
from .settings import (
    Error,
    Store,
    check,
    choose_size,
    key_id,
    new_id,
    policy,
    private_dir,
    profile_snapshot,
    proxy_config,
    validate_profile,
)
from .startup import clear_history, home_page, restore_urls, store_private

_INHERIT = object()


def async_playwright():
    # Keep the HTTP supervisor lean until it starts its first controller.
    from playwright.async_api import async_playwright as manager

    return manager()


async def _wait_browser_exit(pid, birth, timeout=5):
    # If Node died abruptly, Chromium may still be flushing its profile after
    # the pipe closed. Bound the wait. Never send a termination signal.
    if os.name != "posix" or type(pid) is not int or pid <= 0:
        return
    from .resources import process_start

    delay = 0.01
    with suppress(TimeoutError, ProcessLookupError, PermissionError):
        async with asyncio.timeout(timeout):
            while birth is None or process_start(pid) == birth:
                if birth is None:
                    os.kill(pid, 0)  # POSIX existence check without /proc.
                await asyncio.sleep(delay)
                delay = min(delay * 2, 0.25)


async def _open_start_page(page, url, proxied):
    from playwright.async_api import Error as PlaywrightError

    # Headless Shell may commit a final 407. Full Chromium can instead reject
    # the same navigation with a generic HTTP error. Inspect only its document.
    proxy_error = False

    def remember(request):
        nonlocal proxy_error
        # Worker requests and early navigations can lack an associated frame.
        with suppress(PlaywrightError):
            if (
                not request.is_navigation_request()
                or request.frame is not page.main_frame
            ):
                return
            response = request.existing_response
            proxy_error = (response is not None and response.status == 407) or (
                request.failure or ""
            ).startswith(("net::ERR_PROXY_", "net::ERR_SOCKS_", "net::ERR_TUNNEL_"))

    if proxied:
        page.on("requestfailed", remember)
    try:
        response = await page.goto(url, wait_until="commit", timeout=30000)
    except PlaywrightError:
        # Never surface the navigation URL or proxy details in SDK exceptions.
        raise Error(
            "proxy_check_failed" if proxy_error else "operation_failed", 502
        ) from None
    finally:
        if proxied:
            page.remove_listener("requestfailed", remember)
    check(response is None or response.status != 407, "proxy_check_failed", 502)


async def _debug_endpoint(port_file: Path, timeout=5.0):
    # Playwright's control pipe can be ready before Chrome publishes its CDP
    # socket. Never reuse a previous launch's port or accept a partial UUID.
    deadline = time.monotonic() + timeout
    while True:
        try:
            lines = port_file.read_text(encoding="ascii").splitlines()
        except FileNotFoundError:
            lines = []
        if len(lines) >= 2:
            port, path = lines[:2]
            if (
                port.isdecimal()
                and len(port) <= 5
                and 0 < int(port) < 65536
                and re.fullmatch(
                    r"/devtools/browser/[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}",
                    path,
                )
            ):
                return f"ws://127.0.0.1:{port}{path}"
        if time.monotonic() >= deadline:
            raise Error("invalid_debug_endpoint", 502)
        await asyncio.sleep(0.02)


@dataclass(slots=True, repr=False)
class StartOwner:
    """A scoped SDK may clean up its own launch until someone else takes it."""

    ticket: str | None
    id: str = field(default_factory=new_id)
    handed_off: bool = False


class Session:
    """Own a single browser process tree. New contexts share its lifetime."""

    def __init__(self, driver, profile, mode, setting, proxy, preferences=None):
        self.driver = driver
        self.id = new_id()
        self.profile = profile_snapshot(profile)
        self.browsing = normalize_browsing(profile.get("browsing"))
        self.env = profile["id"]
        self.mode = mode
        self.policy = policy(mode, setting)
        self.size = choose_size() if self.policy == "random" else list(profile["size"])
        self.proxy = proxy
        self.preferences = normalize_preferences(profile, preferences)
        self.stack = AsyncExitStack()
        self.closed = asyncio.Event()
        self.headed = False
        self.stopping = False
        self.phase = "starting"
        self.created = time.time()
        self.ready = asyncio.Event()
        self.ready.set()
        self.contexts = {}
        self.routes = {}
        self._remote_routes = set()
        self.stack.push_async_callback(self._close_routes)
        self.control = None
        # Only an explicit operator launch can skip a program checkpoint.
        self.control_source = None
        self.control_lock = asyncio.Lock()
        self.paused_until = None
        self.timeout_task = None
        self.connections = set()
        self.attachment_pending = False
        self.start_owner: StartOwner | None = None
        self._probe = self._probe_id = self._pid_start = None

    async def release_route(self, ident, *, remote=False):
        if remote and ident not in self._remote_routes:
            return
        self._remote_routes.discard(ident)
        handle = self.routes.pop(ident, None)
        if handle is not None:
            await handle.close()

    async def _close_routes(self):
        await asyncio.gather(*(self.release_route(k) for k in list(self.routes)))

    async def revoke_remote_routes(self):
        # Local contexts and the browser-level route belong to the resident process.
        await asyncio.gather(*(self.release_route(k) for k in self._remote_routes))

    async def _route(self, raw, route_id=None, *, remote=False):
        p = proxy_config(raw)
        if p and p["server"].startswith("socks5:") and p.get("username"):
            generation = self.id
            handle = AuthSocks(p)
            server = await protected(handle.start(), lambda _: handle.close())
            if remote and self.id != generation:
                await protected(handle.close())
                raise Error("instance_changed", 409)
            if self.stopping or len(self.routes) >= 64:
                await protected(handle.close())
                raise Error("route_unavailable", 409)
            if route_id:
                self.routes[route_id] = handle
                if remote:
                    self._remote_routes.add(route_id)
            else:
                self.stack.push_async_callback(handle.close)
            return server
        return p

    async def _open(
        self, directory, ignore_urls, headed, full_browser=False, extensions=()
    ):
        self.headed = headed
        paths = (
            await asyncio.to_thread(extension_paths, extensions) if extensions else ()
        )
        options = {}
        if headed or full_browser or paths:
            options = browser_options(self.driver.executable, paths)
        if (options or self.driver.executable) and os.getenv(
            "BB_ON_DEMAND_RENDERER"
        ) == "1":
            on_demand_renderer(options)
        for name, flags in launch_options(self.browsing).items():
            options.setdefault(name, []).extend(flags)
        options.setdefault("args", []).extend(
            ["--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1"]
        )
        startup = self.profile.get("startup", {})
        # A desktop window must resize its page with the OS window. A fixed
        # test viewport is appropriate only for programmatic launches.
        if headed:
            options["no_viewport"] = True
            if window := startup.get("windowSize"):
                options["args"].append(f"--window-size={window[0]},{window[1]}")
        else:
            options["viewport"] = dict(zip(("width", "height"), self.size))
        limit = self.browsing.get("imageLimitKiB", 0)
        if limit and os.environ.get("BB_NATIVE_IMAGE_LIMIT", "0") != "0":
            from .native_images import enable_native_limit

            # Validate the installation before any startup cleanup or navigation.
            await enable_native_limit(self.driver.executable, options, limit)
            limit = 0
        if startup.get("requireNetwork"):
            from .proxy_check import endpoint, require_network

            # Validate before opening a SOCKS listener or clearing profile data.
            check_url = endpoint()
        route = await self._route(self.proxy)
        saved = self.driver.store.data["profiles"].get(self.env, {})
        if self.mode != "temporary":
            if cache := startup.get("cache"):
                from .cache import discard

                await discard(self.driver.store.root, [self.env], cache == "all")
            if startup.get("clearHistory"):
                clear_history(directory)
        prepare_browsing(directory, self.browsing)
        port_file = directory / "DevToolsActivePort"
        port_file.unlink(missing_ok=True)
        pending = self.driver.pw.chromium.launch_persistent_context(
            str(directory),
            headless=not headed,
            executable_path=self.driver.executable,
            chromium_sandbox=True,
            proxy=route,
            env={
                k: v
                for k, v in os.environ.items()
                if k
                in (
                    "PATH",
                    "LANG",
                    "LC_ALL",
                    "DISPLAY",
                    "WAYLAND_DISPLAY",
                    "HOME",
                    "TMPDIR",
                    "XDG_RUNTIME_DIR",
                    "XAUTHORITY",
                    "TZ",
                )
            },
            **options,
            **context_options(self.preferences),
        )
        self.context = await acquire_context(pending)
        self.stack.push_async_callback(self.context.close)
        self.contexts["default"] = self.context
        self.browser = self.context.browser
        self.endpoint = await _debug_endpoint(port_file)
        session = await self.browser.new_browser_cdp_session()
        try:
            info = await session.send("SystemInfo.getProcessInfo")
            self.pid = next(
                p["id"] for p in info["processInfo"] if p["type"] == "browser"
            )
        finally:
            await session.detach()
        from .resources import process_start

        self._pid_start = process_start(self.pid)
        if startup.get("requireNetwork"):
            await require_network(self.browser, route, check_url)
        block_media = self.browsing.get("blockMedia", False)
        if limit or block_media:
            from .resource_limits import enable_resource_limits

            close = await enable_resource_limits(
                self.browser, limit, block_media=block_media
            )
            self.stack.push_async_callback(close)
        await configure_context(self.context, self.browsing)
        if startup.get("clearCookies"):
            await self.context.clear_cookies()
        if pending_cookies := saved.get("startupCookies"):
            try:
                await self.context.add_cookies(pending_cookies)
            except Exception:
                raise Error("invalid_cookies") from None
        if paths:
            await verify_extensions(self.context, paths)
        if not self.context.pages:
            await self.context.new_page()
        if not ignore_urls:
            urls = self.profile["urls"]
            if startup.get("restoreTabs") and self.mode != "temporary":
                urls = restore_urls(urls, saved.get("lastTabs", ()))
            for i, url in enumerate(urls):
                page = await self.context.new_page() if i else self.context.pages[0]
                await _open_start_page(page, url, route is not None)
            if not urls and startup.get("showHome"):
                await self.page.set_content(home_page(self.profile))
        self.phase = "running"
        # A lost controller pipe can skip the disconnect event entirely.
        self.browser.once("disconnected", self._on_disconnected)
        self.stack.callback(
            self.browser.remove_listener, "disconnected", self._on_disconnected
        )
        check(self.browser.is_connected(), "browser_disconnected", 503)

    def _on_disconnected(self, *_):
        if not self.stopping:
            return self.driver.schedule(self.stop())

    def _save_tabs(self, snapshot):
        store_private(self.driver.store, self.env, "lastTabs", snapshot.finish())

    async def resources(self):
        """Measure this browser on demand. Concurrent readers share one sample."""
        from .resources import Sampler, sample

        check(
            self.phase not in ("starting", "stopping", "stopped"),
            "not_running",
            409,
        )
        generation = self.id
        if self._probe is None or self._probe.done() or self._probe_id != generation:
            if self.driver._sampler is None:
                self.driver._sampler = Sampler()
            self._probe = self.driver.schedule(
                sample(self.pid, self._pid_start, self.closed, self.driver._sampler)
            )
            self._probe_id = generation

            def discard(done):
                # A failed probe's traceback can retain the entire API request.
                if self._probe is done:
                    self._probe = self._probe_id = None
                self.driver._observe(done)

            self._probe.add_done_callback(discard)
        result = await asyncio.shield(self._probe)
        check(not self.stopping, "not_running", 409)
        check(generation == self.id, "instance_changed", 409)
        return dict(id=self.env, instanceId=generation, **result)

    def info(self):
        return dict(
            id=self.env,
            instanceId=self.id,
            **({"headed": True} if self.headed else {}),
            mode=self.mode,
            policy=self.policy,
            size=list(self.size),
            preferences=dict(self.preferences),
            browsing=dict(self.browsing),
            state=self.phase,
            created=self.created,
            pid=getattr(self, "pid", None),
            contexts=list(self.contexts),
            proxyServer=self.proxy["server"] if self.proxy else None,
        )

    @property
    def page(self):
        return self.context.pages[0]

    async def new_context(self, proxy=None, *, preferences=None):
        check(self.phase == "running", "instance_busy", 409)
        generation = self.id
        overrides = context_options(self.preferences, preferences)
        ident = new_id()
        route = await self._route(proxy, ident) if proxy else None
        try:
            pending = self.browser.new_context(
                proxy=route,
                viewport=dict(zip(("width", "height"), self.size)),
                **overrides,
            )
            context = await acquire_context(pending)
            try:
                await configure_context(context, self.browsing)
                # Closing can precede delivery of the new context. A listener
                # added below would then miss the only close notification.
                check(
                    not self.stopping
                    and generation == self.id
                    and context.is_closed() is not True,
                    "task_ended",
                    409,
                )
            except BaseException as failure:
                await rollback(context.close(), failure)
                raise
        except BaseException as failure:
            if ident in self.routes:
                await rollback(self.release_route(ident), failure)
            raise
        self.contexts[ident] = context

        def on_close(*_):
            self.contexts.pop(ident, None)
            if ident in self.routes:
                self.driver.schedule(self.release_route(ident))

        context.once("close", on_close)
        return context

    async def checkpoint(self):
        """Cooperative boundary before an automated step."""
        generation = self.id
        if (
            self.phase == "pause_requested"
            and self.paused_until <= asyncio.get_running_loop().time()
        ):
            # A delayed timer must not turn an expired request into a handoff.
            from .control import _timeout

            await _timeout(self)
        elif self.phase == "pause_requested":
            self.control_source = "automation"
            # A confirmed human handoff claims the task, even if it is
            # released before the initial connection ticket expires.
            self.attachment_pending = False
            if self.start_owner is not None:
                # The original task may finish after release, but a failed
                # handshake must never stop a confirmed human handoff.
                self.start_owner.handed_off = True
            self.phase = "paused"
            self.ready.clear()
        await self.ready.wait()
        check(self.phase == "running" and generation == self.id, "task_ended", 409)
        self.control_source = "automation"

    async def finish(self):
        if self.mode != "resident":
            await self.stop()

    async def stop(self):
        if self.stopping:
            await self.closed.wait()
            return
        self.stopping = True
        self.phase = "stopping"
        self.ready.set()
        if self.timeout_task is not None:
            from .control import _forget

            _forget(self)
        opening = getattr(self.driver, "_opening", {}).get(self)
        if opening and opening is not asyncio.current_task() and not opening.done():
            # The launch may still own a browser reply. Join its rollback first,
            # before closing routes, deleting the profile or releasing capacity.
            opening.cancel()
            self.stack.push_async_callback(
                asyncio.gather, opening, return_exceptions=True
            )
        try:
            await protected(self.stack.aclose())
        finally:
            self.phase = "stopped"
            if self.driver.running.get(self.env) is self:
                self.driver.running.pop(self.env)
            self.closed.set()
            if (capacity := getattr(self.driver, "_capacity", None)) is not None:
                capacity.set()
            if getattr(self.driver, "idle_seconds", None) is not None:
                self.driver._arm_idle()

    async def __aenter__(self):
        return self

    async def __aexit__(self, _type, failure, _traceback):
        await exit_scope(self.finish(), failure)


def _capacity_limit(value, name, code):
    if value is None and (raw := os.environ.get(name)):
        check(re.fullmatch(r"[1-9][0-9]{0,15}", raw), code)
        value = int(raw)
    check(value is None or (type(value) is int and value > 0), code)
    return value


class Driver:
    """An optional idle timeout releases Playwright, never the profile lock."""

    def __init__(
        self,
        root=None,
        executable=None,
        *,
        idle_seconds=None,
        max_instances=None,
        max_starting=None,
        external_cdp=False,
    ):
        self.max_instances = _capacity_limit(
            max_instances, "BB_MAX_INSTANCES", "invalid_max_instances"
        )
        self.max_starting = _capacity_limit(
            max_starting, "BB_MAX_STARTING", "invalid_max_starting"
        )
        check(type(external_cdp) is bool)
        self.external_cdp = external_cdp
        self._window_layout = None
        self._sampler = None
        self._starting = 0
        self._capacity = (
            asyncio.Event() if self.max_instances or self.max_starting else None
        )
        if idle_seconds is not None:
            check(type(idle_seconds) in (int, float), "invalid_idle_timeout")
            try:
                idle_seconds = float(idle_seconds)
            except OverflowError:
                raise Error("invalid_idle_timeout") from None
            check(0 < idle_seconds < float("inf"), "invalid_idle_timeout")
        self.store = Store(root or os.environ.get("BB_DATA", "var"), exclusive=True)
        self.executable = executable or os.environ.get("BB_CHROME") or None
        self.idle_seconds = idle_seconds
        self.running = {}
        self.tasks = set()
        self._cache_measuring = None
        self.pw = None
        self._entered = False
        self._closing = None
        self._transition = None
        self._timer = None
        self._waiters = 0
        self._opening = {}
        self._retiring = {}

    def schedule(self, coro):
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)
        return t

    async def __aenter__(self):
        if self._closing is not None:
            check(self._closing.done(), "driver_closing", 409)
            self.store = Store(self.store.root, exclusive=True)
            if self._retiring:
                for env in self._retiring.keys() - self.store.data["profiles"].keys():
                    del self._retiring[env]
            self._closing = None
        self.store.ensure_owner()
        check(not self._entered, "driver_already_started", 409)
        self._entered = True
        if self.idle_seconds is None:
            try:
                await self._ensure_runtime()
            except BaseException as failure:
                await rollback(self.close(), failure)
                raise
        return self

    async def __aexit__(self, _type, failure, _traceback):
        await exit_scope(self.close(), failure)

    def _cancel_idle(self):
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _idle(self):
        return (
            self._entered
            and self.pw is not None
            and not self.running
            and not self._opening
            and not self._waiters
        )

    def _arm_idle(self):
        if self.idle_seconds is not None and self._timer is None and self._idle():
            # call_later uses the event loop's monotonic clock.
            self._timer = asyncio.get_running_loop().call_later(
                self.idle_seconds, self._expire
            )

    def _expire(self):
        self._timer = None
        if self._idle():
            # Remove the retiring process from circulation before yielding.
            old, self.pw = self.pw, None
            self._begin_transition(old)

    async def _retire_browser(self, env, mode, pid, birth):
        await _wait_browser_exit(pid, birth)
        if mode != "temporary" and env in self.store.data["profiles"]:
            from ._closing import process_exited

            if not process_exited(pid, birth):
                # A bounded wait may expire before Chromium has flushed its files.
                # At most one identity per saved profile, no timer or Session.
                self._retiring[env] = pid, birth

    def check_retiring(self, env):
        if previous := self._retiring.get(env):
            from ._closing import process_exited

            check(process_exited(*previous), "environment_busy", 409)
            del self._retiring[env]

    def _controller_exited(self, runtime):
        if self.pw is not runtime:
            return
        for item in self.running.values():
            if pid := getattr(item, "pid", None):
                item.stack.push_async_callback(
                    self._retire_browser, item.env, item.mode, pid, item._pid_start
                )
        if self._entered:
            self._cancel_idle()
            self.pw = None
            self._begin_transition(runtime)

    def _begin_transition(self, old=None):
        # A new launch can reserve a slot while awaiting this transition. Only
        # sessions present at disconnection belong to the departing controller.
        retiring = tuple(self.running.values()) if old is not None else ()
        task = self.schedule(self._change_runtime(old, retiring))
        # An eager task factory may complete the operation inside create_task.
        self._transition = None if task.done() else task
        task.add_done_callback(self._observe)
        return task

    async def _change_runtime(self, old, retiring):
        try:
            if old is not None:
                try:
                    await old.stop()
                finally:
                    if retiring:
                        await asyncio.gather(
                            *(s.stop() for s in retiring), return_exceptions=True
                        )
            else:
                from .controller import start_controller

                self.pw = await start_controller(
                    self._controller_exited,
                    manager=None if self.external_cdp else async_playwright(),
                )
        finally:
            self._transition = None
            self._arm_idle()

    @staticmethod
    def _observe(task):
        # All callers may have cancelled while the operation was in flight.
        if not task.cancelled():
            task.exception()

    async def _ensure_runtime(self):
        # Only controller transitions are shared. Browser launches stay parallel.
        while self.pw is None:
            check(self._entered, "driver_not_started")
            await asyncio.shield(self._transition or self._begin_transition())
        check(self._entered, "driver_not_started")

    async def close(self):
        """Finish pending launches and release the data root exactly once."""
        if self._closing is None:
            self._entered = False
            if self._capacity is not None:
                self._capacity.set()
            self._cancel_idle()
            self._closing = asyncio.create_task(self._shutdown())
        await asyncio.shield(self._closing)

    async def _shutdown(self):
        try:
            if getattr(self, "_bit_rpa", None) is not None:
                from .bit_rpa import close_rpa

                await close_rpa(self)
            # Do not tear down an exit stack while _open still adds resources.
            await asyncio.gather(*self._opening.values(), return_exceptions=True)
            if self.running:
                from ._closing import close_many

                # Preserve shutdown's best-effort policy, including when one
                # exit stack fails. Always join the remaining sessions first.
                await close_many(self)
            await asyncio.gather(*self.tasks, return_exceptions=True)
        finally:
            try:
                if self.pw is not None:
                    await self.pw.stop()
            finally:
                self.pw = None
                self._sampler = None
                self.store.close()

    def _cache_targets(self, environments, include_extension_cache):
        self.store.ensure_owner()
        check(self._closing is None, "driver_closed", 409)
        check(type(include_extension_cache) is bool)
        check(0 < len(environments) <= 100)
        ids = dict.fromkeys(key_id(v) for v in environments)
        for ident in ids:
            check(ident in self.store.data["profiles"], "not_found", 404)
            check(ident not in self.running, "environment_busy", 409)
            self.check_retiring(ident)
        return ids

    async def cache_usage(
        self, *environments, include_extension_cache=False, include_storage=False
    ):
        """Estimate logical bytes in rebuildable caches without reserving a browser."""
        from .cache_scan import measure

        check(type(include_storage) is bool)
        ids = self._cache_targets(environments, include_extension_cache)
        return await measure(self, ids, include_extension_cache, include_storage)

    async def clear_cache(self, *environments, include_extension_cache=False):
        """Clear local browser caches for up to 100 stopped profiles."""
        from .cache import discard

        ids = self._cache_targets(environments, include_extension_cache)
        self.store._invalidate_cache_scan(ids)
        return await discard(self.store.root, ids, include_extension_cache)

    @property
    def window_layout(self):
        if self._window_layout is None:
            from .window_layout import WindowLayout

            self._window_layout = WindowLayout()
        return self._window_layout

    async def displays(self):
        """Read local X11 displays, preferring a window already owned by this driver."""
        return await self.window_layout.displays(
            (s for s in self.running.values() if s.headed and s.phase == "running"),
            allow_system=True,
        )

    async def arrange_windows(self, *, flexible=False, **options):
        """Arrange this driver's visible windows in the local X11 session."""
        windows = [
            s
            for s in self.running.values()
            if s.headed and s.phase not in ("starting", "stopping", "stopped")
        ]
        return await self.window_layout.arrange(windows, options, flexible=flexible)

    def configure(self, env_id=None, **settings):
        self.store.ensure_owner()
        old = None
        if env_id is not None:
            old = self.store.data["profiles"].get(key_id(env_id))
            check(old, "not_found", 404)
            check(env_id not in self.running, "environment_busy", 409)
        return self.store.put(settings, old)["id"]

    async def launch(
        self,
        env=None,
        *,
        mode=None,
        policy=None,
        proxy=None,
        preferences=None,
        browsing=None,
        wait_ms=_INHERIT,
        ignore_urls=False,
        start_url=None,
        headed=False,
        full_browser=False,
        extensions=(),
    ):
        """Start an isolated session, optionally with trusted local MV3 directories.

        A visible window, full_browser=True, or nonempty extensions selects full
        Chromium. An explicit executable or BB_CHROME takes precedence. Extension
        paths must be absolute. They are never saved as environment settings.
        """
        check(self._entered, "driver_not_started")
        check(
            type(headed) is bool
            and type(ignore_urls) is bool
            and type(full_browser) is bool
        )
        check(isinstance(extensions, (list, tuple)), "invalid_extension_paths")
        extensions = tuple(extensions)
        saved = env is not None
        if env is None:
            check(mode is None or mode == "temporary", "environment_required")
            p = validate_profile({"id": new_id(), "seq": 1, "mode": "temporary"})
        else:
            p = self.store.data["profiles"].get(key_id(env))
            check(p, "not_found", 404)
        env = p["id"]
        if wait_ms is _INHERIT:
            wait_ms = p.get("startup", {}).get("waitMs", 0)
        check(type(wait_ms) is int and 0 <= wait_ms <= 3600000, "invalid_wait")
        mode = p["mode"] if mode is None else mode
        setting = p["policy"] if policy is None else policy
        chosen = proxy_config(p["proxy"] if proxy is None else proxy)
        # Resolve this one-off URL before waiting, while retaining the saved
        # profile object for the identity check after a busy instance closes.
        launch_profile = p
        if start_url is not None:
            check(ignore_urls, "invalid_url_override")
            # A one-off navigation must neither restore nor replace saved tabs.
            launch_profile = validate_profile(
                {
                    **p,
                    "urls": [start_url],
                    "startup": {**p.get("startup", {}), "restoreTabs": False},
                }
            )
            ignore_urls = False
        requested = normalize_preferences(p, preferences)
        if browsing is not None:
            launch_profile = {
                **launch_profile,
                "browsing": merge_browsing(p.get("browsing", {}), browsing),
            }
        deadline = time.monotonic() + wait_ms / 1000
        # The root lock excludes other processes. There is no await between
        # checking this registry and reserving a slot, even for anonymous tasks.
        while (
            env in self.running
            or (
                self.max_instances is not None
                and len(self.running) >= self.max_instances
            )
            or (self.max_starting is not None and self._starting >= self.max_starting)
        ):
            current = self.running.get(env)
            if not wait_ms:
                if current is not None:
                    raise Error("environment_busy", 409)
                if (
                    self.max_instances is not None
                    and len(self.running) >= self.max_instances
                ):
                    raise Error("instance_limit", 429)
                raise Error("startup_limit", 429)
            remaining = deadline - time.monotonic()
            check(remaining > 0, "wait_timeout", 408)
            signal = current.closed if current is not None else self._capacity
            if current is None:
                signal.clear()
            self._waiters += 1
            try:
                async with asyncio.timeout(remaining):
                    await signal.wait()
            except TimeoutError:
                raise Error("wait_timeout", 408) from None
            finally:
                self._waiters -= 1
                self._arm_idle()
            check(time.monotonic() < deadline, "wait_timeout", 408)
            check(self._entered, "driver_not_started")
            if saved:
                check(
                    self.store.data["profiles"].get(env) is p,
                    "environment_changed",
                    409,
                )
        self.store.ensure_owner()
        check(self._entered, "driver_not_started")
        if mode != "temporary":
            self.check_retiring(env)
        item = Session(self, launch_profile, mode, setting, chosen, requested)
        self.store._invalidate_cache_scan((env,))
        self.running[env] = item
        # Include controller startup, before an _open task exists.
        self._starting += 1
        self._cancel_idle()
        try:
            await self._ensure_runtime()
            check(not item.stopping, "task_ended", 409)
            if mode == "temporary":
                directory = Path(tempfile.mkdtemp(prefix="bb-", dir=self.store.root))
                item.stack.callback(shutil.rmtree, directory, ignore_errors=True)
            else:
                directory = private_dir(private_dir(self.store.root / "profiles") / env)
            opening = asyncio.create_task(
                item._open(directory, ignore_urls, headed, full_browser, extensions)
            )
            self._opening[item] = opening
            try:
                await opening
            except asyncio.CancelledError:
                # Stopping the session does not cancel the caller's task.
                if item.stopping and not asyncio.current_task().cancelling():
                    raise Error("task_ended", 409) from None
                raise
            finally:
                del self._opening[item]
                self._arm_idle()
            check(self._entered, "driver_not_started")
            check(not item.stopping, "task_ended", 409)
            snapshot = None
            if (
                not ignore_urls
                and launch_profile.get("startup", {}).get("restoreTabs")
                and mode != "temporary"
            ):
                from .startup import TabSnapshot

                snapshot = TabSnapshot(item.context, self.schedule)
            # Consume the queue only after every fallible startup step. A
            # failed vault write must not replace the previous tab history.
            if p.get("startupCookies"):
                store_private(self.store, env, "startupCookies", [])
            if snapshot is not None:
                item.stack.callback(item._save_tabs, snapshot)
            return item
        except BaseException as failure:
            await rollback(item.stop(), failure)
            raise
        finally:
            self._starting -= 1
            if self.max_starting is not None:
                self._capacity.set()
