# SPDX-License-Identifier: GPL-3.0-only
"""Reuse one complete set of Chromium caches without warming another matrix."""

import argparse
import json
import os
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from parts import PARTS, SHARDS, emit, seed_identity, trusted_revision

REPORTS = {part: f"chromium-report-{part}" for part in PARTS}
INPUTS = ("partition.sha256", "objects.sha256", "args.gn", "revisions.env")
BENCH = "bench/linux-browser-resources-v0.3.14"


def entries(url, field):
    pages = json.loads(
        subprocess.check_output(["gh", "api", "--paginate", "--slurp", url])
    )
    return (entry for page in pages for entry in page[field])


def cache_prefix(api, source, attempts, branch):
    # A retry of a later job need not have regenerated the original caches.
    # Never mix attempts or guess which of several complete sets to trust.
    stem = f"bb-linux-v1-{source}-"
    caches = entries(f"{api}/caches?per_page=100&key={stem}", "actions_caches")
    keys = Counter(c["key"] for c in caches if c["ref"] == "refs/heads/" + branch)
    complete = [
        f"{stem}{n}"
        for n in range(1, attempts + 1)
        if all(keys[f"{stem}{n}-{part}"] for part in PARTS)
    ]
    if len(complete) != 1 or any(keys[f"{complete[0]}-{part}"] != 1 for part in PARTS):
        raise ValueError("Expected one complete, unambiguous same-branch cache set")
    return complete[0]


def check_reports(url, source, revision, branch):
    pending = set(REPORTS.values())
    for artifact in entries(f"{url}/artifacts?per_page=100", "artifacts"):
        name = artifact["name"]
        if name not in REPORTS.values():
            continue
        origin = artifact.get("workflow_run") or {}
        if (
            name not in pending
            or artifact.get("expired") is not False
            or str(origin.get("id")) != source
            or origin.get("head_branch") != branch
            or origin.get("head_sha") != revision
            or origin.get("repository_id") != origin.get("head_repository_id")
        ):
            raise ValueError("Ambiguous, expired or mismatched build report: " + name)
        pending.remove(name)
    if pending:
        raise ValueError("Missing build reports: " + ", ".join(sorted(pending)))


def read(path):
    if path.is_symlink() or not path.is_file() or not (data := path.read_bytes()):
        raise ValueError(f"Missing or invalid build record: {path}")
    return data


def check_report(root, part, revision, graph, current=None):
    report = root / "chromium/report"
    recorded = read(report / "partition.sha256").decode().strip()
    if not re.fullmatch("[a-f0-9]{64}", recorded) or (
        graph is not None and recorded != graph
    ):
        raise ValueError("Partition mismatch: " + part)
    original = read(root / "bb-parts" / part / "index.json")
    index = json.loads(original)
    expected = dict(part=part, revision=revision, graph=recorded, shards=SHARDS)
    if any(index.get(k) != value for k, value in expected.items()):
        raise ValueError("Mismatched report index: " + part)
    if current is not None:
        restored = Path(os.environ["RUNNER_TEMP"]) / "bb-parts" / part / "index.json"
        if read(restored) != original:
            raise ValueError("Restored index differs from report: " + part)
        for name in INPUTS:
            if read(report / name) != current[name]:
                raise ValueError(f"Changed {name} for {part}")
    return recorded


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "verify"))
    plan = parser.parse_args().command == "plan"
    source = os.environ["BB_LINK_RUN"]
    if not re.fullmatch("[1-9][0-9]{0,19}", source):
        raise ValueError("Expected a workflow run ID")
    repo = os.environ["GITHUB_REPOSITORY"]
    api = f"repos/{repo}/actions"
    url = f"{api}/runs/{source}"
    run = json.loads(subprocess.check_output(["gh", "api", url]))
    # Never permit the benchmark branch's cached objects to reach a release.
    branch = BENCH if os.environ.get("GITHUB_REF") == f"refs/heads/{BENCH}" else "main"
    revision, _ = seed_identity(run, source, repo, branch=branch)
    trusted_revision(revision)
    prefix = cache_prefix(api, source, run["run_attempt"], branch)
    check_reports(url, source, revision, branch)
    graph = current = None
    if not plan:
        if (prefix, revision) != (
            os.environ["BB_PREFIX"],
            os.environ["BB_CACHE_REVISION"],
        ):
            raise ValueError("Changed cache source since planning")
        graph = os.environ["BB_GRAPH"]
        report = Path(os.environ["BB_BUILD_ROOT"]) / "report"
        current = {name: read(report / name) for name in INPUTS}

    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as tmp:
        args = ["gh", "run", "download", source, "--repo", repo, "--dir", tmp]
        selected = ("common",) if plan else PARTS
        for part in selected:
            args.extend(["--name", REPORTS[part]])
        subprocess.run(args, check=True)
        # gh extracts a single named artifact directly into --dir.
        for part in selected:
            root = Path(tmp) if plan else Path(tmp) / REPORTS[part]
            graph = check_report(root, part, revision, graph, current)

    if plan:
        emit("prefix", prefix)
        emit("graph", graph)
        emit("revision", revision)


if __name__ == "__main__":
    main()
