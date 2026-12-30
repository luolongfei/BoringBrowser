# SPDX-License-Identifier: GPL-3.0-only
import hashlib
import io
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import portable
from test_candidate import elf


def manifest(folder):
    return "".join(
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  ./{p.name}\n"
        for p in sorted(folder.iterdir())
        if p.name != "SHA256SUMS"
    )


class PortableTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.packages = self.root / "packages"
        self.source = self.packages / "source"
        self.source.mkdir(parents=True)
        for name in portable.SOURCE:
            (self.source / name).write_text(name)
        (self.source / "SHA256SUMS").write_text(manifest(self.source))
        self.output = self.root / "portable"
        self.stage = self.root / "stage"
        self.engine = self.stage / portable.PREFIX
        for name in portable.REQUIRED | {
            "v8_context_snapshot.bin",
            "chrome_100_percent.pak",
            "chrome_200_percent.pak",
            "libvulkan.so.1",
            "MEIPreload/manifest.json",
            "locales/zh-CN.pak",
            "cron/chromium-browser",
            "chromium-browser",
            "apparmor.d/chromium-browser-stable",
        }:
            p = self.engine / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(elf() if name in portable.PROGRAMS else b"fixture")
            p.chmod(0o4755 if name == "chrome-sandbox" else 0o755)
        daily = self.stage / "etc/cron.daily/chromium-browser"
        daily.parent.mkdir(parents=True)
        daily.symlink_to("/opt/chromium.org/chromium/cron/chromium-browser")

    def payload(self, extra=None):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w") as tar:
            tar.add(self.stage, ".")
            if extra:
                tar.addfile(extra)
        data.seek(0)
        return data

    def test_relative_notice_keeps_original_and_adds_only_reviewed_license(self):
        notice = b'<div class="product"><span class="title">better_any</span>\n<pre>../LICENCE-Apache\n</pre></div>'
        (self.source / portable.NOTICES).write_bytes(notice)
        (self.source / "revisions.txt").write_text(
            "Chromium " + portable.SUPPLEMENT_REV + "\n"
        )
        (self.source / "SHA256SUMS").write_text(manifest(self.source))
        dest = self.root / "licenses"
        portable.copy_licenses(self.source, dest)
        self.assertEqual((dest / portable.NOTICES).read_bytes(), notice)
        self.assertEqual((self.source / portable.NOTICES).read_bytes(), notice)
        self.assertFalse((self.source / portable.SUPPLEMENT).exists())
        self.assertEqual(
            hashlib.sha256((dest / portable.SUPPLEMENT).read_bytes()).hexdigest(),
            portable.SUPPLEMENT_SHA256,
        )
        self.assertFalse(portable.needs_supplement(b"<pre>Complete text</pre>"))
        for invalid in (
            notice.replace(b"better_any", b"other"),
            notice.replace(b"LICENCE-Apache", b"other"),
            notice * 2,
        ):
            with self.assertRaisesRegex(ValueError, "Unresolved"):
                portable.needs_supplement(invalid)
        with patch.object(portable, "SUPPLEMENT_SHA256", "a" * 64):
            with self.assertRaisesRegex(ValueError, "Incorrect"):
                portable.supplemental_license(self.source)
        (self.source / "revisions.txt").write_text("Chromium other\n")
        with self.assertRaisesRegex(ValueError, "revision"):
            portable.supplemental_license(self.source)

    def test_archive_has_only_runtime_files_and_licenses(self):
        with (
            patch(
                "portable.check_archive",
                return_value=("test.deb", "159.0.0.1", "digest"),
            ),
            patch("portable.subprocess.Popen") as popen,
        ):
            process = popen.return_value.__enter__.return_value
            process.stdout = self.payload()
            process.wait.return_value = 0
            archive = portable.build(self.packages, self.output)
            popen.assert_called_once_with(
                ["dpkg-deb", "--fsys-tarfile", "test.deb"], stdout=subprocess.PIPE
            )
        self.assertEqual(archive.name, "chromium-linux-amd64-159.0.0.1.tar.xz")
        self.assertEqual(
            (self.output / "SHA256SUMS").read_text(), manifest(self.output)
        )
        with tarfile.open(archive) as tar:
            sums = []
            for entry in tar:
                self.assertTrue(entry.isfile() or entry.isdir())
                self.assertEqual(
                    entry.mode,
                    0o755
                    if entry.isdir()
                    or entry.name.removeprefix(portable.PREFIX) in portable.PROGRAMS
                    else 0o644,
                )
                if entry.isfile() and entry.name != "SHA256SUMS":
                    digest = hashlib.sha256(tar.extractfile(entry).read()).hexdigest()
                    sums.append(f"{digest}  ./{entry.name}\n")
            self.assertEqual(
                tar.extractfile("SHA256SUMS").read().decode(), "".join(sums)
            )
            expected = portable.REQUIRED | {
                "v8_context_snapshot.bin",
                "chrome_100_percent.pak",
                "chrome_200_percent.pak",
                "libvulkan.so.1",
                "MEIPreload/manifest.json",
                "locales/zh-CN.pak",
            }
            self.assertEqual(
                {p.name for p in tar if p.isfile()},
                {portable.PREFIX + f for f in expected}
                | {"licenses/" + f for f in portable.LICENSES}
                | {"SHA256SUMS"},
            )

    def test_only_matching_experiment_builds_include_capability_checksum(self):
        (self.source / "revisions.txt").write_text(
            "ImageResponseLimit: included, disabled by default\n"
        )
        (self.source / "SHA256SUMS").write_text(manifest(self.source))
        with self.assertRaisesRegex(ValueError, "Inconsistent image experiment"):
            portable.copy_licenses(self.source, self.root / "other")
        (self.source / "0002-image-response-limit.patch").write_text("fixture")
        (self.source / "SHA256SUMS").write_text(manifest(self.source))
        with (
            patch(
                "portable.check_archive",
                return_value=("test.deb", "159.0.0.1", "digest"),
            ),
            patch("portable.subprocess.Popen") as popen,
        ):
            process = popen.return_value.__enter__.return_value
            process.stdout = self.payload()
            process.wait.return_value = 0
            archive = portable.build(self.packages, self.output)
        with tarfile.open(archive) as tar:
            name = portable.PREFIX + "image-response-limit.sha256"
            digest = hashlib.sha256(
                tar.extractfile(portable.PREFIX + "chrome").read()
            ).hexdigest()
            data = tar.extractfile(name).read()
            self.assertEqual(data.decode(), f"{digest}  ./chrome\n")
            self.assertIn(
                f"{hashlib.sha256(data).hexdigest()}  ./{name}\n",
                tar.extractfile("SHA256SUMS").read().decode(),
            )

    def test_rejects_unsafe_members_and_missing_sandbox(self):
        for i, (name, kind) in enumerate(
            [
                ("../escape", tarfile.REGTYPE),
                ("/absolute", tarfile.REGTYPE),
                ("locales/test.pak", tarfile.SYMTYPE),
                ("lib/libc++.so", tarfile.LNKTYPE),
                ("device", tarfile.FIFOTYPE),
                ("chrome", tarfile.REGTYPE),
            ]
        ):
            item = tarfile.TarInfo(
                portable.PREFIX + name if not name.startswith("/") else name
            )
            item.type = kind
            item.linkname = "/outside"
            with self.subTest(name=name), self.assertRaises(ValueError):
                portable.read_runtime(self.payload(item), self.root / str(i))
        (self.engine / "chrome-sandbox").unlink()
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            portable.read_runtime(self.payload(), self.root / "missing")

    def test_runtime_requires_a_complete_ui_resource_pair(self):
        bundled = ("chrome_100_percent.pak", "chrome_200_percent.pak")
        split = ("theme_resources_100_percent.pak", "ui_resources_100_percent.pak")
        for name in bundled:
            (self.engine / name).unlink()
        incomplete = [(), (bundled[0], split[1])] + [(n,) for n in bundled + split]
        for i, names in enumerate(incomplete):
            with self.subTest(names=names):
                for name in names:
                    (self.engine / name).write_bytes(b"fixture")
                with self.assertRaisesRegex(ValueError, "Incomplete"):
                    portable.read_runtime(self.payload(), self.root / f"missing-ui-{i}")
                for name in names:
                    (self.engine / name).unlink()
        for name in split:
            (self.engine / name).write_bytes(b"fixture")
        dest = self.root / "split"
        portable.read_runtime(self.payload(), dest)
        for name in split:
            self.assertTrue((dest / portable.PREFIX / name).is_file())

    def test_tampered_or_linked_sources_block_output(self):
        path = self.source / "LICENSE.chromium"
        with patch(
            "portable.check_archive", return_value=("test.deb", "159.0.0.1", "digest")
        ):
            path.write_text("modified")
            with self.assertRaisesRegex(ValueError, "checksum"):
                portable.build(self.packages, self.output)
            path.unlink()
            path.symlink_to(self.source / "LICENSE.boringbrowser")
            with self.assertRaisesRegex(ValueError, "unsafe"):
                portable.build(self.packages, self.output)
        self.assertFalse(self.output.exists())

    @unittest.skipUnless(shutil.which("dpkg-deb"), "Requires Debian tools")
    def test_real_deb_needs_no_install(self):
        control = self.stage / "DEBIAN"
        control.mkdir()
        (control / "control").write_text(
            "Package: chromium-browser-stable\nVersion: 159.0.8154.112-1\n"
            "Architecture: amd64\nMaintainer: Test <local@example.test>\nDescription: fixture\n"
        )
        postinst = control / "postinst"
        postinst.write_text("#!/bin/sh\nexit 1\n")
        postinst.chmod(0o755)
        archive = self.packages / "chromium-browser-stable_159.0.8154.112-1_amd64.deb"
        subprocess.run(
            ["dpkg-deb", "-Znone", "--build", self.stage, archive], check=True
        )
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        (self.packages / "SHA256SUMS").write_text(f"{digest}  ./{archive.name}\n")
        with tarfile.open(portable.build(self.packages, self.output)) as tar:
            self.assertEqual(tar.extractfile(portable.PREFIX + "chrome").read(), elf())
