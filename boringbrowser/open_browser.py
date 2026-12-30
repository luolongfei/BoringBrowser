# SPDX-License-Identifier: GPL-3.0-only
"""Open full Chromium with a dedicated local profile and no server."""

import asyncio
import hashlib
import signal
import sys
from argparse import ArgumentTypeError
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from .settings import Error, check, private_dir, validate_profile


def _disk_cache_mib(value: str) -> int:
    from .browsing import MAX_DISK_CACHE_MIB

    if value.isascii() and value.isdecimal():
        size = int(value)
        if 1 <= size <= MAX_DISK_CACHE_MIB:
            return size
    raise ArgumentTypeError(f"expected an integer from 1 to {MAX_DISK_CACHE_MIB}")


def add_open_options(parser):
    parser.add_argument("urls", nargs="*", metavar="URL", help="HTTP(S) pages")
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--profile", default="default", metavar="NAME")
    profile.add_argument(
        "--temporary", action="store_true", help="Discard data on exit"
    )
    parser.add_argument(
        "--data", type=Path, metavar="DIR", help="Private desktop data root"
    )
    parser.add_argument(
        "--disk-cache-mib",
        type=_disk_cache_mib,
        metavar="N",
        help="Suggest a Chromium disk cache size for this launch only (1–2047 MiB)",
    )
    parser.add_argument(
        "--extension",
        action="append",
        default=[],
        metavar="DIR",
        help="Absolute path to a trusted unpacked MV3 extension (repeatable)",
    )


@contextmanager
def _storage(args):
    # Do not inherit BB_DATA from the API service. A driver locks its entire
    # directory, so distinct desktop profiles need distinct storage roots.
    base = private_dir(args.data.expanduser()) if args.data else None
    if args.temporary:
        with TemporaryDirectory(prefix="bb-desktop-", dir=base) as root:
            yield Path(root)
        return
    base = base or private_dir(Path.home() / ".local/share/boringbrowser/desktop")
    # The display name never becomes a path component.
    key = hashlib.sha256(args.profile.encode()).hexdigest()
    yield private_dir(base / f"profile-{key}")


async def _show(args):
    from .driver import Driver

    args.profile = args.profile.strip()
    validate_profile({"id": "cli", "seq": 1, "name": args.profile, "urls": args.urls})
    for url in args.urls:
        try:
            check(urlsplit(url).port != 0, "invalid_url")
        except ValueError:
            raise Error("invalid_url") from None
        check(
            "\\" not in url and all(c.isprintable() and not c.isspace() for c in url),
            "invalid_url",
        )

    with _storage(args) as root:
        async with Driver(root) as driver:
            env = None
            if not args.temporary:
                profiles = driver.store.data["profiles"]
                if profiles:
                    env, saved = next(iter(profiles.items()))
                    check(
                        len(profiles) == 1
                        and saved["name"] == args.profile
                        and saved["mode"] == "persistent",
                        "unexpected_desktop_profile",
                    )
                else:
                    env = driver.configure(name=args.profile, mode="persistent")
            options = dict(headed=True, ignore_urls=True, extensions=args.extension)
            if args.disk_cache_mib is not None:
                options["browsing"] = {"diskCacheMiB": args.disk_cache_mib}
            session = await driver.launch(env, **options)
            await _show_pages(session.context, args.urls)


async def _show_pages(context, urls):
    from playwright.async_api import Error as PlaywrightError

    # On some desktops the application survives the last window. Do not keep
    # its profile locked until the entire application exits.
    closed = asyncio.Event()

    def last_page(*_):
        if not context.pages:
            closed.set()

    def watch(page):
        page.once("close", last_page)

    context.once("close", lambda *_: closed.set())
    context.on("page", watch)
    for page in context.pages:
        watch(page)
    last_page()

    for index, url in enumerate(urls):
        if closed.is_set():
            return
        try:
            page = await context.new_page() if index else context.pages[0]
            await page.goto(url, wait_until="commit", timeout=30000)
        except PlaywrightError:
            if closed.is_set():
                return
            # Leave Chromium's error page visible without logging the URL.
            print(f"Could not load page {index + 1}", file=sys.stderr)
    await closed.wait()


async def _interactive(args):
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    interrupted = None
    previous = {}

    def stop(signum):
        nonlocal interrupted
        if interrupted is None:
            interrupted = signum
            task.cancel()

    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.getsignal(sig)
            loop.add_signal_handler(sig, stop, sig)
        await _show(args)
    except asyncio.CancelledError:
        if interrupted is None:
            raise
    finally:
        for sig, handler in previous.items():
            loop.remove_signal_handler(sig)
            signal.signal(sig, handler)
    return 128 + interrupted if interrupted else 0


def run_open(args):
    from playwright.async_api import Error as PlaywrightError

    try:
        code = asyncio.run(_interactive(args))
    except Error as exc:
        raise SystemExit(exc.code) from None
    except PlaywrightError:
        raise SystemExit(
            "Could not open Chromium. Check the display and run "
            "'python -m playwright install --no-shell chromium'."
        ) from None
    except (OSError, ValueError):
        raise SystemExit("Cannot open the desktop data directory.") from None
    if code:
        raise SystemExit(code)
