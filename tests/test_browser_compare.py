# SPDX-License-Identifier: GPL-3.0-only
"""Check the offline fixtures and the boundary of the measured process tree."""

import pytest

from boringbrowser import Driver
from tools.browser_compare import PAGE, check_isolation, form_cycles, total_pss


@pytest.mark.parametrize(
    "mode,driver,display,expected",
    [
        ("desktop", 123.41, 2.2, 125.61),
        ("headless", 123.41, None, 123.41),
        ("headless", None, None, None),
        ("desktop", 123.41, None, None),
    ],
)
def test_total_pss(mode, driver, display, expected):
    assert (
        total_pss(dict(mode=mode, driver_tree_pss_mib=driver, xvfb_pss_mib=display))
        == expected
    )


@pytest.mark.parametrize("on_demand", [False, True])
async def test_local_frames_and_form(tmp_path, monkeypatch, on_demand):
    monkeypatch.setenv("BB_ON_DEMAND_RENDERER", str(int(on_demand)))
    async with Driver(tmp_path) as driver:
        async with await driver.launch(full_browser=True) as session:
            await session.page.set_content(PAGE)
            times = await form_cycles(session.page, 2)
            assert len(times) == 2 and min(times) > 0
            await check_isolation(session.page, on_demand)
