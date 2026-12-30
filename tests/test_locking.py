# SPDX-License-Identifier: GPL-3.0-only
import asyncio
import subprocess
import sys

import pytest

from boringbrowser import Driver, Error, Session
from boringbrowser.settings import Store


async def test_directory_locked_before_enter_across_processes(tmp_path):
    """An API worker must never delete a profile held by an independent SDK."""
    driver = Driver(tmp_path)
    env = driver.configure(name="local")
    code = """
import asyncio, sys
from boringbrowser import Driver, Error
from boringbrowser.api import API
async def delete():
    try:
        other=Driver(sys.argv[1])
    except Error as exc:
        print(exc.code, exc.status)
        return
    await API(other,None).dispatch('/browser/delete',{'id':sys.argv[2]},'*')
    await other.close()
    print('deleted')
asyncio.run(delete())
"""

    def other():
        return subprocess.check_output(
            [sys.executable, "-c", code, str(tmp_path), env], text=True, timeout=10
        ).strip()

    assert other() == "data_directory_busy 409"
    with pytest.raises(Error, match="data_directory_busy"):
        Driver(tmp_path)
    snapshot = Store(tmp_path)
    assert snapshot.data["profiles"][env]["name"] == "local"
    with pytest.raises(Error, match="data_directory_busy"):
        snapshot.put({"name": "forbidden"})
    assert snapshot.data == driver.store.data
    await driver.close()
    with pytest.raises(Error, match="driver_closed"):
        driver.configure(name="stale")
    assert other() == "deleted"
    with pytest.raises(Error, match="settings_changed"):
        snapshot.put({"name": "stale"})
    assert not Store(tmp_path).data["profiles"]


async def test_start_failure_releases_lock(tmp_path, monkeypatch):
    class Failed:
        async def start(self):
            raise RuntimeError("cannot start")

    monkeypatch.setattr("boringbrowser.driver.async_playwright", Failed)
    first = Driver(tmp_path)
    with pytest.raises(RuntimeError, match="cannot start"):
        async with first:
            pytest.fail("unexpected entry")
    await Driver(tmp_path).close()


async def test_anonymous_jobs_and_distinct_profiles(tmp_path, monkeypatch):
    async def opened(self, *_args):
        self.phase = "running"

    monkeypatch.setattr(Session, "_open", opened)
    driver = Driver(tmp_path)
    a, b = driver.configure(), driver.configure()
    async with driver:
        sessions = await asyncio.gather(
            driver.launch(a), driver.launch(b), *(driver.launch() for _ in range(8))
        )
        assert len(driver.running) == 10
        await asyncio.gather(*(s.stop() for s in sessions))
        assert not (tmp_path / "locks").exists()
        assert not list(tmp_path.glob("bb-*"))
    second = Driver(tmp_path)
    last = second.configure()
    await second.close()
    async with driver:
        assert last in driver.store.data["profiles"]
