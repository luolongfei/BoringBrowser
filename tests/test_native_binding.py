# SPDX-License-Identifier: GPL-3.0-only
import asyncio
import importlib.util
import os
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

from boringbrowser import proxy


@pytest.fixture(scope="module")
def binding(tmp_path_factory):
    src = Path(__file__).resolve().parents[1] / "core" / "native"
    output = tmp_path_factory.mktemp("binding") / (
        "_socks5" + sysconfig.get_config_var("EXT_SUFFIX")
    )
    flags = ["-undefined", "dynamic_lookup"] if sys.platform == "darwin" else []
    subprocess.run(
        [
            os.environ.get("CXX", "c++"),
            "-std=c++17",
            "-shared",
            "-fPIC",
            *flags,
            "-I" + sysconfig.get_path("include"),
            src / "socks5_auth.cc",
            src / "socks5_module.cc",
            "-o",
            output,
        ],
        check=True,
        timeout=60,
    )
    spec = importlib.util.spec_from_file_location("_socks5", output)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_handshakes_independent_and_terminal(binding):
    first, data = binding.begin(b"\x05\x02", b"a" * 255, b"b" * 255)
    second, _ = binding.begin(b"\x05\x02", b"x", b"y")
    assert len(data) == 513
    with pytest.raises(ConnectionError):
        binding.finish(first, b"\x01\x01")
    binding.finish(second, b"\x01\x00")
    for state in (first, second):
        with pytest.raises(ConnectionError):
            binding.finish(state, b"\x01\x00")
    for invalid in (b"", b"x" * 256):
        with pytest.raises(ConnectionError):
            binding.begin(b"\x05\x02", b"u", invalid)


@pytest.mark.parametrize("native", [True, False])
async def test_adapter_authentication(binding, monkeypatch, native):
    monkeypatch.setattr(proxy, "_native", binding if native else None)

    class Sender:
        def __init__(self):
            self.out = []

        def write(self, data):
            self.out.append(data)

    sender = Sender()

    async def try_reply(reply):
        sender.out.clear()
        r = asyncio.StreamReader()
        r.feed_data(reply)
        r.feed_eof()
        await proxy._authenticate(r, sender, b"u", "测试".encode())

    await try_reply(b"\x05\x02\x01\x00")
    assert sender.out == [b"\x05\x01\x02", b"\x01\x01u\x06" + "测试".encode()]
    for invalid in (b"\x05\x00", b"\x04\x02", b"\x05\xff"):
        with pytest.raises(ConnectionError):
            await try_reply(invalid)
        assert sender.out == [b"\x05\x01\x02"]
    for invalid in (b"\x01\xff", b"\x05\x00"):
        with pytest.raises(ConnectionError):
            await try_reply(b"\x05\x02" + invalid)
