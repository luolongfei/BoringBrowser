# SPDX-License-Identifier: GPL-3.0-only
"""Use synthetic profile data and a loopback server, never real device access."""

import json
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Driver, Error, settings
from boringbrowser.browsing import (
    configure_context,
    launch_options,
    merge_browsing,
    normalize_browsing,
    prepare_browsing,
)

ALL = dict.fromkeys(
    (
        "blockImages",
        "blockMedia",
        "muteAudio",
        "blockNotifications",
        "blockClipboard",
        "blockClipboardRead",
        "limitAutoplay",
        "blockTranslation",
        "blockPasswordPrompt",
        "disableGpu",
        "memorySaver",
        "doNotTrack",
        "blockLocation",
        "blockCamera",
        "blockMicrophone",
    ),
    True,
)


@pytest.mark.parametrize(
    "raw",
    [
        False,
        [],
        "",
        {"args": False},
        {"muteAudio": 1},
        {"blockImages": "no"},
        {"blockMedia": None},
    ],
)
def test_reject_invalid_controls(raw):
    with pytest.raises(Error, match="^invalid_browsing$"):
        normalize_browsing(raw)


async def test_sparse_defaults_and_closed_flag_list(tmp_path):
    assert normalize_browsing(None) == {}
    assert normalize_browsing(dict.fromkeys(ALL, False)) == {}
    assert normalize_browsing({"blockImages": True, "muteAudio": False}) == {
        "blockImages": True
    }
    assert launch_options({}) == {}
    assert launch_options(ALL) == {
        "args": [
            "--blink-settings=imagesEnabled=false",
            "--mute-audio",
            "--autoplay-policy=user-gesture-required",
            "--disable-gpu",
        ]
    }
    prepare_browsing(tmp_path, {})
    assert not list(tmp_path.iterdir())
    await configure_context(None, {})


def test_restore_originals_without_reverting_user_edits(tmp_path):
    prefs = tmp_path / "Default" / "Preferences"
    prefs.parent.mkdir()
    state = tmp_path / "Local State"
    initial = {"translate": {"enabled": True, "language": "fr"}, "keep": [1, 2]}
    prefs.write_text(json.dumps(initial))
    prior = {"performance_tuning": {"high_efficiency_mode": {"state": 0}}, "keep": True}
    state.write_text(json.dumps(prior))
    prepare_browsing(tmp_path, ALL)
    prepare_browsing(tmp_path, ALL)
    assert (
        json.loads(state.read_text())["performance_tuning"]["high_efficiency_mode"][
            "state"
        ]
        == 2
    )
    assert "language" not in (tmp_path / ".bb-browsing.json").read_text()
    data = json.loads(prefs.read_text())
    assert data["translate"]["enabled"] is False
    assert data["credentials_enable_service"] is False
    assert data["enable_do_not_track"] is True
    data["credentials_enable_service"] = True
    data["keep"].append(3)
    prefs.write_text(json.dumps(data))
    prepare_browsing(tmp_path, {"doNotTrack": True})
    assert json.loads(state.read_text()) == prior
    initial.update(keep=[1, 2, 3], credentials_enable_service=True)
    assert json.loads(prefs.read_text()) == {**initial, "enable_do_not_track": True}
    prepare_browsing(tmp_path, {})
    assert json.loads(prefs.read_text()) == initial
    assert not (tmp_path / ".bb-browsing.json").exists()


def test_interrupted_write_can_be_recovered(tmp_path, monkeypatch):
    state = tmp_path / "Local State"
    state.write_text('{"keep":42}')
    atomic = settings.atomic

    def interrupt(path, data):
        atomic(path, data)
        if path == state:
            raise OSError("synthetic failure")

    with monkeypatch.context() as patch:
        patch.setattr(settings, "atomic", interrupt)
        with pytest.raises(Error, match="^invalid_browsing$"):
            prepare_browsing(tmp_path, {"memorySaver": True})
    prepare_browsing(tmp_path, {})
    restored = json.loads(state.read_text())
    assert restored["keep"] == 42
    assert "state" not in restored["performance_tuning"]["high_efficiency_mode"]


@pytest.mark.parametrize(
    "bad", ["{", "[]", '{"translate":4}', '{"enable_do_not_track":"private"}']
)
def test_invalid_preferences_are_never_replaced(tmp_path, bad):
    path = tmp_path / "Default" / "Preferences"
    path.parent.mkdir()
    path.write_text(bad)
    with pytest.raises(Error, match="^invalid_browsing$"):
        prepare_browsing(tmp_path, ALL)
    assert path.read_text() == bad
    assert not (tmp_path / "Local State").exists()


@pytest.mark.parametrize(
    "name", ["Default", "Default/Preferences", "Local State", ".bb-browsing.json"]
)
def test_reject_linked_preference_paths(tmp_path, name):
    path = tmp_path / name
    path.parent.mkdir(exist_ok=True)
    path.symlink_to(tmp_path / "outside")
    with pytest.raises(Error, match="^invalid_browsing$"):
        prepare_browsing(tmp_path, ALL)
    assert path.is_symlink()
    assert not (tmp_path / "outside").exists()


def local_site(requests):
    async def serve(request):
        requests[request.path] = request.headers.getall("DNT", [])
        if request.path == "/page":
            return web.Response(
                content_type="text/html",
                text='<img src="/picture"><audio src="/audio" preload="auto"></audio>',
            )
        return web.Response(status=404)

    app = web.Application()
    app.router.add_get("/{path}", serve)
    return TestServer(app, host="127.0.0.1")


async def permissions(page):
    return await page.evaluate("""async () => Object.fromEntries(await Promise.all(
        ['notifications', 'clipboard-read', 'clipboard-write', 'geolocation',
         'camera', 'microphone'].map(async name => [
            name, (await navigator.permissions.query({name})).state
         ])
    ))""")


async def check_native_settings(page, enabled):
    await page.goto("chrome://settings/")
    expected = {
        "translate.enabled": not enabled,
        "credentials_enable_service": not enabled,
        "enable_do_not_track": enabled,
        "performance_tuning.high_efficiency_mode.state": 2 if enabled else 0,
    }
    actual = await page.evaluate(
        """async keys => Object.fromEntries(
            (await chrome.settingsPrivate.getAllPrefs())
              .filter(p => keys.includes(p.key)).map(p => [p.key, p.value])
        )""",
        list(expected),
    )
    assert actual == expected


@pytest.mark.parametrize("full", [False, True], ids=["default", "full"])
async def test_controls_across_real_restarts(tmp_path, full):
    requests = {}
    async with Driver(tmp_path / "profiles") as driver, local_site(requests) as site:
        if full and not (
            driver.executable or Path(driver.pw.chromium.executable_path).is_file()
        ):
            pytest.skip("Full Chromium is optional")
        url = str(site.make_url("/page"))
        env = driver.configure(urls=[url], browsing=ALL)
        for override in (None, dict.fromkeys(ALL, False)):
            requests.clear()
            enabled = override is None
            async with await driver.launch(
                env, full_browser=full, browsing=override
            ) as task:
                assert task.info()["browsing"] == (ALL if enabled else {})
                page = task.page
                await page.wait_for_load_state()
                await page.wait_for_function(
                    "document.querySelector('audio').error !== null"
                )
                assert requests["/page"] == (["1"] if enabled else [])
                assert ("/picture" in requests) is not enabled
                assert ("/audio" in requests) is not enabled
                if enabled:
                    first = page
                    page = await task.context.new_page()
                    await first.close()
                    await page.goto(url)
                    async with await task.new_context() as other:
                        assert not other.pages
                        child = await other.new_page()
                        await child.goto(url)
                        assert set((await permissions(child)).values()) == {"denied"}
                    assert set((await permissions(page)).values()) == {"denied"}
                else:
                    baseline = await permissions(page)
                    assert baseline["geolocation"] != "denied"
                    async with await task.browser.new_context() as other:
                        await configure_context(other, {"blockLocation": True})
                        child = await other.new_page()
                        await child.goto(url)
                        results = await permissions(child)
                        assert results["geolocation"] == "denied"
                        assert results["clipboard-write"] != "denied"
                        assert await permissions(page) == baseline
                if full:
                    assert await page.evaluate("navigator.doNotTrack") == (
                        "1" if enabled else None
                    )
                    await check_native_settings(page, enabled)
        assert driver.store.data["profiles"][env]["browsing"] == ALL


async def test_full_chromium_receives_disk_cache_hint(tmp_path):
    async with Driver(tmp_path) as driver:
        if not (
            driver.executable or Path(driver.pw.chromium.executable_path).is_file()
        ):
            pytest.skip("Full Chromium is optional")
        env = driver.configure(browsing={"diskCacheMiB": 64})
        async with await driver.launch(env, full_browser=True) as task:
            assert task.info()["browsing"] == {"diskCacheMiB": 64}
            session = await task.browser.new_browser_cdp_session()
            try:
                result = await session.send("Browser.getBrowserCommandLine")
                args = result["arguments"]
                assert [a for a in args if a.startswith("--disk-cache-size")] == [
                    "--disk-cache-size=67108864"
                ]
            finally:
                await session.detach()


async def test_clipboard_read_can_be_denied_without_denying_writes(tmp_path):
    async with Driver(tmp_path) as driver, local_site({}) as site:
        url = str(site.make_url("/page"))
        async with await driver.launch(
            browsing={"blockClipboardRead": True}
        ) as session:
            other = await session.new_context()
            for page in (session.page, await other.new_page()):
                await page.goto(url)
                grants = await permissions(page)
                assert grants["clipboard-read"] == "denied"
                assert grants["clipboard-write"] != "denied"


@pytest.mark.parametrize("limit", [-1, 1.5, "12", True, None, 2**21, [], {}])
def test_invalid_image_threshold(limit):
    with pytest.raises(Error, match="invalid_browsing"):
        normalize_browsing({"blockImages": True, "imageLimitKiB": limit})


def test_image_threshold_only_replaces_global_image_flag_when_enabled():
    limited = {"blockImages": True, "imageLimitKiB": 42}
    assert normalize_browsing(limited) == limited
    assert launch_options(limited) == {}
    assert merge_browsing(limited, {"imageLimitKiB": 7}) == {
        **limited,
        "imageLimitKiB": 7,
    }
    assert merge_browsing(limited, {"blockImages": False}) == {}
    assert launch_options(merge_browsing(limited, {"imageLimitKiB": 0})) == {
        "args": ["--blink-settings=imagesEnabled=false"]
    }
    assert limited == {"blockImages": True, "imageLimitKiB": 42}
    with pytest.raises(Error, match="invalid_browsing"):
        normalize_browsing({"imageLimitKiB": 1})
