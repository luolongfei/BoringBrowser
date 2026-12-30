# SPDX-License-Identifier: GPL-3.0-only
"""Check stock or patched Chromium with loopback fixtures only."""

import argparse
import gzip
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from boringbrowser.image_features import merge_image_feature


def svg(size):
    head = b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"><!--'
    end = b"--></svg>"
    return head + b"x" * (size - len(head) - len(end)) + end


CASES = {
    "small": svg(1023),
    "equal": svg(1024),
    "large": svg(1025),
    "gzip_small": gzip.compress(svg(4096), mtime=0),
    "gzip_large": gzip.compress(svg(4096), compresslevel=0, mtime=0),
    "chunked": svg(4096),
    "unknown": svg(4096),
    "redirect": svg(4096),
    "fetch": svg(4096),
}
assert len(CASES["gzip_small"]) < 1024 < len(CASES["gzip_large"])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_GET(self):
        name = urlsplit(self.path).path.removeprefix("/")
        body = CASES.get(name, b"<!doctype html><link rel=icon href=data:,>")
        self.send_response(302 if name == "redirect" else 200)
        self.send_header("Content-Type", "image/svg+xml" if name else "text/html")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        if name == "redirect":
            self.send_header("Location", "/small?after-redirect")
        if name.startswith("gzip"):
            self.send_header("Content-Encoding", "gzip")
        if name == "chunked":
            self.send_header("Transfer-Encoding", "chunked")
            body = b"%x\r\n" % len(body) + body + b"\r\n0\r\n\r\n"
        elif name != "unknown":
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


def probe(ctx, origin, executable_path, limit, patched):
    options = {}
    if limit is not None:
        merge_image_feature(options, limit)
    browser = ctx.chromium.launch(
        executable_path=executable_path, chromium_sandbox=True, **options
    )
    try:
        version = os.environ.get("BB_EXPECTED_VERSION")
        if version and browser.version != version:
            raise RuntimeError("Unexpected Chromium version")
        page = browser.new_page()
        page.goto(origin)
        results = page.evaluate(
            """async names => {
                function img(src) {
                    return new Promise(resolve => {
                        const image = new Image();
                        const timer = setTimeout(() => resolve('timeout'), 5000);
                        image.onload = () => {clearTimeout(timer); resolve(image.naturalWidth)};
                        image.onerror = () => {clearTimeout(timer); resolve(0)};
                        image.src = src;
                    });
                }
                const out = {};
                for (const name of names) out[name] = await img('/'+name);
                const body = await (await fetch('/fetch')).blob();
                out.fetch = body.size;
                const url = URL.createObjectURL(body);
                out.blob = await img(url);
                URL.revokeObjectURL(url);
                out.data = await img('data:image/svg+xml,'+encodeURIComponent(await body.text()));
                return out;
            }""",
            [k for k in CASES if k != "fetch"],
        )
        expected = dict.fromkeys(CASES, 1) | {"fetch": 4096, "blob": 1, "data": 1}
        if patched and limit == 1024:
            expected.update(equal=0, large=0, gzip_large=0)
        print(browser.version, limit, results)
        assert results == expected, (results, expected)
    finally:
        browser.close()


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--executable", help="path to a stock Chromium executable")
    group.add_argument("--patched", help="path to the patched Chromium executable")
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as ctx:
                for limit in (None, 0, 1024):
                    probe(
                        ctx,
                        f"http://127.0.0.1:{server.server_port}",
                        args.patched or args.executable,
                        limit,
                        bool(args.patched),
                    )
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
