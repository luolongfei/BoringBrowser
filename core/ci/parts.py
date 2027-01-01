# SPDX-License-Identifier: GPL-3.0-only
"""Bound, fingerprint and combine ccache file backends on clean Linux runners."""

import argparse
import hashlib
import json
import math
import os
import re
import stat
import subprocess
from pathlib import Path

SHARDS = 8
PARTS = ("common", *(f"part-{i}" for i in range(SHARDS)))
MB = 1_000_000
LIMIT = 9000  # Leave a separate 1 GB margin for archive overhead.
COMMON_MAX = 1800
# The 159 graph measured 1,252 MB common and about 300 MB per worker
# before compression. Reserve enough per shard even at the common cap.
MIN_BUILD_MB = COMMON_MAX + 350 * SHARDS


def emit(name, value):
    print(f"{name}={value}")
    if output := os.getenv("GITHUB_OUTPUT"):
        with open(output, "a") as stream:
            print(f"{name}={value}", file=stream)


def allocation(reported, live):
    used = max(reported, live)
    if min(reported, live) < 0 or used > (LIMIT - MIN_BUILD_MB) * MB:
        raise ValueError(
            "Not enough free repository cache. Inspect existing builds first."
        )
    return LIMIT - math.ceil(used / MB)


def seed_identity(run, source, repo, *, branch="main"):
    """Only accept this repository's manual workflow on the expected branch."""
    revision = run.get("head_sha", "")
    attempt = run.get("run_attempt")
    if not (
        str(run.get("id")) == source
        and run.get("path") == ".github/workflows/chromium-parts.yml"
        and run.get("head_branch") == branch
        and run.get("event") == "workflow_dispatch"
        and run.get("status") == "completed"
        and (run.get("head_repository") or {}).get("full_name") == repo
        and type(attempt) is int
        and attempt > 0
        and re.fullmatch(r"[0-9a-f]{40}", revision)
    ):
        raise ValueError("Untrusted or incomplete cache source")
    return revision, f"bb-linux-v1-{source}-{attempt}"


def trusted_revision(revision):
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Invalid build revision")
    # Require the same Chromium, depot_tools, GN flags, patches and build steps.
    subprocess.run(["git", "merge-base", "--is-ancestor", revision, "HEAD"], check=True)
    subprocess.run(
        [
            "git",
            "diff",
            "--exit-code",
            "--quiet",
            revision,
            "HEAD",
            "--",
            "core/args.gn",
            "core/build.sh",
            "core/revisions.env",
            "core/patches",
            "core/ci/prepare",
        ],
        check=True,
    )


def seed_report(url, run, revision):
    # A report is named per run, not per attempt. Never let a name-based
    # download choose between two versions of the common manifest.
    name = "chromium-report-common"
    pages = json.loads(
        subprocess.check_output(
            ["gh", "api", "--paginate", "--slurp", f"{url}/artifacts?per_page=100"]
        )
    )
    reports = [a for p in pages for a in p["artifacts"] if a["name"] == name]
    if len(reports) != 1:
        raise ValueError("Expected one common cache report")
    report = reports[0]
    origin = report.get("workflow_run") or {}
    repository = run["head_repository"].get("id")
    if not (
        report.get("expired") is False
        and origin.get("id") == run["id"]
        and origin.get("head_branch") == "main"
        and origin.get("head_sha") == revision
        and type(repository) is int
        and origin.get("repository_id")
        == origin.get("head_repository_id")
        == repository
    ):
        raise ValueError("Expired or mismatched common cache report")
    return name


def seed(source, keys):
    if not re.fullmatch("[1-9][0-9]{0,19}", source):
        raise ValueError("Expected a workflow run number")
    repo = os.environ["GITHUB_REPOSITORY"]
    url = f"repos/{repo}/actions/runs/{source}"
    run = json.loads(subprocess.check_output(["gh", "api", url]))
    revision, _ = seed_identity(run, source, repo)
    # Retrying downstream jobs leaves the original common cache in place.
    pattern = re.compile(rf"bb-linux-v1-{source}-([1-9][0-9]*)-common")
    matches = [
        key.removesuffix("-common")
        for key in keys
        if (m := pattern.fullmatch(key)) and int(m[1]) <= run["run_attempt"]
    ]
    if not matches:
        raise ValueError("Prior common cache unavailable")
    if len(matches) != 1:
        raise ValueError("Ambiguous main-branch common cache")
    trusted_revision(revision)
    # Compare the restored cache against the original job's independent report.
    name = seed_report(url, run, revision)
    subprocess.run(
        [
            "gh",
            "run",
            "download",
            source,
            "--repo",
            repo,
            "--name",
            name,
            "--dir",
            str(Path(os.environ["RUNNER_TEMP"]) / "bb-seed"),
        ],
        check=True,
    )
    emit("seed_prefix", matches[0])
    emit("seed_revision", revision)


def import_seed(base, revision):
    # A different partition may use the same objects. The final link still
    # resolves every edge on a fresh checkout through ccache's content checks.
    old = base.parent / "bb-seed"
    report = old / "chromium" / "report"
    current = Path(os.environ["BB_BUILD_ROOT"]) / "report"
    graph = (report / "partition.sha256").read_text().strip()
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Invalid seed revision")
    for name in ("objects.sha256", "args.gn"):
        original = (report / name).read_bytes()
        if not original or original != (current / name).read_bytes():
            raise ValueError("Changed seed inputs: " + name)
    expected = (old / "bb-parts" / "common" / "index.json").read_bytes()
    if expected != (base / "common" / "index.json").read_bytes():
        raise ValueError("Seed cache does not match its build report")
    verify(base, graph, "common", revision=revision)


def quota():
    api = f"repos/{os.environ['GITHUB_REPOSITORY']}/actions"
    reported = json.loads(subprocess.check_output(["gh", "api", f"{api}/cache/usage"]))
    pages = json.loads(
        subprocess.check_output(
            ["gh", "api", "--paginate", "--slurp", f"{api}/caches?per_page=100"]
        )
    )
    live = sum(
        item["size_in_bytes"] for page in pages for item in page["actions_caches"]
    )
    emit("budget", allocation(reported["active_caches_size_in_bytes"], live))
    if source := os.environ.get("BB_SEED_RUN"):
        seed(
            source,
            (
                item["key"]
                for page in pages
                for item in page["actions_caches"]
                if item["ref"] == "refs/heads/main"
            ),
        )
    emit(
        "prefix",
        f"bb-linux-v1-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}",
    )


def backend(path, *, readonly=False):
    return path.resolve().as_uri() + ("|read-only" if readonly else "")


def inventory(directory):
    """Keep the original tar accounting, without reading contents before eviction."""
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Invalid compiler cache directory")
    files = {}
    size = 32768
    for entry in sorted(directory.rglob("*")):
        metadata = entry.lstat()
        size += 1024
        if stat.S_ISDIR(metadata.st_mode):
            continue
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise ValueError("Unexpected cache entry")
        files[entry] = metadata
        size += metadata.st_size
    return files, size


def trim(directory, limit):
    # ccache 4.9.1 interprets --trim-method mtime as atime. Use the same
    # byte budget as seal() and retain the newest records across restored jobs.
    files, before = inventory(directory)
    if before <= limit:
        return before
    # Remote manifests and results have independent keys. Evict whole files
    # like ccache does. A missing record is a normal cache miss.
    records = sorted(
        (s.st_mtime_ns, path, s.st_size + 1024)
        for path, s in files.items()
        if path.name != "CACHEDIR.TAG"
    )
    remaining = before
    victims = []
    for _, path, cost in records:
        if remaining <= limit:
            break
        victims.append(path)
        remaining -= cost
    if len(victims) == len(records):
        raise ValueError("No cache records fit the allocation")
    for path in victims:
        path.unlink()
    return before


def measure(directory):
    files, size = inventory(directory)
    count = 0
    h = hashlib.sha256()
    for entry in files:
        with entry.open("rb") as stream:
            file_hash = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                file_hash.update(chunk)
            digest = file_hash.digest()
        name = entry.relative_to(directory).as_posix()
        h.update(name.encode() + b"\x00" + digest)
        if entry.name != "CACHEDIR.TAG":
            count += 1
    return dict(digest=h.hexdigest(), files=count, bytes=size)


def identity(graph, name):
    if name not in PARTS or not re.fullmatch("[0-9a-f]{64}", graph):
        raise ValueError("Invalid build identity")
    return dict(
        part=name,
        graph=graph,
        revision=os.environ["GITHUB_SHA"],
        compiler=os.environ["CCACHE_COMPILERCHECK"],
        shards=SHARDS,
    )


def writable_part(base, name):
    if os.getenv("BB_PART", name) != name:
        raise ValueError("Cannot write to another worker's cache")
    part = base / name
    index = part / "index.json"
    if any(p.is_symlink() for p in (base, part, part / "data", index)) or (
        index.exists() and (not index.is_file() or index.stat().st_nlink != 1)
    ):
        raise ValueError("Unsafe cache path")
    return part


def seal(base, graph, name, available):
    if not 1 <= available <= LIMIT:
        raise ValueError("Invalid cache allocation")
    limit = min(available, COMMON_MAX) if name == "common" else available
    stamp = identity(graph, name)
    part = writable_part(base, name)
    data = part / "data"
    before = trim(data, limit * MB)
    info = measure(data)
    if info["bytes"] > limit * MB or not info["files"]:
        raise ValueError(
            f"Invalid cache size: {info['bytes']} bytes, {info['files']} entries"
        )
    (part / "index.json").write_text(
        json.dumps(dict(**stamp, **info), sort_keys=True) + "\n"
    )
    emit("cache_bytes", info["bytes"])
    emit("trimmed_bytes", max(0, before - info["bytes"]))
    if name == "common":
        emit("leaf_mb", (available - math.ceil(info["bytes"] / MB)) // SHARDS)


def verify(base, graph, name, *, revision=None):
    meta = json.loads((base / name / "index.json").read_text())
    expected = identity(graph, name)
    if revision is not None:
        expected["revision"] = revision
    data = base / name / "data"
    info = measure(data)
    if meta != {**expected, **info} or not info["files"]:
        raise ValueError(f"Cache verification failed for {name}")
    print(f"Verified {name}: {info['files']} entries, {info['bytes']} bytes")
    return backend(data, readonly=True)


def configure(base, graph, name):
    if name == "link":
        # A replay uses the revision in the independently validated reports.
        # Keep the current GITHUB_SHA for the source archive and build records.
        revision = os.environ.get("BB_CACHE_REVISION") or None
        if bool(revision) != bool(os.environ.get("BB_LINK_RUN")) or (
            revision and not re.fullmatch(r"[a-f0-9]{40}", revision)
        ):
            raise ValueError("Invalid replay metadata")
        return " ".join(verify(base, graph, x, revision=revision) for x in PARTS)
    identity(graph, name)
    data = writable_part(base, name) / "data"
    paths = [] if name == "common" else [verify(base, graph, "common")]
    source = os.environ.get("BB_SEED_REVISION") if name == "common" else None
    if source:
        import_seed(base, source)
        return backend(data) + "|update-mtime=true"
    data.mkdir(parents=True, exist_ok=False)
    return " ".join([*paths, backend(data)])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("quota", "setup", "seal"))
    parser.add_argument("--part", choices=(*PARTS, "link"))
    parser.add_argument("--budget", type=int)
    args = parser.parse_args()
    if args.command == "quota":
        quota()
        return
    base = Path(os.environ["RUNNER_TEMP"]) / "bb-parts"
    graph = os.environ["BB_GRAPH"]
    if args.command == "seal":
        seal(base, graph, args.part, args.budget)
    else:
        paths = configure(base, graph, args.part)
        with open(os.environ["GITHUB_ENV"], "a") as env:
            print("CCACHE_REMOTE_ONLY=1", file=env)
            print("CCACHE_REMOTE_STORAGE=" + paths, file=env)
            if args.part == "link":
                print("CCACHE_READONLY=1", file=env)


if __name__ == "__main__":
    main()
