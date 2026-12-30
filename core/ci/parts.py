# SPDX-License-Identifier: GPL-3.0-only
"""Bound, fingerprint and combine ccache file backends on clean Linux runners."""

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
from pathlib import Path

SHARDS = 8
PARTS = ("common", *(f"part-{i}" for i in range(SHARDS)))
MB = 1_000_000
LIMIT = 9000  # Leave a separate 1 GB margin for archive overhead.
COMMON_MAX = 1800


def emit(name, value):
    print(f"{name}={value}")
    if output := os.getenv("GITHUB_OUTPUT"):
        with open(output, "a") as stream:
            print(f"{name}={value}", file=stream)


def allocation(reported, live):
    used = max(reported, live)
    if min(reported, live) < 0 or used > 2500 * MB:
        raise ValueError(
            "Not enough free repository cache. Inspect existing builds first."
        )
    return LIMIT - math.ceil(used / MB)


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
    emit(
        "prefix",
        f"bb-linux-v1-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}",
    )


def backend(path, *, readonly=False):
    return path.resolve().as_uri() + ("|read-only" if readonly else "")


def measure(directory):
    """Include per-file tar headers and padding in the admission estimate."""
    count = 0
    size = 0
    h = hashlib.sha256()
    for entry in sorted(directory.rglob("*")):
        if entry.is_symlink():
            raise ValueError("Unexpected symlink in compiler cache")
        if entry.is_dir():
            size += 1024
            continue
        if not entry.is_file():
            raise ValueError("Unexpected cache entry")
        with entry.open("rb") as stream:
            file_hash = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                file_hash.update(chunk)
            digest = file_hash.digest()
        name = entry.relative_to(directory).as_posix()
        h.update(name.encode() + b"\x00" + digest)
        size += entry.stat().st_size + 1024
        if entry.name != "CACHEDIR.TAG":
            count += 1
    return dict(digest=h.hexdigest(), files=count, bytes=size + 32768)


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


def seal(base, graph, name, available):
    if not 1 <= available <= LIMIT:
        raise ValueError("Invalid cache allocation")
    limit = min(available, COMMON_MAX) if name == "common" else available
    stamp = identity(graph, name)
    data = base / name / "data"
    info = measure(data)
    before = info["bytes"]
    # The file backend has no automatic eviction. Avoid pruning unless the
    # measured payload would risk evicting an earlier shard from GitHub.
    if before > limit * MB:
        target = int(limit * 0.91)
        subprocess.run(
            [
                "ccache",
                "--trim-dir",
                str(data),
                "--trim-max-size",
                f"{target}MB",
                "--trim-method",
                "mtime",
            ],
            check=True,
        )
        info = measure(data)
    if info["bytes"] > limit * MB or not info["files"]:
        raise ValueError(
            f"Invalid cache size: {info['bytes']} bytes, {info['files']} entries"
        )
    (base / name / "index.json").write_text(
        json.dumps(dict(**stamp, **info), sort_keys=True) + "\n"
    )
    emit("cache_bytes", info["bytes"])
    emit("trimmed_bytes", max(0, before - info["bytes"]))
    if name == "common":
        emit("leaf_mb", (available - math.ceil(info["bytes"] / MB)) // SHARDS)


def verify(base, graph, name):
    meta = json.loads((base / name / "index.json").read_text())
    expected = identity(graph, name)
    data = base / name / "data"
    info = measure(data)
    if meta != {**expected, **info} or not info["files"]:
        raise ValueError(f"Cache verification failed for {name}")
    print(f"Verified {name}: {info['files']} entries, {info['bytes']} bytes")
    return backend(data, readonly=True)


def configure(base, graph, name):
    if name == "link":
        return " ".join(verify(base, graph, x) for x in PARTS)
    identity(graph, name)
    paths = [] if name == "common" else [verify(base, graph, "common")]
    data = base / name / "data"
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
