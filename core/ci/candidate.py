# SPDX-License-Identifier: GPL-3.0-only
"""Inspect one GitHub build artifact without installing maintainer scripts."""

import hashlib
import os
import re
import struct
import subprocess
import sys
from pathlib import Path


def browser(root):
    choices = []
    for binary in root.rglob("*"):
        if binary.name not in ("chrome", "chromium", "chromium-browser"):
            continue
        if (
            binary.is_symlink()
            or not binary.is_file()
            or not os.access(binary, os.X_OK)
        ):
            continue
        # Exclude the wrapper, partial headers, objects and shared libraries
        # without an entry point. Both ET_EXEC and position-independent ET_DYN
        # binaries are valid on amd64.
        with binary.open("rb") as stream:
            head = stream.read(64)
        if len(head) != 64 or not head.startswith(b"\x7fELF\x02\x01\x01"):
            continue
        kind, machine, version, entry = struct.unpack_from("<HHIQ", head, 16)
        if kind not in (2, 3) or machine != 62 or version != 1 or not entry:
            continue
        relative = binary.relative_to(root).as_posix()
        if binary.resolve() != root.resolve() / relative or not re.fullmatch(
            r"[a-zA-Z0-9.+_/-]+", relative
        ):
            raise ValueError("Unsafe executable path")
        choices.append(relative)
    if len(choices) != 1:
        raise ValueError("Expected one Chromium ELF executable")
    return choices[0]


def check_archive(directory):
    (package,) = directory.glob("*.deb")
    name = re.fullmatch(
        r"(chromium-browser-stable)_([0-9]+(?:\.[0-9]+){3})-1_amd64\.deb", package.name
    )
    if not name or package.is_symlink() or not package.is_file():
        raise ValueError("Unexpected stable Debian package")
    with package.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if (directory / "SHA256SUMS").read_text().strip() != digest + "  ./" + package.name:
        raise ValueError("Candidate checksum mismatch")
    for field, expected in (
        ("Package", name[1]),
        ("Architecture", "amd64"),
        ("Version", name[2] + "-1"),
    ):
        result = subprocess.check_output(["dpkg-deb", "-f", package, field], text=True)
        if result.strip() != expected:
            raise ValueError("Unexpected package " + field)
    return package, name[2], digest


def unpack(directory, root):
    package, version, digest = check_archive(directory)
    root.mkdir(mode=0o755, exist_ok=False)
    subprocess.run(["dpkg-deb", "--extract", package, root], check=True)
    # Chromium's staging directory can be 0750. The read-only test mount is
    # consumed by another unprivileged user in a network-isolated container.
    root.chmod(0o755)
    executable = browser(root)
    return {
        "executable": "/candidate/" + executable,
        "version": version,
        "sha256": digest,
    }


if __name__ == "__main__":
    for k, v in unpack(Path(sys.argv[1]), Path(sys.argv[2])).items():
        print(f"{k}={v}")
