# SPDX-License-Identifier: GPL-3.0-only
"""Fetch a retained main-branch candidate for verification without recompiling."""

import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from zipfile import ZipFile

from parts import emit
from relink import entries

NAME = "chromium-linux-amd64-candidate"
PATCH = "0002-image-response-limit.patch"
BUILD = ".github/workflows/chromium.yml"
PARTS = ".github/workflows/chromium-parts.yml"


def origin(api, source, repo):
    if not re.fullmatch("[1-9][0-9]{0,19}", source):
        raise ValueError("Expected a workflow run ID")
    url = f"{api}/runs/{source}"
    run = json.loads(subprocess.check_output(["gh", "api", url]))
    revision = run["head_sha"]
    repository = run["repository"]
    if not (
        str(run["id"]) == source
        and run["status"] == "completed"
        and run["event"] == "workflow_dispatch"
        and run["path"] in (BUILD, PARTS)
        and run["head_branch"] == "main"
        and repository["full_name"] == run["head_repository"]["full_name"] == repo
        and repository["id"] == run["head_repository"]["id"]
        and re.fullmatch("[0-9a-f]{40}", revision)
    ):
        raise ValueError("Untrusted or incomplete candidate run")
    subprocess.run(["git", "merge-base", "--is-ancestor", revision, "HEAD"], check=True)
    artifacts = entries(f"{url}/artifacts?per_page=100", "artifacts")
    matches = [item for item in artifacts if item["name"] == NAME]
    if len(matches) != 1:
        raise ValueError("Expected exactly one retained Chromium candidate")
    record = matches[0]
    parent = record["workflow_run"]
    if not (
        parent["id"] == run["id"]
        and parent["repository_id"] == parent["head_repository_id"] == repository["id"]
        and parent["head_sha"] == revision
        and parent["head_branch"] == "main"
        and record["expired"] is False
        and datetime.fromisoformat(record["expires_at"]) > datetime.now(UTC)
        and type(record["id"]) is int
        and record["id"] > 0
        and re.fullmatch("sha256:[a-f0-9]{64}", record.get("digest") or "")
    ):
        raise ValueError("Expired or mismatched candidate artifact")
    return revision, run["path"], record


def download(api, record, packages):
    url = f"{api}/artifacts/{record['id']}/zip"
    with tempfile.TemporaryFile(dir=packages.parent) as archive:
        subprocess.run(["gh", "api", url], check=True, stdout=archive)
        archive.seek(0)
        digest = hashlib.file_digest(archive, "sha256").hexdigest()
        if record["digest"] != "sha256:" + digest:
            raise ValueError("Candidate artifact digest mismatch")
        with ZipFile(archive) as z:
            if len(z.namelist()) != len(set(z.namelist())):
                raise ValueError("Duplicate candidate entry")
            for info in z.infolist():
                if stat.S_ISLNK(info.external_attr >> 16) or not re.fullmatch(
                    r"source/|(?:source/)?[A-Za-z0-9][A-Za-z0-9_+.-]*",
                    info.orig_filename,
                ):
                    raise ValueError("Unsafe candidate entry")
            packages.mkdir()
            z.extractall(packages)


def image_limit(source, revision, workflow):
    def original(path):
        return subprocess.check_output(["git", "show", f"{revision}:core/{path}"])

    pins = original("revisions.env")
    if pins != (source / "revisions.env").read_bytes():
        raise ValueError("Changed Chromium source pins")
    with ZipFile(source / "BoringBrowser-source.zip") as z:
        if z.comment != revision.encode():
            raise ValueError("Wrong project source archive")
    revisions = (source / "revisions.txt").read_text().splitlines()
    for label, key in (
        ("BoringBrowser", None),
        ("Chromium", "CHROMIUM_REV"),
        ("depot_tools", "DEPOT_TOOLS_REV"),
    ):
        expected = revision
        if key:
            (expected,) = re.findall(rf"^{key}=([0-9a-f]{{40}})$", pins.decode(), re.M)
        if [s for s in revisions if s.startswith(label + " ")] != [
            f"{label} {expected}"
        ]:
            raise ValueError("Candidate revision mismatch: " + label)
    modes = [s for s in revisions if s.startswith("ImageResponseLimit:")]
    patch = source / PATCH
    if modes == ["ImageResponseLimit: not included"] and not patch.exists():
        return False
    if (
        modes == ["ImageResponseLimit: included, disabled by default"]
        and workflow == PARTS
        and patch.is_file()
        and patch.read_bytes() == original("experiments/" + PATCH)
    ):
        return True
    raise ValueError("Inconsistent candidate image experiment")


def main():
    if os.environ["GITHUB_REF"] != "refs/heads/main":
        raise ValueError("Run candidate rechecks on main")
    repo = os.environ["GITHUB_REPOSITORY"]
    api = f"repos/{repo}/actions"
    source = os.environ["BB_CANDIDATE_RUN"]
    revision, workflow, record = origin(api, source, repo)
    root = Path(os.environ["RUNNER_TEMP"])
    download(api, record, root / "packages")
    experiment = image_limit(root / "packages/source", revision, workflow)
    report = root / "candidate-report"
    report.mkdir(exist_ok=True)
    (report / "origin.txt").write_text(
        f"build_run={source}\nbuild_revision={revision}\nartifact_id={record['id']}\n"
        f"artifact_digest={record['digest']}\nverify_run={os.environ['GITHUB_RUN_ID']}\n"
        f"verify_revision={os.environ['GITHUB_SHA']}\n"
    )
    emit("revision", revision)
    emit("image_limit", str(experiment).lower())


if __name__ == "__main__":
    main()
