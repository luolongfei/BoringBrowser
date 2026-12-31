# SPDX-License-Identifier: GPL-3.0-only
"""Exercise a private, disposable Compose project on loopback ports 8830–8832."""

import json
import os
import secrets
import socket
import subprocess
import time
from pathlib import Path

from playwright.sync_api import Error, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ADMIN = "http://127.0.0.1:8832"
API = "http://127.0.0.1:8831"


def require(condition):
    if not condition:
        raise RuntimeError("unexpected response")


def wait_ready(probe):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        try:
            if probe().ok:
                return
        except Error:
            pass
        time.sleep(0.5)
    raise TimeoutError("service did not recover")


def post(client, path, **fields):
    response = client.post(path, data=fields, max_redirects=0)
    require(response.ok)
    body = response.json()
    require(body["success"] is True)
    return body.get("data")


def test_stack(compose, key, password):
    print("Checking HTTP availability and administrator authentication", flush=True)
    with sync_playwright() as pw:
        api = pw.request.new_context(
            base_url=API, extra_http_headers={"X-Api-Key": key}, timeout=45000
        )
        admin = pw.request.new_context(
            base_url=ADMIN, extra_http_headers={"X-BB-Request": "1"}, timeout=5000
        )
        wait_ready(lambda: api.post("/health", data={}, timeout=2000))
        wait_ready(lambda: admin.get("/", timeout=2000))
        require(admin.post("/api/v1/groups", data={}).status == 401)
        require(admin.post("/api/login", data={"password": "invalid"}).status == 401)
        post(admin, "/api/login", password=password)
        require(post(admin, "/api/v1/groups"))
        for path in ("/utils/readexcel", "/autopaste"):
            denied = api.post(path, data={}, max_redirects=0)
            require(denied.status == 200)
            body = denied.json()
            require(body["success"] is False and body["code"] == "desktop_disabled")

        print("Opening a resident window via the compatibility API", flush=True)
        env = post(api, "/v1/environments/create", name="CI", mode="resident")
        window = post(api, "/browser/open", id=env["id"], requireAttachment=True)
        require(window["ws"].startswith("ws://127.0.0.1:8830/connect/"))
        browser = pw.chromium.connect_over_cdp(
            window["ws"], timeout=15000, no_defaults=True
        )
        page = browser.contexts[0].pages[0]
        page.set_default_timeout(5000)
        ports = {env["id"]: "8830"}
        require(post(api, "/browser/ports") == ports)
        # Serve both paths in this page. No test site or public network required.
        page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html",
                body='<input><button onclick="this.textContent=Number(this.textContent)+1">0</button>',
            ),
        )
        page.goto("https://probe.test/")
        print(
            "Checking administrator Cookie changes from the attached page", flush=True
        )
        ref = {"id": env["id"], "instanceId": window["instanceId"]}
        cookie = {"name": "smoke", "value": "example", "url": "https://probe.test/"}
        post(admin, "/api/v1/cookies/set", **ref, cookies=[cookie])
        require(any(c["name"] == "smoke" for c in page.context.cookies()))
        exported = post(admin, "/api/v1/cookies/get", **ref)
        require(any(c["name"] == "smoke" and c["value"] == "example" for c in exported))
        post(admin, "/api/v1/cookies/clear", **ref)
        require(not page.context.cookies())

        bit_ref = {"browserId": env["id"], "instanceId": window["instanceId"]}
        scoped = {
            "name": "scoped",
            "value": "kept",
            "domain": "probe.test",
            "path": "/ci/",
            "secure": True,
            "sameSite": "lax",
        }
        post(api, "/browser/cookies/set", **bit_ref, cookies=[scoped])
        require(page.evaluate("document.cookie") == "")
        require(not page.context.cookies("https://other.test/ci/form"))
        page.goto("https://probe.test/ci/form")
        require(page.evaluate("document.cookie") == "scoped=kept")
        page.fill("input", "unsaved")
        print("Operating on the same CDP page while the API is offline", flush=True)
        compose("stop", "api")
        with socket.socket() as probe:
            probe.settimeout(2)
            require(probe.connect_ex(("127.0.0.1", 8831)) != 0)
        page.click("button")
        require(page.inner_text("button") == "1")
        require(
            post(admin, "/api/v1/instances")[0]["instanceId"] == window["instanceId"]
        )

        print("Verifying recovery, identity and logout", flush=True)
        compose("start", "api")
        wait_ready(lambda: api.post("/health", data={}, timeout=2000))
        instances = post(api, "/v1/instances")
        require(len(instances) == 1)
        for field in ("id", "instanceId", "pid"):
            require(instances[0][field] == window[field])
        require(post(api, "/browser/ports", ids=[env["id"]]) == ports)
        require(page.evaluate("document.cookie") == "scoped=kept")
        saved = post(api, "/browser/cookies/get", **bit_ref)
        require(
            len(saved) == 1
            and saved[0].items() >= {**scoped, "sameSite": "Lax"}.items()
        )
        post(api, "/browser/cookies/clear", **bit_ref, saveSynced=False)
        require(page.evaluate("document.cookie") == "")
        require(page.input_value("input") == "unsaved")
        require(page.inner_text("button") == "1")
        post(api, "/browser/close", id=env["id"])
        require(post(api, "/browser/opened/ids") == [])
        post(admin, "/api/logout")
        require(admin.post("/api/v1/groups", data={}).status == 401)


def main():
    review = os.getenv("BB_CONSOLE_REVIEW")
    project = "bb-smoke-" + secrets.token_hex(8)
    key, password = secrets.token_hex(32), secrets.token_hex(32)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BB_", "COMPOSE_"))}
    command = [
        "docker",
        "compose",
        "-p",
        project,
        "-f",
        "compose.yaml",
        "--env-file",
        os.devnull,
        "--profile",
        "admin",
    ]

    def compose(*args):
        # Never forward container logs or rendered Compose configuration to CI.
        subprocess.run(
            command + list(args),
            cwd=ROOT,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=120,
        )

    print("Building disposable driver, API and admin images", flush=True)
    # Build without test credentials. Only Docker gets the generated test values.
    subprocess.run(command + ["build"], cwd=ROOT, env=env, check=True, timeout=1200)
    env.update(BB_KEYS=json.dumps({key: "*"}), BB_ADMIN_PASSWORD=password)
    try:
        print("Starting isolated services", flush=True)
        compose("up", "-d", "--wait", "--wait-timeout", "90", "--no-build")
        test_stack(compose, key, password)
        print("Checking the packaged web console on desktop and mobile", flush=True)
        compose("cp", "tools/admin_smoke.py", "driver:/tmp/admin_smoke.py")
        args = ["exec", "-T", "driver", "python", "/tmp/admin_smoke.py"]
        if review:
            compose("cp", "tools/console_review.py", "driver:/tmp/console_review.py")
            args.append("--review")
        # Secrets go over stdin, never through arguments or the browser environment.
        ui = subprocess.run(
            command + args,
            cwd=ROOT,
            env=env,
            input=json.dumps({"key": key, "password": password}),
            text=True,
            capture_output=True,
            timeout=240,
        )
        if ui.returncode:
            for line in ui.stderr.splitlines():
                if line.startswith(
                    ("Console check failed during ", "Console review failed during ")
                ):
                    print(line, flush=True)
            raise RuntimeError("console checks failed")
        if review:
            output = Path(review).resolve()
            output.mkdir(mode=0o700)
            for name in (
                "selection.png",
                "selection-mobile.png",
                "once.png",
                "tag-filter.png",
                "conflict.png",
                "common.png",
                "duplicate.png",
            ):
                path = output / name
                compose("cp", f"driver:/tmp/console-review/{name}", str(path))
                require(path.is_file() and not path.is_symlink())
                require(8 < path.stat().st_size < 4 * 1024 * 1024)
                with path.open("rb") as png:
                    require(png.read(8) == b"\x89PNG\r\n\x1a\n")
            print("Verified seven console previews with synthetic data", flush=True)
    finally:
        compose("down", "--volumes", "--rmi", "local", "--timeout", "15")
    print("Compose smoke test passed")


if __name__ == "__main__":
    # Playwright exceptions may include the full one-use CDP URL or HTTP headers.
    for debug_flag in ("DEBUG", "PWDEBUG"):
        os.environ.pop(debug_flag, None)
    try:
        main()
    except Exception as exc:
        raise SystemExit(f"Smoke check failed ({type(exc).__name__})") from None
