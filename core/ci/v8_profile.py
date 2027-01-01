# SPDX-License-Identifier: GPL-3.0-only
"""Provision only the pinned V8 builtins data needed by Linux x64 mksnapshot."""

import hashlib
import os
import subprocess
import tempfile
from pathlib import Path

# From chromium-v8-builtins-pgo/by-version/15.9.128.73/meta.json, matching
# Chromium DEPS. Do not guess a nearby version or fall back to an empty profile.
REVISION = "ac27cdef9f6b34eb0df0842974001cc4fcca4dbc"
VERSION = "15.9.128.73"
SHA256 = "8fd8c8c0d8793b6957bbcbc2b054bc71ce335546c1e7e17e7ecc1c250b009678"
URL = f"https://storage.googleapis.com/chromium-v8-builtins-pgo/by-version/{VERSION}/x64.profile"


def prepare(v8):
    revision = subprocess.check_output(
        ["git", "-C", v8, "rev-parse", "HEAD"], text=True
    ).strip()
    if revision != REVISION:
        raise ValueError("V8 builtins profile revision mismatch")
    target = v8 / "tools/builtins-pgo/profiles/x64.profile"
    target.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        pending = Path(tmp) / target.name
        subprocess.run(
            [
                "curl",
                "--fail",
                "--silent",
                "--show-error",
                "--proto",
                "=https",
                "--retry",
                "3",
                "--max-time",
                "180",
                "--compressed",
                "-o",
                pending,
                URL,
            ],
            check=True,
        )
        with pending.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != SHA256:
                raise ValueError("Invalid V8 builtins profile checksum")
        pending.replace(target)
    print(f"Verified V8 {VERSION} builtins {target.name} {SHA256}")


if __name__ == "__main__":
    prepare(Path(os.environ.get("BB_BUILD_ROOT", "core/work")) / "src/v8")
