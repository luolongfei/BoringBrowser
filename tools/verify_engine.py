# SPDX-License-Identifier: GPL-3.0-only
"""Check an extracted, trusted Linux amd64 candidate without running it."""

import argparse
import hashlib
import json
import os
import re
import stat
import struct
import sys
from pathlib import Path

# Share the packaging allowlist. Load it from this checkout, never from the engine.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core/ci"))
try:
    from portable import (
        LICENSES,
        NOTICES,
        PREFIX,
        PROGRAMS,
        REQUIRED,
        RESOURCE,
        SUPPLEMENT,
        SUPPLEMENT_SHA256,
        needs_supplement,
    )
finally:
    sys.path.pop(0)

MARKER = "image-response-limit.sha256"
CHROME = PREFIX + "chrome"
VERSION = r"[0-9]+(?:\.[0-9]+){3}"
DIGEST = r"[a-f0-9]{64}"


def small_file(path, limit=4096):
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or not 0 < info.st_size <= limit
    ):
        raise ValueError("Invalid metadata file")
    return path.read_bytes()


def metadata(report, manifest, digest):
    # Old reports cover the tar.xz and Debian file, not the extracted manifest.
    fields = {}
    if report is not None:
        for line in small_file(report).decode("ascii").splitlines():
            key, sep, value = line.partition("=")
            if not sep or key in fields:
                raise ValueError("Invalid candidate report")
            fields[key] = value
        if (
            set(fields) - {"engine_manifest"}
            != {"version", "executable", "sha256", "archive"}
            or fields["executable"] != "/candidate/" + CHROME
            or not re.fullmatch(VERSION, fields["version"])
            or not all(re.fullmatch(DIGEST, fields[k]) for k in ("sha256", "archive"))
        ):
            raise ValueError("Invalid candidate metadata")
        if fields.get("engine_manifest", digest) != digest:
            raise ValueError("Extracted manifest differs from candidate report")
    version = fields.get("version")
    if manifest is not None:
        entry = re.fullmatch(
            rf"({DIGEST})  \./chromium-linux-amd64-({VERSION})\.tar\.xz\n",
            small_file(manifest).decode("ascii"),
        )
        if not entry or fields and (entry[1], entry[2]) != (fields["archive"], version):
            raise ValueError("Archive digest or version mismatch")
        version = entry[2]
    return version, "engine_manifest" in fields


def check_elf(header):
    if (
        len(header) == 64
        and header[:7] == b"\x7fELF\x02\x01\x01"
        and header[7] in (0, 3)
    ):
        kind, arch, version, entry = struct.unpack_from("<HHIQ", header, 16)
        if kind in (2, 3) and arch == 62 and version == 1 and entry:
            return
    raise ValueError("Expected a Linux amd64 ELF executable")


def inventory(root):
    # Derive paths from the tree itself. Never open a path read from SHA256SUMS.
    def fail(error):
        # fwalk otherwise silently skips unreadable directories.
        raise error

    files = {}
    pointer = False
    for base, dirs, names, fd in os.fwalk(root, onerror=fail):
        if not dirs and not names:
            raise ValueError("Unexpected empty directory")
        for name in dirs + names:
            path = (Path(base) / name).relative_to(root).as_posix()
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            mode = stat.S_IMODE(info.st_mode) & ~0o200  # Read-only mounts are fine.
            if stat.S_ISDIR(info.st_mode):
                if mode != 0o555 or path not in {
                    "licenses",
                    "opt",
                    "opt/chromium.org",
                    PREFIX.rstrip("/"),
                    PREFIX + "locales",
                    PREFIX + "lib",
                    PREFIX + "MEIPreload",
                }:
                    raise ValueError("Unexpected directory or permissions")
                continue
            rel = path.removeprefix(PREFIX)
            executable = path.startswith(PREFIX) and rel in PROGRAMS
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or not info.st_size
                or mode != (0o555 if executable else 0o444)
            ):
                raise ValueError("Invalid engine file, link or permissions")
            if path == "SHA256SUMS":
                continue
            if path not in {"licenses/" + n for n in LICENSES | {SUPPLEMENT}} and not (
                path.startswith(PREFIX)
                and (rel in REQUIRED or rel == MARKER or RESOURCE.fullmatch(rel))
            ):
                raise ValueError("Unexpected engine file")
            with os.fdopen(
                os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd),
                "rb",
            ) as stream:
                if not os.path.samestat(info, os.fstat(stream.fileno())):
                    raise ValueError("Engine file changed during inspection")
                os.set_blocking(stream.fileno(), True)
                if executable:
                    check_elf(stream.read(64))
                    stream.seek(0)
                if path == "licenses/" + NOTICES:
                    if info.st_size > 64 * 1024**2:
                        raise ValueError("Unexpected notices size")
                    data = stream.read()
                    pointer = needs_supplement(data)
                    files[path] = hashlib.sha256(data).hexdigest()
                else:
                    files[path] = hashlib.file_digest(stream, "sha256").hexdigest()
    extra = files.get("licenses/" + SUPPLEMENT)
    if extra is not None and (not pointer or extra != SUPPLEMENT_SHA256):
        raise ValueError("Unexpected supplemental license")
    return files, pointer


def verify(root, *, report=None, manifest=None):
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError("Expected a real engine directory")
    raw = small_file(root / "SHA256SUMS", 1024**2)
    digest = hashlib.sha256(raw).hexdigest()
    version, bound = metadata(report, manifest, digest)
    files, pointer = inventory(root)
    supplied = "licenses/" + SUPPLEMENT in files
    if bound and pointer and not supplied:
        raise ValueError("Missing supplemental license")
    entries = [
        f"{checksum}  ./{name}\n".encode("ascii") for name, checksum in files.items()
    ]
    if sorted(entries) != sorted(raw.splitlines(keepends=True)):
        raise ValueError("Engine inventory or checksum mismatch")
    if not all("licenses/" + name in files for name in LICENSES):
        raise ValueError("Missing licenses or third-party notices")
    seen = {name.removeprefix(PREFIX) for name in files if name.startswith(PREFIX)}
    ui = (
        {"chrome_100_percent.pak", "chrome_200_percent.pak"}
        if "chrome_100_percent.pak" in seen
        else {"theme_resources_100_percent.pak", "ui_resources_100_percent.pak"}
    )
    if (
        not REQUIRED | ui <= seen
        or not {"snapshot_blob.bin", "v8_context_snapshot.bin"} & seen
    ):
        raise ValueError("Incomplete Chromium runtime")
    if MARKER in seen:
        expected = (files[CHROME] + "  ./chrome\n").encode("ascii")
        if files[PREFIX + MARKER] != hashlib.sha256(expected).hexdigest():
            raise ValueError("Native image marker mismatch")
    return dict(
        platform="linux/amd64",
        declared_version=version,
        verified_files=len(files),
        engine_manifest=digest,
        report_bound=bound,
        supplemental_notice=supplied,
        image_limit_marker=MARKER in seen,
        chrome_sha256=files[CHROME],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", type=Path, help="Extracted BB_ENGINE_ROOT")
    parser.add_argument("--report", type=Path, help="Trusted candidate.txt")
    parser.add_argument(
        "--manifest", type=Path, help="Outer SHA256SUMS for the archive name and digest"
    )
    args = parser.parse_args()
    try:
        result = verify(args.engine, report=args.report, manifest=args.manifest)
    except (OSError, UnicodeError):
        parser.error("Cannot read engine or metadata")
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
