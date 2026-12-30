# SPDX-License-Identifier: GPL-3.0-only
"""Exercise actual GUI processes only on the explicitly selected Xvfb worker."""

import asyncio
import json
import os
import sys
from contextlib import suppress
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from boringbrowser import Driver

pytestmark = pytest.mark.skipif(
    os.getenv("BB_TEST_DESKTOP") != "1" or not sys.platform.startswith("linux"),
    reason="Requires an isolated Linux desktop",
)


def sample_pdf():
    """A single blank page with a title distinct from its file name."""
    data = bytearray(b"%PDF-1.4\n")
    offsets = []
    for body in (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources <<>> >>",
        b"<< /Title (Desktop document) >>",
    ):
        offsets.append(len(data))
        data.extend(f"{len(offsets)} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = len(data)
    data.extend(b"xref\n0 5\n0000000000 65535 f \n")
    for offset in offsets:
        data.extend(f"{offset:010d} 00000 n \n".encode())
    data.extend(b"trailer\n<< /Size 5 /Root 1 0 R /Info 4 0 R >>\n")
    data.extend(f"startxref\n{xref}\n%%EOF\n".encode())
    return bytes(data)


def pages(visited):
    async def serve(request):
        if request.path == "/sample.pdf":
            return web.Response(body=sample_pdf(), content_type="application/pdf")
        if request.path == "/download":
            return web.Response(
                body=b"test payload",
                headers={"Content-Disposition": 'attachment; filename="sample.txt"'},
            )
        if request.path == "/ready":
            visited.set()
        return web.Response(
            text='<h1>Local test</h1><a href="/download">Download</a>'
            '<a href="/sample.pdf" download>PDF</a>',
            content_type="text/html",
        )

    app = web.Application()
    app.router.add_get("/{name}", serve)
    return TestServer(app, host="127.0.0.1")


async def test_actual_window_and_extension(tmp_path):
    sample = tmp_path / "example"
    sample.mkdir()
    (sample / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "name": "Local extension",
                "version": "1.0",
                "content_scripts": [
                    {"matches": ["http://127.0.0.1/*"], "js": ["local.js"]}
                ],
            }
        )
    )
    (sample / "local.js").write_text(
        "document.querySelector('h1').textContent = 'Extension loaded'"
    )
    async with pages(asyncio.Event()) as site, Driver(tmp_path / "user") as driver:
        assert Path(driver.executable or driver.pw.chromium.executable_path).is_file()
        async with await driver.launch(headed=True, extensions=[sample]) as task:
            page = task.page
            assert page.viewport_size is None
            page.set_default_timeout(10000)
            await page.goto(str(site.make_url("/one")))
            await page.get_by_text("Extension loaded", exact=True).wait_for()
            await page.goto(str(site.make_url("/two")))
            await page.go_back()
            assert page.url == str(site.make_url("/one"))
            await page.go_forward()
            assert page.url == str(site.make_url("/two"))
            async with page.expect_download() as result:
                await page.get_by_text("Download", exact=True).click()
            downloaded = await result.value
            assert downloaded.suggested_filename == "sample.txt"
            assert (await downloaded.path()).read_bytes() == b"test payload"


async def test_bookmark_persists_only_in_its_profile(tmp_path):
    bookmark = {"title": "Local bookmark", "url": "https://bookmark.test/example"}
    async with Driver(tmp_path / "user") as driver:
        profile = driver.configure(name="work")
        other = driver.configure(name="other")
        async with await driver.launch(profile, headed=True) as task:
            await task.page.goto("chrome://bookmarks/")
            saved = await task.page.evaluate(
                "b => chrome.bookmarks.create(b)", bookmark
            )
        for env in (other, profile):
            async with await driver.launch(env, headed=True) as task:
                await task.page.goto("chrome://bookmarks/")
                found = await task.page.evaluate(
                    "url => chrome.bookmarks.search({url})", bookmark["url"]
                )
                if env == other:
                    assert found == []
                else:
                    (restored,) = found
                    assert restored["id"] == saved["id"]
                    assert restored["title"] == bookmark["title"]
                    assert restored["url"] == bookmark["url"]


async def test_pdf_preview_and_download(tmp_path):
    async with (
        pages(asyncio.Event()) as site,
        Driver(tmp_path / "user") as driver,
        await driver.launch(headed=True) as task,
    ):
        page = task.page
        page.set_default_timeout(10000)
        await page.goto(str(site.make_url("/one")))
        async with page.expect_download() as result:
            await page.locator("a[download]").click()
        downloaded = await result.value
        assert downloaded.suggested_filename == "sample.pdf"
        assert (await downloaded.path()).read_bytes() == sample_pdf()

        await page.goto(str(site.make_url("/sample.pdf")), wait_until="commit")
        # Chromium sets the tab title from PDF metadata after parsing.
        # The viewer's outer HTML document has no title.
        cdp = await task.context.new_cdp_session(page)
        try:
            async with asyncio.timeout(10):
                while True:
                    target = (await cdp.send("Target.getTargetInfo"))["targetInfo"]
                    if target["title"] == "Desktop document":
                        break
                    await asyncio.sleep(0.05)
        finally:
            await cdp.detach()


async def test_open_command_releases_profile(tmp_path):
    seen = asyncio.Event()
    async with pages(seen) as site:
        root = tmp_path / "desktop"
        for _ in range(2):
            seen.clear()
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "boringbrowser",
                "open",
                "--data",
                str(root),
                "--profile",
                "review",
                str(site.make_url("/ready")),
                stdout=asyncio.subprocess.DEVNULL,
            )
            try:
                await asyncio.wait_for(seen.wait(), 30)
                proc.terminate()
                assert await asyncio.wait_for(proc.wait(), 20) == 143
            finally:
                if proc.returncode is None:
                    with suppress(ProcessLookupError):
                        proc.kill()
                    await proc.wait()
        assert len(list(root.glob("profile-*/settings.bin"))) == 1
