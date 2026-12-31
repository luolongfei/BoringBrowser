# SPDX-License-Identifier: GPL-3.0-only
"""In-memory contract for the packaged desktop check."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from tools import page_lifetime as probe


@pytest.fixture
def fixture():
    page = SimpleNamespace(
        set_content=AsyncMock(),
        fill=AsyncMock(),
        input_value=AsyncMock(return_value="kept"),
    )
    pages = [page]
    context = SimpleNamespace(set_offline=AsyncMock(), pages=pages)

    async def new_page():
        assert pages == [page]
        tab = SimpleNamespace(
            close=AsyncMock(side_effect=lambda: pages.remove(tab)),
            set_content=AsyncMock(),
            locator=lambda _: SimpleNamespace(count=AsyncMock(return_value=200)),
        )
        pages.append(tab)
        return tab

    context.new_page = AsyncMock(side_effect=new_page)
    return SimpleNamespace(
        context=context,
        page=page,
        browser=SimpleNamespace(version="159.0"),
        resources=AsyncMock(
            return_value={
                "pssMiB": None,
                "processes": 5,
                "cpuPercent": None,
                "sampleMs": 510,
                "id": "private",
            }
        ),
    )


async def test_counters_are_measured_only_with_one_surviving_page(fixture):
    result = await probe.observe(fixture)
    fixture.context.set_offline.assert_awaited_once_with(True)
    assert result["closed"] == fixture.context.new_page.await_count == 12
    assert result["formKept"] and fixture.page.input_value.await_count == 13
    assert [row["closed"] for row in result["samples"]] == [0, 1, 4, 8, 12]
    assert all("id" not in row and row["pssMiB"] is None for row in result["samples"])


async def test_form_loss_stops_the_check(fixture):
    fixture.page.input_value.side_effect = ["kept", ""]
    with pytest.raises(RuntimeError, match="form_or_target_lost"):
        await probe.observe(fixture)
    assert fixture.context.new_page.await_count == 1
    assert fixture.context.pages == [fixture.page]


async def test_packaged_desktop_only(monkeypatch):
    monkeypatch.delenv("BB_TEST_DESKTOP", raising=False)
    with pytest.raises(RuntimeError, match="requires_packaged_desktop"):
        await probe.run()
