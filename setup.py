# SPDX-License-Identifier: GPL-3.0-only
import os

from setuptools import Extension, setup

auth = Extension(
    "boringbrowser._socks5",
    sources=["core/native/socks5_module.cc", "core/native/socks5_auth.cc"],
    depends=["core/native/socks5_auth.h"],
    language="c++",
    extra_compile_args=["-std=c++17"],
    optional=True,
)
setup(ext_modules=[] if os.getenv("BB_PURE_PYTHON") == "1" else [auth])
