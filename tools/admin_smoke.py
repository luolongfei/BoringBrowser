# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the compiled console inside a disposable Compose network."""

import json
import os
import secrets
import sys
from contextlib import contextmanager

from playwright.sync_api import expect, sync_playwright

ADMIN = "http://admin:8832"
API = "http://api:8831"


@contextmanager
def stage(name):
    try:
        yield
    except Exception:
        # Playwright tracebacks can contain credentials and page contents.
        raise SystemExit(f"Console check failed during {name}") from None


def require(condition):
    if not condition:
        raise RuntimeError("unexpected state")


def post(client, path, **fields):
    response = client.post("/v1/" + path, data=fields, max_redirects=0)
    require(response.ok)
    body = response.json()
    require(body["success"] is True)
    return body["data"]


def fit(locator):
    require(locator.evaluate("el => el.scrollWidth <= el.clientWidth + 1"))


def exercise(page, api, password):
    name = "Smoke-" + secrets.token_hex(5)
    errors = []
    page.on("pageerror", lambda _: errors.append(True))
    page.set_default_timeout(15000)
    # Only permit requests to this deployment's console. The test profile
    # stays on a blank page and the Cookie domain is never navigated to.
    page.route(
        "**/*",
        lambda route: (
            route.continue_()
            if route.request.url.startswith(ADMIN + "/")
            else route.abort()
        ),
    )
    password_input = page.get_by_label("管理员密码")
    dialog = page.get_by_role("dialog")
    row = page.locator("tbody tr").filter(has=page.get_by_text(name, exact=True))
    root = page.locator("html")
    prefs = {
        "locale": "zh-CN",
        "timezoneId": "Asia/Shanghai",
        "colorScheme": "dark",
        "reducedMotion": "reduce",
    }

    with stage("login"):
        page.goto(ADMIN, wait_until="networkidle")
        password_input.fill(password)
        page.get_by_role("button", name="登录", exact=True).click()
        page.get_by_role("button", name="新建环境").wait_for()
        fit(root)
        require(not post(api, "environments", name=name))

    with stage("desktop profile creation"):
        page.get_by_role("button", name="新建环境").click()
        dialog.get_by_label("环境名称").fill(name)
        dialog.get_by_label("生命周期").select_option("temporary")
        dialog.get_by_role("button", name="网页偏好").click()
        dialog.get_by_label("语言和地区").fill(prefs["locale"])
        dialog.get_by_label("时区（IANA）").fill(prefs["timezoneId"])
        dialog.get_by_label("网页配色").select_option(prefs["colorScheme"])
        dialog.get_by_label("动态效果").select_option(prefs["reducedMotion"])
        dialog.get_by_role("button", name="保存环境").click()
        row.wait_for()
        (profile,) = post(api, "environments", name=name)
        require(profile["mode"] == "temporary" and profile["name"] == name)
        require(prefs.items() <= profile.items())
        ident = profile["id"]

    with stage("mobile profile editing"):
        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_title("深色", exact=True).click()
        expect(root).to_have_attribute("data-theme", "dark")
        fit(root)
        row.get_by_title("编辑环境").click()
        dialog.get_by_role("button", name="网页偏好").click()
        fit(dialog)
        for field, value in prefs.items():
            expect(dialog.locator("#" + field)).to_have_value(value)
        # A sparse edit must preserve the other three fields.
        prefs["timezoneId"] = "UTC"
        dialog.get_by_label("时区（IANA）").fill(prefs["timezoneId"])
        dialog.get_by_role("button", name="保存环境").click()
        dialog.wait_for(state="hidden")
        saved = post(api, "environments/detail", id=ident)
        require(prefs.items() <= saved.items())

    with stage("launch and read-only preview"):
        row.get_by_role("button", name="启动").click()
        view = row.get_by_title("查看与接管")
        view.wait_for(timeout=45000)
        current = post(api, "environments/detail", id=ident)["instance"]
        require(current["state"] == "running" and current["preferences"] == prefs)
        target = {"id": ident, "instanceId": current["instanceId"]}
        fit(root)
        page.set_viewport_size({"width": 1280, "height": 850})
        view.click()
        image = dialog.get_by_alt_text("实时浏览器画面")
        image.wait_for()
        require(
            image.evaluate("image => image.decode().then(() => image.naturalWidth > 0)")
        )
        dialog.get_by_title("关闭", exact=True).click()

    with stage("Cookie import and clear"):
        cookie = {"name": "smoke", "value": "test", "url": "https://probe.test/"}
        row.get_by_title("管理 Cookie").click()
        dialog.get_by_label("导入 JSON 数组").fill(json.dumps([cookie]))
        dialog.get_by_role("button", name="导入", exact=True).click()
        dialog.wait_for(state="hidden")
        stored = post(api, "cookies/get", **target)
        require(any(c["name"] == "smoke" and c["value"] == "test" for c in stored))
        row.get_by_title("管理 Cookie").click()
        dialog.get_by_role("button", name="清理", exact=True).click()
        dialog.get_by_role("button", name="确认清理所选上下文").click()
        dialog.wait_for(state="hidden")
        require(post(api, "cookies/get", **target) == [])

    with stage("stop, delete and logout"):
        page.once(
            "dialog",
            lambda prompt: (
                prompt.accept() if prompt.type == "confirm" else prompt.dismiss()
            ),
        )
        row.get_by_title("停止实例").click()
        row.get_by_title("删除环境").wait_for(timeout=45000)
        require(post(api, "environments/detail", id=ident)["instance"] is None)
        row.get_by_title("删除环境").click()
        dialog.get_by_role("button", name="确认删除").click()
        row.wait_for(state="detached")
        require(post(api, "environments", ids=[ident]) == [])
        page.get_by_title("退出登录").click()
        password_input.wait_for()
        page.reload(wait_until="networkidle")
        password_input.wait_for()
        require(not errors)


def main():
    for var in ("DEBUG", "PWDEBUG", "BB_KEYS", "BB_ADMIN_PASSWORD"):
        os.environ.pop(var, None)
    with stage("setup"):
        credentials = json.load(sys.stdin)
        key, password = credentials["key"], credentials["password"]
        require(all(isinstance(v, str) and v for v in (key, password)))
    with stage("browser setup or shutdown"), sync_playwright() as pw:
        api = pw.request.new_context(
            base_url=API, extra_http_headers={"X-Api-Key": key}, timeout=15000
        )
        browser = pw.chromium.launch(chromium_sandbox=True)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 850})
            exercise(page, api, password)
        finally:
            browser.close()
            api.dispose()
    print("Desktop and mobile console checks passed")


if __name__ == "__main__":
    main()
