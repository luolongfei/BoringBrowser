# SPDX-License-Identifier: GPL-3.0-only
"""Fetch a pinned portable build for an isolated benchmark, never for release."""

import json
import os
import re
import subprocess
from pathlib import Path

from parts import trusted_revision
from recheck import PARTS, download, image_limit
from relink import BENCH, entries

NAME = "chromium-linux-amd64-portable"


def validate(run, artifact, repo, number, sha):
    parent = artifact["workflow_run"]
    if not (
        str(parent["id"]) == str(run["id"]) == number
        and run["event"] == "workflow_dispatch"
        and run["status"] == "completed"
        and run["conclusion"] == "success"
        and run["path"] == PARTS
        and run["head_branch"] == parent["head_branch"] == BENCH
        and run["head_sha"] == parent["head_sha"] == sha
        and run["repository"]["full_name"]
        == run["head_repository"]["full_name"]
        == repo
        and run["repository"]["id"]
        == run["head_repository"]["id"]
        == parent["repository_id"]
        == parent["head_repository_id"]
        and artifact["name"] == NAME
        and artifact["expired"] is False
        and type(artifact["id"]) is int
        and artifact["id"] > 0
        and re.fullmatch("sha256:[0-9a-f]{64}", artifact["digest"])
    ):
        raise ValueError("Unexpected benchmark build or artifact")


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    number = os.environ["BB_CANDIDATE_RUN"]
    sha = os.environ["BB_CANDIDATE_REVISION"]
    if not re.fullmatch("[1-9][0-9]{0,19}", number):
        raise ValueError("Invalid build ID")
    trusted_revision(sha)
    subprocess.run(
        [
            "git",
            "diff",
            "--quiet",
            sha,
            "HEAD",
            "--",
            "core/ci/v8_profile.py",
            "core/experiments",
        ],
        check=True,
    )
    api = f"repos/{repo}/actions"
    url = f"{api}/runs/{number}"
    run = json.loads(subprocess.check_output(["gh", "api", url]))
    records = entries(f"{url}/artifacts?per_page=100", "artifacts")
    (artifact,) = [r for r in records if r["name"] == NAME]
    validate(run, artifact, repo, number, sha)
    portable = Path(os.environ["RUNNER_TEMP"]) / "portable"
    download(api, artifact, portable)
    if not image_limit(portable / "source", sha, PARTS):
        raise ValueError("Expected the same optional image experiment as v0.3.14")
    print(f"Verified build {number} revision {sha} artifact {artifact['digest']}")


if __name__ == "__main__":
    main()
