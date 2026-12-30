# SPDX-License-Identifier: GPL-3.0-only
import os
import subprocess
from pathlib import Path


def test_native_socks5_auth(tmp_path):
    src = Path(__file__).resolve().parents[1] / "core" / "native"
    binary = tmp_path / "socks5_auth_test"
    subprocess.run(
        [
            os.environ.get("CXX", "c++"),
            "-std=c++17",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-pedantic",
            "-fno-exceptions",
            "-fno-rtti",
            "socks5_auth.cc",
            "socks5_auth_test.cc",
            "-o",
            binary,
        ],
        cwd=src,
        check=True,
        timeout=60,
    )
    subprocess.run([binary], check=True, timeout=10)
