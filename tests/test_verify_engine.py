# SPDX-License-Identifier: GPL-3.0-only
"""Tiny inert files reproduce the extracted portable layout. No browser needed."""

import hashlib
import json
import os
import stat
import struct
import sys
from unittest.mock import patch

import pytest

from tools import verify_engine as engine

VERSION = "159.0.8154.112"
ARCHIVE = "f" * 64
BINARY = struct.pack("<16sHHIQ32x", b"\x7fELF\x02\x01\x01", 3, 62, 1, 0x1234)
MARKER = engine.PREFIX + engine.MARKER


def sha(data):
    return hashlib.sha256(data).hexdigest()


def seal(root):
    entries = [
        f"{sha(path.read_bytes())}  ./{path.relative_to(root).as_posix()}\n"
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.name != "SHA256SUMS"
    ]
    path = root / "SHA256SUMS"
    path.write_text("".join(entries))
    path.chmod(0o644)
    return sha(path.read_bytes())


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "engine"
    runtime = root / engine.PREFIX
    for name in engine.REQUIRED | {
        "chrome_100_percent.pak",
        "chrome_200_percent.pak",
        "v8_context_snapshot.bin",
        "locales/zh-CN.pak",
    }:
        path = runtime / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(BINARY if name in engine.PROGRAMS else b"fixture")
        path.chmod(0o755 if name in engine.PROGRAMS else 0o644)
    (root / "licenses").mkdir()
    for name in engine.LICENSES:
        path = root / "licenses" / name
        path.write_text(name)
        path.chmod(0o644)
    for folder in root.rglob("*"):
        if folder.is_dir():
            folder.chmod(0o755)
    seal(root)
    return root


def metadata(root, *, bind=True):
    report = root.parent / "candidate.txt"
    manifest = root.parent / "SHA256SUMS"
    content = (
        f"executable=/candidate/{engine.CHROME}\nversion={VERSION}\n"
        f"sha256={'a' * 64}\narchive={ARCHIVE}\n"
    )
    if bind:
        content += f"engine_manifest={sha((root / 'SHA256SUMS').read_bytes())}\n"
    report.write_text(content)
    manifest.write_text(f"{ARCHIVE}  ./chromium-linux-amd64-{VERSION}.tar.xz\n")
    return report, manifest


@pytest.mark.parametrize("bind", [False, True])
def test_cli_checks_legacy_and_bound_reports_without_archive(root, capsys, bind):
    report, manifest = metadata(root, bind=bind)
    args = [
        "verify_engine.py",
        str(root),
        "--report",
        str(report),
        "--manifest",
        str(manifest),
    ]
    with patch.object(sys, "argv", args):
        engine.main()
    result = json.loads(capsys.readouterr().out)
    assert result["declared_version"] == VERSION and result["platform"] == "linux/amd64"
    assert result["verified_files"] == len(
        (root / "SHA256SUMS").read_bytes().splitlines()
    )
    assert "files" not in result
    assert result["chrome_sha256"] == sha(BINARY) and result["report_bound"] is bind
    assert not result["image_limit_marker"]
    assert engine.verify(root)["declared_version"] is None
    assert engine.verify(root, report=report)["declared_version"] == VERSION
    assert engine.verify(root, manifest=manifest)["declared_version"] == VERSION


def test_unresolved_credit_preserves_legacy_and_binds_new_license(root):
    notice = root / "licenses" / engine.NOTICES
    notice.write_bytes(
        b'<div class="product"><span class="title">better_any</span><pre>../LICENCE-Apache\n</pre>'
    )
    seal(root)
    assert not engine.verify(root)["supplemental_notice"]
    report, _ = metadata(root)
    with pytest.raises(ValueError, match="Missing supplemental"):
        engine.verify(root, report=report)
    extra = root / "licenses" / engine.SUPPLEMENT
    extra.write_bytes(b"placeholder")
    extra.chmod(0o644)
    seal(root)
    with pytest.raises(ValueError, match="Unexpected supplemental"):
        engine.verify(root)
    with patch.object(engine, "SUPPLEMENT_SHA256", sha(extra.read_bytes())):
        report, outer = metadata(root)
        result = engine.verify(root, report=report, manifest=outer)
        assert result["supplemental_notice"] and result["report_bound"]
        notice.write_bytes(b"normal notice")
        seal(root)
        with pytest.raises(ValueError, match="Unexpected supplemental"):
            engine.verify(root)


def test_native_marker_and_split_resources(root):
    runtime = root / engine.PREFIX
    for old, new in [
        ("chrome_100_percent.pak", "theme_resources_100_percent.pak"),
        ("chrome_200_percent.pak", "ui_resources_100_percent.pak"),
        ("v8_context_snapshot.bin", "snapshot_blob.bin"),
    ]:
        (runtime / old).rename(runtime / new)
    marker = root / MARKER
    marker.write_text(f"{sha(BINARY)}  ./chrome\n")
    marker.chmod(0o644)
    seal(root)
    assert engine.verify(root)["image_limit_marker"]
    marker.write_text(f"{'0' * 64}  ./chrome\n")
    seal(root)
    with pytest.raises(ValueError, match="marker"):
        engine.verify(root)


def test_manifest_mismatch_even_when_modified_installation_is_resealed(root):
    report, _ = metadata(root)
    (root / engine.PREFIX / "resources.pak").write_text("changed")
    with pytest.raises(ValueError, match="checksum"):
        engine.verify(root)
    seal(root)
    with pytest.raises(ValueError, match="differs"):
        engine.verify(root, report=report)


def test_unreadable_subtree_fails_without_echoing_metadata(root, capsys):
    def skipped(*args, onerror):
        onerror(PermissionError("synthetic-private-path"))

    with (
        patch.object(engine.os, "fwalk", skipped),
        patch.object(sys, "argv", ["verify_engine.py", str(root)]),
        pytest.raises(SystemExit) as failure,
    ):
        engine.main()
    output = capsys.readouterr()
    assert failure.value.code != 0 and not output.out
    assert "Cannot read" in output.err and "synthetic-private-path" not in output.err


def test_changed_file_during_open_is_rejected(root):
    original = os.path.samestat

    def match_directory_only(first, second):
        return not stat.S_ISREG(first.st_mode) and original(first, second)

    with (
        patch.object(engine.os.path, "samestat", match_directory_only),
        pytest.raises(ValueError, match="changed during inspection"),
    ):
        engine.verify(root)


@pytest.mark.parametrize(
    "issue", ["version", "archive", "executable", "duplicate", "path", "extra"]
)
def test_metadata_must_identify_one_candidate(root, issue):
    report, manifest = metadata(root)
    content = report.read_text()
    if issue == "version":
        content = content.replace(VERSION, "159.0.0.1")
    if issue == "archive":
        content = content.replace(ARCHIVE, "e" * 64)
    if issue == "executable":
        content = content.replace("/candidate/", "/candidate/../")
    if issue == "duplicate":
        content += f"version={VERSION}\n"
    if issue == "path":
        manifest.write_text(manifest.read_text().replace("./", "../"))
    if issue == "extra":
        content += "unknown=1\n"
    report.write_text(content)
    with pytest.raises(ValueError):
        engine.verify(root, report=report, manifest=manifest)


@pytest.mark.parametrize(
    "name",
    [
        "licenses/THIRD_PARTY_NOTICES.html",
        "licenses/LICENSE.chromium",
        "licenses/LICENSE.boringbrowser",
        engine.PREFIX + "chrome-sandbox",
        engine.PREFIX + "locales/en-US.pak",
        engine.PREFIX + "chrome_200_percent.pak",
        engine.PREFIX + "v8_context_snapshot.bin",
    ],
)
def test_missing_member_even_if_not_in_the_manifest(root, name):
    (root / name).unlink()
    seal(root)
    with pytest.raises(ValueError):
        engine.verify(root)


@pytest.mark.parametrize("name", sorted(engine.PROGRAMS))
def test_each_executable_must_be_x64(root, name):
    path = root / engine.PREFIX / name
    body = bytearray(BINARY)
    struct.pack_into("<H", body, 18, 183)
    path.write_bytes(body)
    seal(root)
    with pytest.raises(ValueError, match="ELF"):
        engine.verify(root)


@pytest.mark.parametrize(
    "issue",
    [
        "root",
        "directory",
        "data",
        "manifest",
        "hardlink",
        "special",
        "unlisted",
        "setuid",
        "executable",
        "private",
    ],
)
def test_reject_links_special_files_and_wrong_modes(root, issue):
    runtime = root / engine.PREFIX
    if issue in ("root", "directory", "data", "manifest", "hardlink"):
        target = {
            "root": root,
            "directory": runtime / "locales",
            "manifest": root / "SHA256SUMS",
        }.get(issue, runtime / "resources.pak")
        moved = root.parent / "outside"
        target.rename(moved)
        if issue == "hardlink":
            os.link(moved, target)
        else:
            target.symlink_to(moved)
    if issue == "special":
        os.mkfifo(runtime / "fixture")
    if issue == "unlisted":
        (runtime / "unlisted").write_bytes(b"extra")
        seal(root)
    if issue == "setuid":
        (runtime / "chrome-sandbox").chmod(0o4755)
    if issue == "executable":
        (runtime / "chrome").chmod(0o644)
    if issue == "private":
        runtime.chmod(0o700)
    with pytest.raises(ValueError):
        engine.verify(root)


@pytest.mark.parametrize("prefix", ["../", "/", "./../", "./"])
def test_manifest_entries_cannot_escape_or_duplicate(root, prefix):
    path = root / "SHA256SUMS"
    first = path.read_text().splitlines(keepends=True)[0]
    path.write_text(path.read_text() + first.replace("./", prefix))
    with pytest.raises(ValueError, match="inventory"):
        engine.verify(root)
