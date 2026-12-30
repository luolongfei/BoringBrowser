# SPDX-License-Identifier: GPL-3.0-only
"""Build a non-root Linux runtime from the verified stable Debian payload."""

import argparse
import hashlib
import re
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

from candidate import browser, check_archive

PREFIX = "opt/chromium.org/chromium/"
PROGRAMS = {"chrome", "chrome-sandbox", "chrome_crashpad_handler"}
LICENSES = {"LICENSE.chromium", "LICENSE.boringbrowser", "THIRD_PARTY_NOTICES.html"}
SOURCE = LICENSES | {
    "args.gn",
    "revisions.env",
    "revisions.txt",
    "BoringBrowser-source.zip",
}
REQUIRED = PROGRAMS | {"resources.pak", "icudtl.dat", "locales/en-US.pak"}
# Match the runtime files in chrome/installer/linux/common/installer.py. Never
# include its wrapper, system integration files or repository maintenance scripts.
RESOURCE = re.compile(
    r"chrome_(?:100|200)_percent\.pak|(?:theme|ui)_resources_100_percent\.pak"
    r"|(?:v8_context_snapshot|snapshot_blob)\.bin|locales/[\w-]+\.pak"
    r"|MEIPreload/(?:manifest\.json|preloaded_data\.pb)|product_logo_\d+\.png"
    r"|lib/libc\+\+\.so|lib(?:qt[56]_shim|vk_swiftshader|GLESv2|EGL)\.so"
    r"|libvulkan\.so\.1|vk_swiftshader_icd\.json",
    re.ASCII,
)


# Chromium stores this crate's license as a path in its generated credits.
# Preserve the original credits and supply the text from the pinned upstream.
NOTICES = "THIRD_PARTY_NOTICES.html"
SUPPLEMENT = "LICENCE.better_any-0.2.1"
SUPPLEMENT_SHA256 = "769f80b5bcb42ed0af4e4d2fd74e1ac9bf843cb80c5a29219d1ef3544428a6bb"
SUPPLEMENT_REV = "320e043c27115e490236803d38a3bac84239eff5"


def needs_supplement(data):
    """Recognize the pinned pointer. Never resolve a path from a notice."""
    pending = False
    for product in data.split(b'<div class="product">'):
        for match in re.finditer(rb"<pre>\s*(\.\.?/[^\r\n<]+?)\s*</pre>", product):
            if (
                pending
                or match[1] != b"../LICENCE-Apache"
                or b'<span class="title">better_any</span>' not in product
            ):
                raise ValueError("Unresolved third-party notice")
            pending = True
    return pending


def supplemental_license(source):
    if not needs_supplement((source / NOTICES).read_bytes()):
        return None
    if (
        "Chromium " + SUPPLEMENT_REV
        not in (source / "revisions.txt").read_text().splitlines()
    ):
        raise ValueError("Unverified better_any revision")
    path = Path(__file__).resolve().parent / "notices" / SUPPLEMENT
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SUPPLEMENT_SHA256:
        raise ValueError("Incorrect better_any license")
    return data


def checksum(path, base):
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return f"{digest}  ./{path.relative_to(base).as_posix()}\n"


def copy_licenses(source, dest):
    if source.is_symlink() or not source.is_dir():
        raise ValueError("Missing candidate source")
    files = {p.name: p for p in source.iterdir()}
    if not SOURCE | {"SHA256SUMS"} <= files.keys() or any(
        not re.fullmatch(r"[A-Za-z0-9+_.-]+", p.name)
        or p.is_symlink()
        or not p.is_file()
        or not p.stat().st_size
        for p in files.values()
    ):
        raise ValueError("Incomplete or unsafe candidate source")
    expected = files.pop("SHA256SUMS").read_text().splitlines(keepends=True)
    if sorted(expected) != sorted(checksum(p, source) for p in files.values()):
        raise ValueError("Source checksum mismatch")
    advertised = (
        "ImageResponseLimit: included, disabled by default"
        in files["revisions.txt"].read_text().splitlines()
    )
    if advertised != ("0002-image-response-limit.patch" in files):
        raise ValueError("Inconsistent image experiment source")
    supplement = supplemental_license(source)
    dest.mkdir()
    if supplement is not None:
        (dest / SUPPLEMENT).write_bytes(supplement)
    for name in LICENSES:
        shutil.copyfile(files[name], dest / name)
    return advertised


def read_runtime(stream, root):
    # Read only data.tar. Never extract links or trust archive ownership/modes.
    seen = set()
    with tarfile.open(fileobj=stream, mode="r|") as data:
        for item in data:
            name = item.name.removeprefix("./")
            if name == "." and item.isdir():
                continue
            if not re.fullmatch(r"[A-Za-z0-9+_.-]+(?:/[A-Za-z0-9+_.-]+)*", name) or {
                ".",
                "..",
            }.intersection(name.split("/")):
                raise ValueError("Unsafe Debian path")
            if item.isdir() or not name.startswith(PREFIX):
                continue
            if not item.isfile():
                raise ValueError("Unexpected link or special file in runtime")
            rel = name.removeprefix(PREFIX)
            if rel not in REQUIRED and not RESOURCE.fullmatch(rel):
                continue
            if (
                rel in seen
                or not item.size
                or (rel in PROGRAMS and not item.mode & 0o111)
            ):
                raise ValueError("Invalid runtime member: " + rel)
            seen.add(rel)
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with data.extractfile(item) as src, path.open("xb") as out:
                shutil.copyfileobj(src, out)
            # In Docker the namespace sandbox runs as the unprivileged user.
            # Preserve the helper binary without installing a setuid executable.
            path.chmod(0o755 if rel in PROGRAMS else 0o644)
    # Match the installer's choice of bundled or split UI resources.
    ui = (
        {"chrome_100_percent.pak", "chrome_200_percent.pak"}
        if "chrome_100_percent.pak" in seen
        else {"theme_resources_100_percent.pak", "ui_resources_100_percent.pak"}
    )
    if (
        not REQUIRED <= seen
        or not ui <= seen
        or not {"snapshot_blob.bin", "v8_context_snapshot.bin"} & seen
    ):
        raise ValueError("Incomplete Chromium runtime")
    if browser(root) != PREFIX + "chrome":
        raise ValueError("Wrong Chromium executable")


def normalize(info):
    info.uid = info.gid = info.mtime = 0
    info.uname = info.gname = ""
    info.mode = 0o755 if info.isdir() or info.mode & 0o111 else 0o644
    return info


def build(packages, output):
    package, version, _ = check_archive(packages)
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        root = Path(tmp) / "runtime"
        root.mkdir()
        image_limit = copy_licenses(packages / "source", root / "licenses")
        with subprocess.Popen(
            ["dpkg-deb", "--fsys-tarfile", package], stdout=subprocess.PIPE
        ) as proc:
            read_runtime(proc.stdout, root)
            # tarfile stops at the first end marker. Drain any record padding.
            while proc.stdout.read(65536):
                pass
            if proc.wait():
                raise ValueError("Debian payload read failed")

        if image_limit:
            runtime = root / PREFIX
            (runtime / "image-response-limit.sha256").write_text(
                checksum(runtime / "chrome", runtime)
            )
        files = sorted(root.rglob("*"))
        manifest = root / "SHA256SUMS"
        manifest.write_text("".join(checksum(p, root) for p in files if p.is_file()))
        ready = Path(tmp) / "ready"
        ready.mkdir()
        target = ready / f"chromium-linux-amd64-{version}.tar.xz"
        with tarfile.open(target, "w:xz", preset=1, format=tarfile.USTAR_FORMAT) as tar:
            for path in [*files, manifest]:
                tar.add(path, path.relative_to(root), recursive=False, filter=normalize)
        (ready / "SHA256SUMS").write_text(checksum(target, ready))
        ready.rename(output)
        return output / target.name


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", type=Path, help="candidate directory with source/")
    parser.add_argument("output", type=Path, help="new portable artifact directory")
    args = parser.parse_args()
    print(build(args.packages, args.output))
