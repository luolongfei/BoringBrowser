# SPDX-License-Identifier: GPL-3.0-only
"""Exercise autoplay permissions with an offline, same-origin navigation."""

import base64
import io
import wave
from pathlib import Path

import pytest

from boringbrowser import Driver


def player_page():
    # Digital silence avoids sound output while the HTML element stays unmuted.
    data = io.BytesIO()
    with wave.open(data, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(16000))
    source = base64.b64encode(data.getvalue()).decode("ascii")
    return f"""
        <!doctype html>
        <audio autoplay loop preload="auto"></audio>
        <button>Play</button>
        <script>
          const clip = document.querySelector('audio');
          const report = state => console.log('audio:' + state);
          const play = () => clip.play().catch(error => report(error.name));
          clip.onplaying = () => report('playing');
          clip.onerror = () => report('decode-error');
          clip.addEventListener('canplay', play, {{ once: true }});
          document.querySelector('button').onclick = play;
          clip.src = 'data:audio/wav;base64,{source}';
        </script>
    """


async def playback_after_click(page, role, name):
    # Polling the new document via a locator can itself grant user activation.
    # Observe the media event without touching the destination page.
    async with page.expect_console_message(
        lambda message: message.text.startswith("audio:")
    ) as result:
        await page.get_by_role(role, name=name).click()
    return (await result.value).text


@pytest.mark.parametrize("full", [False, True], ids=["default", "full"])
async def test_limit_autoplay_requires_a_click_on_the_player_page(tmp_path, full):
    origin = "http://127.0.0.1"
    pages = {
        origin + "/enter": '<a href="/player">Open</a>',
        origin + "/player": player_page(),
    }

    async def serve(route):
        if route.request.url not in pages:
            return await route.abort()
        await route.fulfill(content_type="text/html", body=pages[route.request.url])

    async with Driver(tmp_path) as driver:
        if full and not (
            driver.executable or Path(driver.pw.chromium.executable_path).is_file()
        ):
            pytest.skip("Full Chromium is optional")
        profile = driver.configure(mode="temporary", browsing={"limitAutoplay": True})
        # A direct navigation can block both cases. Entering through a link on
        # the same origin distinguishes Chromium's default from the stricter policy.
        for override in ({"limitAutoplay": False}, None):
            async with await driver.launch(
                profile, browsing=override, full_browser=full
            ) as session:
                await session.context.set_offline(True)
                await session.context.route("**/*", serve)
                page = session.page
                await page.goto(origin + "/enter")
                result = await playback_after_click(page, "link", "Open")
                if override is None:
                    assert result == "audio:NotAllowedError"
                    result = await playback_after_click(page, "button", "Play")
                assert result == "audio:playing"
