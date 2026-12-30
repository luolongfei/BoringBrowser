# SPDX-License-Identifier: GPL-3.0-only
"""Use synthetic unpacked extensions and isolated temporary user directories."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import pytest

from boringbrowser import Driver, Error
from boringbrowser.api import API
from boringbrowser.desktop import browser_options, extension_paths, verify_extensions


def extension(directory, **extra):
    directory.mkdir()
    manifest = {"manifest_version": 3, "name": directory.name, "version": "1.0"}
    (directory / "manifest.json").write_text(json.dumps({**manifest, **extra}))
    return directory


@pytest.mark.parametrize(
    "changes",
    [
        {"manifest_version": 2},
        {"manifest_version": 3.0},
        {"name": " "},
        {"name": "n" * 76},
        {"version": None},
        {"version": "0.0.0"},
        {"version": "01"},
        {"version": "1.65536"},
        {"version": "1.0.0.0.0"},
        {"version": "1.beta"},
    ],
)
def test_invalid_manifests(tmp_path, changes):
    path = extension(tmp_path / "example", **changes)
    with pytest.raises(Error, match="invalid_extension_manifest"):
        extension_paths([path])


def test_paths_are_canonical_and_unambiguous(tmp_path):
    valid = extension(tmp_path / "本地 fixture", version="0.1.0.65535")
    resolved = str(valid.resolve())
    other = extension(tmp_path / "one,two")
    link = tmp_path / "alias"
    link.symlink_to(other, target_is_directory=True)
    assert extension_paths([str(valid), valid]) == (resolved,)
    for path in (
        other,
        link,
        tmp_path / "bad\nname",
        ".",
        "--no-sandbox",
        f"{valid}\x00",
        1,
    ):
        with pytest.raises(Error, match="invalid_extension_path"):
            extension_paths([path])
    (valid / "manifest.json").write_text("{")
    with pytest.raises(Error, match="invalid_extension_manifest"):
        extension_paths([valid])


def test_explicit_executable_has_precedence():
    args = browser_options(None, ("/one path", "/two"))
    assert args["channel"] == "chromium"
    assert "--load-extension=/one path,/two" in args["args"]
    assert "--disable-extensions-except=/one path,/two" in args["args"]
    override = browser_options("/custom/chrome", ())
    assert "channel" not in override
    assert override["args"] == ["--enable-automation"]


async def test_invalid_extension_releases_session(tmp_path):
    async with Driver(tmp_path) as driver:
        with pytest.raises(Error, match="invalid_extension_paths"):
            await driver.launch(extensions="/not-a-list")
        with pytest.raises(Error, match="invalid_extension_path"):
            await driver.launch(extensions=["./relative"])
        assert not driver.running
        assert not list(tmp_path.glob("bb-*"))


async def test_shell_stays_default_and_headed_uses_full_browser(tmp_path, monkeypatch):
    monkeypatch.delenv("BB_CHROME", raising=False)
    async with Driver(tmp_path) as driver:
        launch = AsyncMock(side_effect=Error("captured"))
        monkeypatch.setattr(driver.pw.chromium, "launch_persistent_context", launch)
        for options in ({}, {"headed": True}, {"full_browser": True}):
            with pytest.raises(Error, match="captured"):
                await driver.launch(**options)
            kwargs = launch.await_args.kwargs
            assert kwargs["chromium_sandbox"] is True
            assert kwargs.get("channel") == ("chromium" if options else None)
            assert kwargs["headless"] is not options.get("headed", False)
            assert "--no-sandbox" not in kwargs["args"]
            assert not any("extension" in flag for flag in kwargs["args"])
            assert not driver.running


@pytest.mark.parametrize("route", ["/v1/start", "/browser/open"])
async def test_http_cannot_load_local_extensions(tmp_path, monkeypatch, route):
    driver = Driver(tmp_path)
    try:
        env = driver.configure()
        session = SimpleNamespace(info=lambda: {})
        launch = AsyncMock(return_value=session)
        monkeypatch.setattr(driver, "launch", launch)
        api = API(driver, SimpleNamespace(grant=lambda _, **kwargs: {}))
        options = {
            "id": env,
            "extensions": ["/local/extension"],
            "args": ["--load-extension=/local/extension"],
        }
        try:
            await api.dispatch(route, options, "*")
        except Error as exc:
            assert 400 <= exc.status < 500
            assert launch.await_count == 0
        else:
            assert launch.await_count == 1
            assert "extensions" not in launch.await_args.kwargs
            assert "args" not in launch.await_args.kwargs
    finally:
        await driver.close()


async def test_rejects_browser_that_silently_ignores_sideloading():
    page = SimpleNamespace(
        goto=AsyncMock(), evaluate=AsyncMock(return_value=False), close=AsyncMock()
    )
    context = SimpleNamespace(new_page=AsyncMock(return_value=page))
    with pytest.raises(Error, match="extension_not_loaded"):
        await verify_extensions(context, ("/local-only",))
    page.close.assert_awaited_once()


async def test_local_mv3_worker_and_extension_page(tmp_path, monkeypatch):
    monkeypatch.delenv("BB_CHROME", raising=False)
    first = extension(
        tmp_path / "Local fixture", background={"service_worker": "worker.js"}
    )
    (first / "worker.js").write_text(
        "chrome.runtime.onInstalled.addListener(() => {});"
    )
    (first / "example.html").write_text("<h1>Local extension page</h1>")
    second = extension(tmp_path / "Workerless")
    async with Driver(tmp_path / "data") as driver:
        if not Path(driver.pw.chromium.executable_path).is_file():
            pytest.skip("Requires playwright install --no-shell chromium")
        env = driver.configure(name="local")
        async with await driver.launch(env, extensions=[first, second]) as session:
            ctx = session.context
            workers = ctx.service_workers
            worker = (
                workers[0]
                if workers
                else await ctx.wait_for_event("serviceworker", timeout=10000)
            )
            assert (
                await worker.evaluate("chrome.runtime.getManifest().name") == first.name
            )
            ident = urlsplit(worker.url).netloc
            assert len(ctx.pages) == 1
            await session.page.goto(f"chrome-extension://{ident}/example.html")
            assert await session.page.inner_text("h1") == "Local extension page"
            assert await session.page.evaluate("navigator.webdriver") is True
            assert str(first) not in json.dumps(session.info())
            assert str(first) not in json.dumps(driver.store.data)
        async with await driver.launch(env, full_browser=True) as session:
            assert not session.context.service_workers
            await session.page.set_content("<h1>Ordinary page</h1>")
            assert await session.page.inner_text("h1") == "Ordinary page"
