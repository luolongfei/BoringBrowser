# SPDX-License-Identifier: GPL-3.0-only
"""Select a compatible Linux engine and assemble only verified release files."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import parts
import recheck

TAG = r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
ENGINE = r"chromium-linux-amd64-([0-9]+(?:\.[0-9]+){3})\.tar\.xz"
SOURCE = "chromium-source.zip"
PORTABLE = "chromium-linux-amd64-portable"
TESTS = "chromium-candidate-tests"
APP = "boringbrowser-linux-x64-preview"
PATCH = "core/experiments/" + recheck.PATCH


def version(root):
    def read(path):
        return tomllib.loads((root / path).read_text())

    value = read("pyproject.toml")["project"]["version"]
    versions = [
        p["version"]
        for p in read("uv.lock").get("package", [])
        if p["name"] == "boringbrowser"
    ]
    if not re.fullmatch(TAG, "v" + value) or versions != [value]:
        raise ValueError("Invalid Python version or stale uv.lock")
    for path in ("frontend", "sdk/node"):
        pkg = json.loads((root / path / "package.json").read_text())
        lock = json.loads((root / path / "package-lock.json").read_text())
        if {pkg["version"], lock["version"], lock["packages"][""]["version"]} != {
            value
        }:
            raise ValueError(f"Version mismatch in {path}")
    return value


def api(path):
    return json.loads(subprocess.check_output(["gh", "api", path]))


def compatible(revision, *, packaged=True):
    try:
        parts.trusted_revision(revision)
        paths = [PATCH, "core/ci/v8_profile.py"]
        if packaged:
            paths += [
                "core/ci/portable.py",
                "core/ci/notices",
                "core/ci/record_source.sh",
            ]
        subprocess.run(
            ["git", "diff", "--quiet", revision, "HEAD", "--", *paths], check=True
        )
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 1:
            return False
        raise
    return True


def choose(repo, releases):
    # Include previews. The GitHub "latest" endpoint excludes them.
    for release in releases:
        tag = release["tag_name"]
        if release["draft"] or not re.fullmatch(TAG, tag):
            continue
        assets = {item["name"] for item in release["assets"]}
        if SOURCE in assets and any(re.fullmatch(ENGINE, name) for name in assets):
            revision = subprocess.check_output(
                ["git", "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}"],
                text=True,
            ).strip()
            if compatible(revision):
                return tag

    # A new repository can already have a successful manual Chromium recheck.
    url = f"repos/{repo}/actions"
    runs = api(
        f"{url}/workflows/chromium-verify.yml/runs"
        "?branch=main&event=workflow_dispatch&status=success&per_page=1"
    )
    for run in runs["workflow_runs"]:
        if (
            run["head_repository"]["full_name"] == repo
            and run["path"] == ".github/workflows/chromium-verify.yml"
            and run["head_branch"] == "main"
            and run["event"] == "workflow_dispatch"
            and run["conclusion"] == "success"
            and compatible(run["head_sha"])
        ):
            items = api(f"{url}/runs/{run['id']}/artifacts")["artifacts"]
            if {PORTABLE, TESTS} <= {a["name"] for a in items if not a["expired"]}:
                # A recheck can itself be testing an older build.
                with tempfile.TemporaryDirectory() as tmp:
                    report = Path(tmp)
                    fetch_run(repo, run["id"], TESTS, report)
                    data = json.loads(
                        (report / "candidate-report/engine.json").read_text()
                    )
                    origin = (report / "candidate-report/origin.txt").read_text()
                    (revision,) = re.findall(
                        r"^build_revision=([a-f0-9]{40})$", origin, re.M
                    )
                    if data["image_limit_marker"] and compatible(
                        revision, packaged=False
                    ):
                        return str(run["id"])
    return "build"


def plan(repo):
    tag = "v" + version(Path.cwd())
    ref = os.environ["GITHUB_REF"]
    if ref not in ("refs/heads/main", "refs/tags/" + tag):
        raise ValueError(f"Expected main or the version tag {tag}")
    subprocess.run(
        ["git", "merge-base", "--is-ancestor", "HEAD", "origin/main"], check=True
    )
    releases = api(f"repos/{repo}/releases?per_page=100")
    if ref.startswith("refs/tags/") and any(r["tag_name"] == tag for r in releases):
        raise ValueError("A release or draft already exists for this tag")
    parts.emit("tag", tag)
    parts.emit("engine", choose(repo, releases))


def fetch_run(repo, run, name, dest):
    subprocess.run(
        ["gh", "run", "download", str(run), "--repo", repo, "-n", name, "-D", dest],
        check=True,
    )


def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch_release(repo, tag, pkg):
    info = api(f"repos/{repo}/releases/tags/{tag}")
    if info["draft"] or info["tag_name"] != tag:
        raise ValueError("Expected a published release")
    assets = {a["name"]: a for a in info["assets"]}
    (archive,) = [name for name in assets if re.fullmatch(ENGINE, name)]
    for name in (SOURCE, archive):
        record = assets[name]
        path = pkg / name
        with path.open("xb") as stream:
            subprocess.run(
                [
                    "gh",
                    "api",
                    "-H",
                    "Accept: application/octet-stream",
                    f"repos/{repo}/releases/assets/{record['id']}",
                ],
                check=True,
                stdout=stream,
            )
        if record["digest"] != "sha256:" + digest(path):
            raise ValueError("GitHub release digest mismatch")
    with ZipFile(pkg / SOURCE) as z:
        for name in z.namelist():
            if name in {"candidate.txt", "SHA256SUMS"} or re.fullmatch(
                r"source/[A-Za-z0-9][A-Za-z0-9_+.-]*", name
            ):
                z.extract(name, pkg)


def checked_archive(pkg):
    (archive,) = [p for p in pkg.iterdir() if re.fullmatch(ENGINE, p.name)]
    checksum = digest(archive)
    if (pkg / "SHA256SUMS").read_text() != f"{checksum}  ./{archive.name}\n":
        raise ValueError("Engine checksum mismatch")
    if f"archive={checksum}" not in (pkg / "candidate.txt").read_text().splitlines():
        raise ValueError("Archive differs from the tested candidate")
    source = pkg / "source"
    expected = sorted((source / "SHA256SUMS").read_text().splitlines())
    actual = sorted(
        f"{digest(f)}  ./{f.name}" for f in source.iterdir() if f.name != "SHA256SUMS"
    )
    if actual != expected:
        raise ValueError("Invalid Chromium source checksums")
    (revision,) = re.findall(
        r"^BoringBrowser ([0-9a-f]{40})$", (source / "revisions.txt").read_text(), re.M
    )
    if not compatible(revision, packaged=False) or not recheck.image_limit(
        source, revision, recheck.PARTS
    ):
        raise ValueError("Engine does not match the requested pins, flags or patch")
    return archive


def engine(repo, root, origin):
    pkg = root / "portable"
    pkg.mkdir()
    if re.fullmatch(TAG, origin):
        fetch_release(repo, origin, pkg)
    else:
        run = os.environ["GITHUB_RUN_ID"] if origin == "build" else origin
        fetch_run(repo, run, PORTABLE, pkg)
        fetch_run(repo, run, TESTS, pkg)
    archive = checked_archive(pkg)
    target = root / "engine"
    target.mkdir()
    with tarfile.open(archive) as tar:
        tar.extractall(target, filter="data")
    result = json.loads(
        subprocess.check_output(
            [
                sys.executable,
                "tools/verify_engine.py",
                target,
                "--manifest",
                pkg / "SHA256SUMS",
                "--report",
                pkg / "candidate.txt",
            ]
        )
    )
    print(json.dumps(result, sort_keys=True))
    if not (result["report_bound"] and result["image_limit_marker"]):
        raise ValueError("Unbound engine manifest or missing native image marker")
    parts.emit("version", result["declared_version"])
    # A fresh build ran this suite in chromium-verify.yml on this exact revision.
    if origin != "build":
        report = root / "candidate-report"
        report.mkdir()
        subprocess.run(
            ["bash", "core/ci/check_candidate.sh"],
            check=True,
            env=dict(
                os.environ,
                BB_CHROME="/candidate/opt/chromium.org/chromium/chrome",
                BB_EXPECTED_VERSION=result["declared_version"],
                BB_IMAGE_EXPERIMENT="true",
                BB_MEASURE="false",
            ),
        )
    else:
        report = pkg / "candidate-report"
    out = root / "release"
    out.mkdir()
    with ZipFile(out / SOURCE, "x", ZIP_DEFLATED) as z:
        for file in [
            pkg / "SHA256SUMS",
            pkg / "candidate.txt",
            *(pkg / "source").iterdir(),
        ]:
            z.write(file, file.relative_to(pkg).as_posix())
        z.writestr("candidate-report/engine.json", json.dumps(result, sort_keys=True))
        for name in (
            "tests.log",
            "driver-images.log",
            "image-limit.log",
            "page-lifetime.json",
        ):
            z.write(report / name, "candidate-report/" + name)
    archive.rename(out / archive.name)


def assemble(app, out, value, revision):
    wheel = f"boringbrowser-{value}-cp312-cp312-linux_x86_64.whl"
    node = f"boringbrowser-sdk-{value}.tgz"
    names = [wheel, node, "constraints.txt", "LICENSE", "BoringBrowser-source.zip"]
    if sorted((app / "SHA256SUMS").read_text().splitlines()) != sorted(
        f"{digest(app / name)}  {name}" for name in names
    ):
        raise ValueError("SDK artifact manifest mismatch")
    with ZipFile(app / "BoringBrowser-source.zip") as z:
        if z.comment != revision.encode():
            raise ValueError("Source does not match this commit")
    (archive,) = [p.name for p in out.iterdir() if re.fullmatch(ENGINE, p.name)]
    if {p.name for p in out.iterdir()} != {archive, SOURCE}:
        raise ValueError("Unexpected release files")
    for name in names:
        shutil.copyfile(app / name, out / name)
    manifest = "".join(f"{digest(f)}  {f.name}\n" for f in sorted(out.iterdir()))
    (out / "SHA256SUMS").write_text(manifest)


if __name__ == "__main__":
    repository = os.environ["GITHUB_REPOSITORY"]
    temp = Path(os.environ["RUNNER_TEMP"])
    if sys.argv[1] == "plan":
        plan(repository)
    elif sys.argv[1] == "engine":
        engine(repository, temp, os.environ["BB_ENGINE_SOURCE"])
    elif sys.argv[1] == "assemble":
        fetch_run(repository, os.environ["GITHUB_RUN_ID"], APP, temp / "app")
        assemble(
            temp / "app",
            temp / "release",
            version(Path.cwd()),
            os.environ["GITHUB_SHA"],
        )
    else:
        raise SystemExit("Expected plan, engine or assemble")
