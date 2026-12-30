# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the standalone credential bootstrap in isolated working directories."""

import json
import os
import re
import runpy
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "init_env.py"
COMMAND = [sys.executable, "-I", "-S", str(SCRIPT)]
create_env = runpy.run_path(str(SCRIPT))["create_env"]


def run(directory, *args):
    return subprocess.run(
        [*COMMAND, *args], cwd=directory, capture_output=True, text=True, timeout=45
    )


def test_first_run_and_no_overwrite(tmp_path):
    result = run(tmp_path)
    path = tmp_path / ".env"
    assert result.returncode == 0
    assert list(tmp_path.iterdir()) == [path]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    contents = path.read_text(encoding="ascii")
    keys, password = contents.splitlines()
    assert keys.startswith("BB_KEYS='") and keys.endswith("'")
    ((token, groups),) = json.loads(keys[len("BB_KEYS='") : -1]).items()
    assert groups == ["default"]
    assert password.startswith("BB_ADMIN_PASSWORD=")
    password = password.removeprefix("BB_ADMIN_PASSWORD=")
    assert token != password
    again = run(tmp_path)
    assert again.returncode != 0
    assert "overwrite" in again.stderr
    assert path.read_text(encoding="ascii") == contents
    assert list(tmp_path.iterdir()) == [path]
    for credential in token, password:
        assert re.fullmatch(r"[-_a-zA-Z0-9]{43}", credential)
        assert (
            credential
            not in result.stdout + result.stderr + again.stdout + again.stderr
        )


@pytest.mark.parametrize("dangling", [True, False])
def test_dest_symlink_is_never_followed(tmp_path, monkeypatch, dangling):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "target"
    if not dangling:
        target.write_text("unchanged")
    link = tmp_path / ".env"
    link.symlink_to(target)
    with pytest.raises(FileExistsError):
        create_env()
    assert link.is_symlink()
    if dangling:
        assert not target.exists()
    else:
        assert target.read_text() == "unchanged"
    assert not list(tmp_path.glob(".env.*"))


def test_failed_flush_leaves_no_partial_file(tmp_path, monkeypatch):
    def fail(_):
        raise OSError("injected disk failure")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(OSError, match="injected"):
        create_env()
    assert not list(tmp_path.iterdir())


def test_simultaneous_creators(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    link = os.link
    ready = Barrier(2, timeout=45)

    def publish(*args, **kwargs):
        # Both writers have staged a complete file before either can publish.
        ready.wait()
        link(*args, **kwargs)

    monkeypatch.setattr(os, "link", publish)
    with ThreadPoolExecutor(max_workers=2) as pool:
        workers = [pool.submit(create_env) for _ in range(2)]
    errors = [job.exception() for job in workers if job.exception() is not None]
    assert len(errors) == 1 and isinstance(errors[0], FileExistsError)
    assert list(tmp_path.iterdir()) == [tmp_path / ".env"]
    assert len((tmp_path / ".env").read_text().splitlines()) == 2


def test_help_creates_nothing(tmp_path):
    assert run(tmp_path, "--help").returncode == 0
    assert not list(tmp_path.iterdir())
