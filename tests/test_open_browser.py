# SPDX-License-Identifier: GPL-3.0-only
"""Desktop command tests use synthetic windows and private temporary roots."""

import argparse
import asyncio
import os
import signal
import subprocess
import sys
from unittest.mock import AsyncMock, Mock

import pytest
from playwright.async_api import Error as PlaywrightError

from boringbrowser import Error, Session
from boringbrowser import __main__ as cli
from boringbrowser import open_browser as desktop
from boringbrowser.settings import Store


def arguments(*args):
    parser = argparse.ArgumentParser()
    desktop.add_open_options(parser)
    return parser.parse_args(list(args))


@pytest.fixture
def windows(monkeypatch, tmp_path):
    launches = []
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("BB_DATA", str(tmp_path / "service"))
    monkeypatch.setattr("boringbrowser.driver.async_playwright", AsyncMock)

    async def opened(session, path, ignore, headed, full, extensions):
        assert headed and ignore
        session.context = Mock(pages=[])
        session.phase = "running"
        launches.append((session, path, extensions))

    monkeypatch.setattr(Session, "_open", opened)
    return launches


async def test_named_profile_reuse_and_isolation(windows, tmp_path):
    await desktop._show(arguments("https://probe.test/?test=1", "--profile", "工作"))
    await desktop._show(arguments("--profile", "工作"))
    await desktop._show(arguments("--profile", "other"))
    first, same, other = windows
    assert first[1] == same[1] != other[1]
    assert first[0].env == same[0].env != other[0].env
    assert first[0].profile["urls"] == []
    assert first[0].mode == "persistent"
    assert first[1].is_relative_to(tmp_path / "home/.local/share/boringbrowser/desktop")
    assert not (tmp_path / "service").exists()
    assert all(item.closed.is_set() for item, *_ in windows)


async def test_cache_hint_overrides_only_one_desktop_launch(windows):
    args = ["--profile", "work"]
    await desktop._show(arguments(*args))
    first = windows[0][0]
    store = Store(first.driver.store.root)
    profile = store.data["profiles"][first.env]
    assert "browsing" not in profile
    saved = {"diskCacheMiB": 128, "muteAudio": True}
    store.put({"browsing": saved}, profile)
    before = store.file.read_bytes()
    await desktop._show(arguments(*args, "--disk-cache-mib", "64"))
    await desktop._show(arguments(*args))
    assert [item.env for item, *_ in windows] == [first.env] * 3
    assert windows[1][0].browsing == {**saved, "diskCacheMiB": 64}
    assert windows[2][0].browsing == saved
    assert store.file.read_bytes() == before


async def test_temporary_cache_hint_keeps_extensions_and_cleanup(windows, tmp_path):
    args = arguments(
        "--temporary", "--disk-cache-mib", "2047", "--extension", str(tmp_path)
    )
    await desktop._show(args)
    session, path, dirs = windows[0]
    assert session.browsing == {"diskCacheMiB": 2047}
    assert dirs == (str(tmp_path),) and not path.exists()


@pytest.mark.parametrize("value", ["0", "-1", "2048", "1.5", "64MiB"])
def test_cache_hint_rejected_before_open(value, tmp_path, monkeypatch):
    args = ["--data", str(tmp_path / "desktop"), "--disk-cache-mib", value]
    monkeypatch.setattr(sys, "argv", ["boringbrowser", "open", *args])
    monkeypatch.setattr(cli, "run_open", Mock(side_effect=AssertionError))
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2 and not list(tmp_path.iterdir())


async def test_distinct_profiles_run_while_same_profile_is_busy(
    windows, tmp_path, monkeypatch
):
    started = asyncio.Event()
    end = asyncio.Event()

    async def waiting(*_):
        started.set()
        await end.wait()

    monkeypatch.setattr(desktop, "_show_pages", waiting)
    options = ["--data", str(tmp_path / "desktop")]
    task = asyncio.create_task(desktop._show(arguments(*options)))
    try:
        await asyncio.wait_for(started.wait(), 3)
        with pytest.raises(Error, match="data_directory_busy"):
            await desktop._show(arguments(*options))
        monkeypatch.setattr(desktop, "_show_pages", AsyncMock())
        await desktop._show(arguments("--profile", "other", *options))
        assert len(windows) == 2
    finally:
        end.set()
        await task
    await desktop._show(arguments(*options))
    assert windows[-1][1] == windows[0][1]


async def test_temporary_discard_and_extension_arguments(windows, tmp_path):
    data = tmp_path / "desktop"
    first, second = str(tmp_path / "first"), str(tmp_path / "second")
    await desktop._show(
        arguments(
            "--data",
            str(data),
            "--temporary",
            "--extension",
            first,
            "--extension",
            second,
        )
    )
    session, path, dirs = windows[0]
    assert session.mode == "temporary" and dirs == (first, second)
    assert not path.exists() and not list(data.iterdir())
    assert not (tmp_path / "home").exists()


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "file:///tmp/local",
        "https://name:secret@probe.test",
        "chrome://settings/",
        "http://",
        "https://probe.test:99999/",
        "https://probe.test/x\nb",
        "https://probe.test\\bad",
    ],
)
async def test_invalid_url_rejected_before_reading_profile(windows, url, tmp_path):
    with pytest.raises(Error, match="invalid_url"):
        await desktop._show(arguments(url))
    assert not windows and not (tmp_path / "home").exists()


async def test_last_tab_releases_the_window(capsys):
    first, second = Mock(), Mock()
    first.goto = AsyncMock(side_effect=PlaywrightError("private-url"))
    second.goto = AsyncMock()
    context = Mock(pages=[first])

    async def add_page():
        context.pages.append(second)
        context.on.call_args.args[1](second)
        return second

    context.new_page = add_page
    urls = ["https://probe.test/private-url", "https://probe.test/second"]
    task = asyncio.create_task(desktop._show_pages(context, urls))
    await asyncio.sleep(0)
    assert second.goto.await_args.args == (urls[1],)
    context.pages.remove(first)
    first.once.call_args.args[1](first)
    await asyncio.sleep(0)
    assert not task.done()
    context.pages.remove(second)
    second.once.call_args.args[1](second)
    await asyncio.wait_for(task, 1)
    assert "private-url" not in capsys.readouterr().err


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_interruption_cleans_up_during_launch(tmp_path, sig):
    # An isolated process sends a signal only to itself, never the test runner.
    code = """
import asyncio, os, signal, sys
from unittest.mock import AsyncMock
from boringbrowser import __main__, driver
driver.async_playwright = AsyncMock
signum = int(sys.argv[1])
async def start(session, *args):
    os.kill(os.getpid(), signum)
    await asyncio.Event().wait()
driver.Session._open = start
sys.argv = ['boringbrowser', 'open', '--data', sys.argv[2], '--temporary']
__main__.main()
"""
    root = tmp_path / "private"
    result = subprocess.run(
        [sys.executable, "-c", code, str(int(sig)), str(root)],
        env={**os.environ, "HOME": str(tmp_path)},
        capture_output=True,
        timeout=15,
    )
    assert result.returncode == 128 + sig
    assert not result.stderr and not result.stdout
    assert root.is_dir() and not list(root.iterdir())


def test_open_rejects_conflicting_options(monkeypatch):
    monkeypatch.setattr(
        sys, "argv", ["boringbrowser", "open", "--profile", "work", "--temporary"]
    )
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2


def test_invalid_extensions_do_not_launch_or_leave_a_lock(tmp_path, monkeypatch):
    monkeypatch.setattr("boringbrowser.driver.async_playwright", AsyncMock)
    args = arguments("--data", str(tmp_path), "--extension", "relative")
    with pytest.raises(SystemExit, match="invalid_extension_path"):
        desktop.run_open(args)
    root = next(tmp_path.iterdir())
    Store(root, exclusive=True).close()


@pytest.mark.parametrize("command", ["stdio", "driver", "api", "web"])
def test_service_dispatch_unchanged(command, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["boringbrowser", command])
    monkeypatch.setattr(cli, "run_open", Mock(side_effect=AssertionError))
    monkeypatch.setattr(cli, "start", Mock())
    monkeypatch.setattr(cli, "serve", AsyncMock())
    monkeypatch.setattr(cli, "stdio", AsyncMock())
    cli.main()
    if command == "stdio":
        cli.stdio.assert_awaited_once()
    elif command == "driver":
        cli.serve.assert_awaited_once()
    else:
        assert cli.start.call_args.args[0] == (command == "web")
