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


def select_field(page, ident, text):
    field = page.locator(".ant-select").filter(has=page.locator("#" + ident))
    field.locator(".ant-select-selector").click()
    page.locator(".ant-select-dropdown:visible").get_by_text(text, exact=True).click()
    expect(field.locator(".ant-select-selection-item")).to_have_text(text)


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

    nav = page.get_by_role("navigation", name="主导航")
    page.emulate_media(color_scheme="light", reduced_motion="reduce")
    with stage("login"):
        page.goto(ADMIN, wait_until="networkidle")
        password_input.fill(password)
        page.get_by_role("button", name="登录", exact=True).click()
        page.get_by_role("button", name="新建环境").wait_for()
        fit(root)
        require(not post(api, "environments", name=name))

    with stage("navigation and appearance"):
        page.get_by_role("button", name="切换深色").click()
        expect(root).to_have_attribute("data-theme", "dark")
        page.reload(wait_until="networkidle")
        expect(root).to_have_attribute("data-theme", "dark")
        page.get_by_role("button", name="切换浅色").press("Shift+Enter")
        expect(root).to_have_attribute("data-theme", "light")
        page.emulate_media(color_scheme="dark")
        expect(root).to_have_attribute("data-theme", "dark")
        page.emulate_media(color_scheme="light")
        expect(root).to_have_attribute("data-theme", "light")

    with stage("language selection and persistence"):
        trigger = page.get_by_test_id("topbar-locale-trigger")
        trigger.click()
        page.locator('[data-locale="en-US"]').click()
        expect(root).to_have_attribute("lang", "en-US")
        expect(page.get_by_role("heading", name="All profiles")).to_be_visible()
        page.reload(wait_until="networkidle")
        expect(root).to_have_attribute("lang", "en-US")
        trigger.press("ArrowDown")
        expect(page.locator('[data-locale="en-US"]')).to_be_focused()
        page.keyboard.press("Home")
        page.keyboard.press("Enter")
        expect(root).to_have_attribute("lang", "zh-CN")
        expect(trigger).to_be_focused()

    with stage("group confirmation and focus"):
        page.keyboard.press("Alt+3")
        expect(nav.get_by_role("button", name="分组管理")).to_have_attribute(
            "aria-current", "page"
        )
        page.get_by_role("button", name="新建分组").click()
        expect(dialog.get_by_label("分组名称")).to_be_focused()
        dialog.get_by_label("分组名称").fill(name)
        dialog.get_by_role("button", name="保存", exact=True).click()
        row.get_by_title("删除空分组").click()
        expect(dialog).to_contain_text(name)
        page.keyboard.press("Escape")
        expect(row.get_by_title("删除空分组")).to_be_focused()
        row.get_by_title("删除空分组").click()
        dialog.get_by_role("button", name="确认删除").click()
        row.wait_for(state="detached")
        page.keyboard.press("Alt+1")

    with stage("desktop profile creation"):
        page.get_by_role("button", name="新建环境").click()
        expect(dialog.get_by_label("环境名称")).to_be_focused()
        dialog.get_by_role("button", name="指纹设置").click()
        dialog.get_by_role("button", name="保存环境").click()
        expect(dialog.get_by_role("alert")).to_contain_text("请填写环境名称")
        expect(dialog.get_by_label("环境名称")).to_be_focused()
        dialog.get_by_label("环境名称").fill(name)
        select_field(page, "env-mode", "临时实例")
        dialog.get_by_role("button", name="指纹设置").click()
        dialog.get_by_label("语言和地区").fill(prefs["locale"])
        zone = dialog.get_by_label("时区（IANA）")
        zone.fill("BB/InvalidZone")
        dialog.get_by_role("button", name="基础设置").click()
        dialog.get_by_role("button", name="保存环境").click()
        expect(zone).to_be_focused()
        expect(zone).to_have_attribute("aria-invalid", "true")
        zone.fill(prefs["timezoneId"])
        select_field(page, "colorScheme", "深色")
        select_field(page, "reducedMotion", "减少动态效果")
        dialog.get_by_role("button", name="保存环境").click()
        row.wait_for()
        (profile,) = post(api, "environments", name=name)
        require(profile["mode"] == "temporary" and profile["name"] == name)
        require(prefs.items() <= profile.items())
        ident = profile["id"]

    with stage("tags, account protection and startup settings"):
        row.get_by_title("编辑环境").click()
        dialog.locator("#env-platform").fill("example.test")
        dialog.get_by_role("button", name="新建标签").click()
        prompt = page.locator("dialog:modal")
        prompt.get_by_label("标签名称").fill("QA-" + name)
        prompt.get_by_role("button", name="创建标签").click()
        prompt.wait_for(state="detached")
        expect(dialog.locator(".tag-bar")).to_contain_text("QA-")
        dialog.locator("#platform-user").fill("sample-only-user")
        dialog.locator("#platform-password").fill("synthetic-sample")
        dialog.locator("#platform-totp").fill("dummy-fixture")
        dialog.locator(".tabs").get_by_role("button", name="Cookie", exact=True).click()
        dialog.locator(".cookie-row textarea").fill(
            json.dumps(
                [{"name": "stage", "value": "synthetic", "domain": "probe.test"}]
            )
        )
        dialog.get_by_role("button", name="常用设置").click()
        dialog.locator(".setting").filter(has_text="禁止加载图片").get_by_role(
            "switch"
        ).click()
        dialog.get_by_role("button", name="指纹设置").click()
        dialog.locator(".permission-list label").filter(
            has_text="禁止使用摄像头"
        ).get_by_role("switch").click()
        dialog.get_by_role("button", name="保存环境").click()
        dialog.wait_for(state="hidden")
        profile = post(api, "environments/detail", id=ident)
        require(len(profile["tags"]) == 1 and profile["platform"] == "example.test")
        require("account" not in profile and "startupCookies" not in profile)
        require(profile["pendingCookieCount"] == 1)
        require(profile["browsing"] == {"blockImages": True, "blockCamera": True})
        row.get_by_title("编辑环境").click()
        expect(dialog).to_contain_text("已加密保存平台账号")
        expect(dialog).to_contain_text("待导入 1 条 Cookie")
        dialog.get_by_role("button", name="查看账号").click()
        prompt.locator("#verify-account").fill("wrong-for-test")
        prompt.get_by_role("button", name="查看账号").click()
        expect(prompt.get_by_role("alert")).to_contain_text("管理员密码错误")
        prompt.locator("#verify-account").fill(password)
        prompt.get_by_role("button", name="查看账号").click()
        prompt.wait_for(state="detached")
        expect(dialog.locator("#saved-username")).to_have_value("sample-only-user")
        page.keyboard.press("Control+Shift+M")
        expect(page.locator("#saved-username")).to_have_count(0)
        page.keyboard.press("Control+Shift+M")
        expect(dialog.get_by_role("button", name="查看账号")).to_be_visible()
        expect(page.locator("#saved-username")).to_have_count(0)
        page.keyboard.press("Escape")
        dialog.wait_for(state="hidden")

    with stage("privacy and activity log"):
        group_search = page.locator(".bb-group-filter input")
        group_search.fill(name)
        page.keyboard.press("Control+Shift+M")
        expect(group_search).to_have_value("")
        profiles = page.locator(".profiles")
        expect(profiles).not_to_contain_text(name)
        require(name not in profiles.inner_html())
        page.keyboard.press("Control+j")
        logs = page.get_by_role("dialog", name="操作日志")
        expect(logs).to_be_visible()
        require(name not in logs.inner_text() and ident not in logs.inner_text())
        handle = logs.get_by_role("separator")
        handle.press("ArrowLeft")
        expect(handle).to_have_attribute("aria-valuenow", "440")
        page.keyboard.press("Escape")
        logs.wait_for(state="hidden")
        page.keyboard.press("Control+j")
        expect(handle).to_have_attribute("aria-valuenow", "440")
        handle.dblclick()
        expect(handle).to_have_attribute("aria-valuenow", "420")
        page.keyboard.press("Escape")
        page.reload(wait_until="networkidle")
        profiles.wait_for()
        expect(profiles).not_to_contain_text(name)
        page.keyboard.press("Control+Shift+M")
        row.wait_for()

    with stage("filtering and keyboard"):
        page.keyboard.press("/")
        search = page.get_by_label("搜索环境")
        expect(search).to_be_focused()
        search.fill("missing-" + name)
        expect(page.get_by_text("没有匹配的环境")).to_be_visible()
        search.press("Escape")
        expect(search).to_have_value("")
        search.fill(ident)
        row.wait_for()
        page.get_by_label("清空关键词").click()
        row.get_by_title("编辑环境").click()
        expect(dialog).to_have_accessible_name("编辑环境")
        expect(dialog).to_have_attribute("aria-modal", "true")
        expect(dialog.get_by_label("环境名称")).to_be_focused()
        close_button = dialog.get_by_title("关闭", exact=True)
        close_button.press("Shift+Tab")
        expect(dialog.get_by_role("button", name="保存环境")).to_be_focused()
        page.keyboard.press("Tab")
        expect(close_button).to_be_focused()
        page.mouse.click(4, 4)
        expect(row.get_by_title("编辑环境")).to_be_focused()

    with stage("protect edits across resizing, shortcuts and Back"):
        page.keyboard.press("Control+j")
        logs.wait_for()
        row.get_by_title("编辑环境").click()
        draft = page.locator("#env-name")
        draft.fill(name + "-draft")
        dialog.get_by_role("button", name="代理设置").click()
        select_field(page, "proxy-protocol", "SOCKS5")
        dialog.locator("#server").fill("local-fixture.test")
        page.set_viewport_size({"width": 390, "height": 844})
        logs.wait_for(state="hidden")
        expect(draft).to_have_value(name + "-draft")
        page.keyboard.press("Control+Shift+M")
        expect(dialog).to_have_accessible_name("敏感信息已隐藏")
        require(name not in page.locator("body").inner_html())
        page.keyboard.press("Control+Shift+M")
        expect(draft).to_have_value(name + "-draft")
        expect(dialog.locator("#server")).to_have_value("local-fixture.test")
        dialog.get_by_role("button", name="保存环境").click()
        expect(dialog.locator("#proxy-port")).to_be_focused()
        page.keyboard.press("Escape")
        discard = page.locator("dialog:modal")
        expect(discard.get_by_role("button", name="继续编辑")).to_be_focused()
        page.evaluate("history.back()")
        discard.wait_for(state="hidden")
        expect(draft).to_have_value(name + "-draft")
        page.keyboard.press("Escape")
        discard.get_by_role("button", name="放弃更改").click()
        draft.wait_for(state="hidden")
        expect(row.get_by_title("编辑环境")).to_be_focused()

    with stage("responsive list"):
        for width in (320, 780, 781, 960, 1200, 1330):
            page.set_viewport_size({"width": width, "height": 840})
            fit(root)
            fit(page.locator(".body"))
            fit(page.locator(".profiles"))
            fit(row)

    with stage("mobile profile editing"):
        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_role("button", name="切换深色").click()
        expect(root).to_have_attribute("data-theme", "dark")
        nav.get_by_role("button", name="运行中").click()
        expect(page.get_by_role("heading", name="运行中")).to_be_visible()
        nav.get_by_role("button", name="全部环境").click()
        row.wait_for()
        fit(root)
        row.locator(".profile-link").click()
        expect(dialog).to_have_accessible_name("环境详情")
        expect(dialog).to_contain_text(ident)
        expect(dialog).to_contain_text("已保存的配置")
        expect(dialog).not_to_contain_text("本次启动")
        # An ordinary Back should dismiss the drawer, keeping the same page.
        page.evaluate("history.back()")
        dialog.wait_for(state="hidden")
        expect(row.locator(".profile-link")).to_be_focused()
        row.get_by_title("编辑环境").click()
        expect(dialog).to_have_accessible_name("编辑环境")
        require(dialog.evaluate("el => Math.abs(el.clientWidth - innerWidth) <= 2"))
        for setting in ("基础设置", "Cookie", "代理设置", "常用设置", "指纹设置"):
            dialog.locator(".tabs").get_by_role(
                "button", name=setting, exact=True
            ).click()
            fit(dialog)
            fit(dialog.locator(".tabs"))
        for field in ("locale", "timezoneId"):
            expect(dialog.locator("#" + field)).to_have_value(prefs[field])
        for field, label in (
            ("colorScheme", "深色"),
            ("reducedMotion", "减少动态效果"),
        ):
            expect(
                dialog.locator(f".ant-select:has(#{field}) .ant-select-selection-item")
            ).to_have_text(label)
        # A sparse edit must preserve the other three fields.
        prefs["timezoneId"] = "UTC"
        dialog.get_by_label("时区（IANA）").fill(prefs["timezoneId"])
        dialog.get_by_role("button", name="保存环境").click()
        dialog.wait_for(state="hidden")
        expect(row.get_by_title("编辑环境")).to_be_focused()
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
        row.locator(".profile-link").click()
        expect(dialog).to_contain_text("本次启动")
        dialog.get_by_role("button", name="查看与接管").click()
        image = dialog.get_by_alt_text("实时浏览器画面")
        image.wait_for()
        require(
            image.evaluate("image => image.decode().then(() => image.naturalWidth > 0)")
        )
        dialog.get_by_title("关闭", exact=True).click()

    with stage("Cookie import and clear"):
        cookie = {"name": "smoke", "value": "test", "url": "https://probe.test/"}
        row.get_by_title("管理 Cookie").click()
        editor = dialog.get_by_label("导入 JSON 数组")
        editor.fill("{")
        dialog.get_by_role("button", name="导入", exact=True).click()
        expect(dialog.get_by_role("alert")).to_contain_text("JSON 数组")
        staged = post(api, "cookies/get", **target)
        require(any(c["name"] == "stage" and c["value"] == "synthetic" for c in staged))
        require(post(api, "environments/detail", id=ident)["pendingCookieCount"] == 0)
        editor.fill(json.dumps([cookie]))
        dialog.get_by_role("button", name="导入", exact=True).click()
        dialog.wait_for(state="hidden")
        stored = post(api, "cookies/get", **target)
        require(any(c["name"] == "smoke" and c["value"] == "test" for c in stored))
        row.get_by_title("管理 Cookie").click()
        clear = dialog.get_by_role("button", name="清理", exact=True)
        clear.dblclick(delay=45)
        confirmation = page.locator("dialog:modal")
        expect(confirmation.get_by_role("button", name="取消")).to_be_focused()
        page.keyboard.press("Escape")
        confirmation.wait_for(state="hidden")
        require(post(api, "cookies/get", **target) == stored)
        clear.click()
        confirmation.get_by_role("button", name="确认清理所选上下文").click()
        dialog.wait_for(state="hidden")
        require(post(api, "cookies/get", **target) == [])

    with stage("stop, delete and logout"):
        row.get_by_title("停止实例").click()
        expect(dialog).to_contain_text(name)
        cancel = dialog.get_by_role("button", name="取消", exact=True)
        expect(cancel).to_be_focused()
        cancel.click()
        require(
            post(api, "environments/detail", id=ident)["instance"]["instanceId"]
            == target["instanceId"]
        )
        row.get_by_title("停止实例").click()
        dialog.get_by_role("button", name="确认停止").click()
        row.get_by_title("删除环境").wait_for(timeout=45000)
        require(post(api, "environments/detail", id=ident)["instance"] is None)
        row.get_by_title("清理缓存").click()
        dialog.get_by_role("button", name="取消", exact=True).click()
        row.get_by_title("清理缓存").click()
        dialog.get_by_role("button", name="确认清理缓存").click()
        expect(dialog.get_by_role("status")).to_have_text("没有可清理的缓存。")
        done = dialog.get_by_role("button", name="完成", exact=True)
        expect(done).to_be_focused()
        done.click()

    with stage("live overrides and externally stopped viewer"):
        live = post(
            api,
            "start",
            id=ident,
            mode="resident",
            policy="fixed",
            preferences={"timezoneId": "Asia/Tokyo"},
        )
        page.get_by_role("button", name="刷新", exact=True).click()
        expect(row).to_contain_text("长期常驻")
        expect(row).to_contain_text("固定配置")
        row.locator(".profile-link").click()
        expect(dialog).to_contain_text("Asia/Tokyo")
        expect(dialog).to_contain_text("UTC")
        dialog.get_by_role("button", name="查看与接管").click()
        image.wait_for()
        post(api, "stop", id=ident, instanceId=live["instanceId"])
        expect(dialog.get_by_role("alert")).to_be_visible(timeout=15000)
        expect(image).to_have_count(0)
        page.keyboard.press("Escape")
        page.get_by_role("button", name="刷新", exact=True).click()
        expect(row).to_contain_text("临时实例")
        row.get_by_title("删除环境").click()
        dialog.get_by_role("button", name="确认删除").click()
        row.wait_for(state="detached")
        require(post(api, "environments", ids=[ident]) == [])

    with stage("single administrator session expiry with a draft"):
        page.get_by_role("button", name="新建环境").click()
        dialog.get_by_label("环境名称").fill(name)
        other = page.context.browser.new_context()
        try:
            require(
                other.request.post(
                    ADMIN + "/api/login",
                    data={"password": password},
                    headers={"X-BB-Request": "1"},
                ).ok
            )
        finally:
            other.close()
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        password_input.wait_for()
        expect(page.get_by_role("alert")).to_contain_text("登录已过期")
        expect(dialog).to_have_count(0)
        password_input.fill(password)
        page.get_by_role("button", name="登录", exact=True).click()
        page.get_by_title("退出登录").click()
        page.get_by_role("button", name="退出", exact=True).click()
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
            page = browser.new_page(
                locale="zh-CN", viewport={"width": 1280, "height": 850}
            )
            exercise(page, api, password)
        finally:
            browser.close()
            api.dispose()
    print("Desktop and mobile console checks passed")


if __name__ == "__main__":
    main()
