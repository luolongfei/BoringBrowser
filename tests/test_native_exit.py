# SPDX-License-Identifier: GPL-3.0-only
"""Cleanup failures must not replace a native caller's exception or cancellation."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from boringbrowser import Driver, Session
from boringbrowser.settings import validate_profile


def broken_session(driver, cleanup):
    p = validate_profile({"id": "scope", "seq": 1, "mode": "temporary"})
    s = Session(driver, p, "temporary", "fixed", None)
    s.phase = "running"
    driver.running[s.env] = s
    s.stack.push_async_callback(cleanup)
    return s


@pytest.mark.parametrize("scope", ["driver", "session"])
@pytest.mark.parametrize("error", [RuntimeError, asyncio.CancelledError, None])
async def test_exit_preserves_first_failure_and_releases_root(tmp_path, scope, error):
    driver = Driver(tmp_path, idle_seconds=60)
    cleanup = AsyncMock(side_effect=OSError("synthetic-detail"))
    primary = error("body") if error else None
    with pytest.raises(error or OSError) as captured:
        async with driver:
            if scope == "driver":
                driver.pw = SimpleNamespace(stop=cleanup)
                if primary:
                    raise primary
            else:
                async with broken_session(driver, cleanup):
                    if primary:
                        raise primary
    cleanup.assert_awaited_once()
    if primary:
        assert captured.value is primary
        assert primary.__notes__ == ["Cleanup failed: OSError"]
    else:
        assert str(captured.value) == "synthetic-detail"
    assert not driver.running
    await Driver(tmp_path).close()


async def test_start_failure_wins_over_runtime_shutdown(tmp_path, monkeypatch):
    driver = Driver(tmp_path)
    primary = RuntimeError("startup")
    cleanup = AsyncMock(side_effect=OSError("synthetic-detail"))

    async def start():
        driver.pw = SimpleNamespace(stop=cleanup)
        raise primary

    monkeypatch.setattr(driver, "_ensure_runtime", start)
    with pytest.raises(RuntimeError) as captured:
        async with driver:
            pytest.fail("failed driver entered its body")
    assert captured.value is primary and primary.__notes__ == [
        "Cleanup failed: OSError"
    ]
    cleanup.assert_awaited_once()
    await Driver(tmp_path).close()


async def test_repeated_cancellation_joins_session_cleanup(tmp_path):
    entered, cleaning, release = (asyncio.Event() for _ in range(3))

    async def close():
        cleaning.set()
        await release.wait()
        raise OSError("sensitive detail")

    async def task():
        async with Driver(tmp_path, idle_seconds=60) as driver:
            async with broken_session(driver, close):
                entered.set()
                await asyncio.Future()

    async with asyncio.timeout(4):
        job = asyncio.create_task(task())
        await entered.wait()
        job.cancel("original")
        await cleaning.wait()
        job.cancel("later")
        await asyncio.sleep(0)
        assert not job.done()
        release.set()
        with pytest.raises(asyncio.CancelledError) as captured:
            await job
        assert captured.value.args == ("original",)
        assert captured.value.__notes__ == ["Cleanup failed: OSError"]
    await Driver(tmp_path).close()
