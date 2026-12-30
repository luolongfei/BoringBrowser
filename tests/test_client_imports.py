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
        assert "playwright" in sys.modules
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
