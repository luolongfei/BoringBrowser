# SPDX-License-Identifier: GPL-3.0-only
"""Measure module boundaries in fresh interpreters, independent of test order."""

import subprocess
import sys
from textwrap import dedent


def isolated(program):
    subprocess.run([sys.executable, "-c", dedent(program)], check=True, timeout=20)


def test_remote_calls_and_gateway_do_not_load_browser_or_vault():
    isolated("""
        import asyncio, sys
        import boringbrowser as bb
        from boringbrowser import Client, Error, __main__ as cli

        async def run():
            async with Client("http://127.0.0.1:8831", "sample-only") as client:
                async def call(path, **data):
                    assert path == "/v1/groups" and not data
                    return []
                client.call = call
                assert await client.groups() == []

        asyncio.run(run())
        cli.start = lambda admin, sock, host: None
        sys.argv = ["boringbrowser", "api"]
        cli.main()
        assert bb.Client is Client and bb.Error is Error
        assert all(name in dir(bb) for name in bb.__all__)
        assert not hasattr(bb, "UnknownSymbol")
        for module in ("playwright", "cryptography.fernet", "boringbrowser.driver"):
            assert module not in sys.modules, module
        from boringbrowser import Driver, Session
        assert bb.Driver is Driver and bb.Session is Session
        assert "playwright" not in sys.modules
    """)


def test_idle_supervisor_and_settings_only_calls_defer_playwright():
    isolated("""
        import asyncio, sys, tempfile
        from pathlib import Path
        from boringbrowser.server import API, Driver
        from boringbrowser.driver import async_playwright

        async def run():
            with tempfile.TemporaryDirectory() as root:
                async with Driver(Path(root), idle_seconds=60) as driver:
                    api = API(driver, None)
                    row = await api.dispatch("/browser/add", {"name": "Test"}, "*")
                    page = await api.dispatch("/browser/list", {}, "*")
                    assert page["list"] == [row]
                    assert driver.pw is None and not driver.running
                    assert "playwright" not in sys.modules
                    assert "boringbrowser.controller" not in sys.modules
                    assert "boringbrowser.bit_tools_xlsx" not in sys.modules
                    assert "boringbrowser.bit_tools_paste" not in sys.modules

        asyncio.run(run())
        # Creating the manager imports the real library but launches nothing.
        assert async_playwright() is not None
        assert "playwright.async_api" in sys.modules
    """)


def test_local_types_do_not_load_the_remote_client():
    isolated("""
        import sys
        from boringbrowser import Driver, Session, Error
        assert "boringbrowser.client" not in sys.modules
        from boringbrowser import *
        assert Client.__module__ == "boringbrowser.client"
        assert Error.__module__ == "boringbrowser.settings"
    """)
