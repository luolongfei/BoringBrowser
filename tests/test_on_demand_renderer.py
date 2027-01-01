# SPDX-License-Identifier: GPL-3.0-only
"""Only the speculative renderer switch may change on a full Chromium launch."""

import pytest

from boringbrowser import Driver
from boringbrowser.desktop import browser_options, on_demand_renderer
from boringbrowser.image_features import merge_image_feature


@pytest.mark.parametrize("key", ["args", "ignore_default_args"])
def test_conflicting_flags_fail_before_mutation(key):
    options = {key: ["--disable-features=Other"]}
    with pytest.raises(ValueError, match="Conflicting"):
        on_demand_renderer(options)
    assert options == {key: ["--disable-features=Other"]}


def test_does_not_displace_extension_or_native_image_settings():
    options = browser_options(None, ("/extension",))
    on_demand_renderer(options)
    merge_image_feature(options, 1024)
    assert "--enable-automation" in options["args"]
    assert "--load-extension=/extension" in options["args"]
    assert options["args"][-1].endswith(",ImageResponseLimit:max_bytes/1024")
    assert options["args"][-2].endswith(",SpareRendererForSitePerProcess")


async def test_process_switches_and_two_live_pages(tmp_path, monkeypatch):
    async with Driver(tmp_path) as driver:

        async def read_flags():
            async with await driver.launch(full_browser=True) as task:
                cdp = await task.browser.new_browser_cdp_session()
                try:
                    flags = (await cdp.send("Browser.getBrowserCommandLine"))[
                        "arguments"
                    ]
                finally:
                    await cdp.detach()
                assert "--enable-automation" in flags
                assert not {
                    "--no-sandbox",
                    "--disable-site-isolation-trials",
                    "--ignore-certificate-errors",
                    "--single-process",
                } & set(flags)
                assert await task.page.evaluate("navigator.webdriver") is True
                await task.page.set_content('<input id="draft" value="kept">')
                other = await task.context.new_page()
                await other.set_content("<h1>second</h1>")
                assert await other.text_content("h1") == "second"
                await other.close()
                assert await task.page.input_value("#draft") == "kept"
                (disabled,) = [s for s in flags if s.startswith("--disable-features=")]
                return disabled

        monkeypatch.delenv("BB_ON_DEMAND_RENDERER", raising=False)
        normal = await read_flags()
        monkeypatch.setenv("BB_ON_DEMAND_RENDERER", "1")
        assert await read_flags() == normal + ",SpareRendererForSitePerProcess"
        monkeypatch.setenv("BB_ON_DEMAND_RENDERER", "0")
        assert await read_flags() == normal
