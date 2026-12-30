# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the compiled console inside a disposable Compose network."""

import json
import os
import secrets
import sys
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ADMIN = "http://admin:8832"
API = "http://api:8831"
SAMPLE_USERNAME = "sample-only-user"


@contextmanager
def stage(name):
    try:
        yield
    except Exception as error:
        # Only expose the call site. Playwright messages can contain credentials.
        trace = error.__traceback__
        line = None
        while trace:
            if trace.tb_frame.f_code.co_filename == __file__:
                line = trace.tb_lineno
            trace = trace.tb_next
        kind = type(error).__name__
        raise SystemExit(
            f"Console check failed during {name} ({kind}, admin_smoke.py line {line})"
        ) from None


def require(condition):
    if not condition:
        raise RuntimeError("unexpected state")


def post(client, path, **fields):
    response = client.post("/v1/" + path, data=fields, max_redirects=0)
    require(response.ok)
    body = response.json()
    require(body["success"] is True)
    return body["data"]


def console_sync(page, previous=None):
    fields = ("revision", "profilesRevision")
    response = page.request.post(
        ADMIN + "/api/v1/console/sync",
        data={k: previous[k] for k in fields} if previous else {},
        headers={"X-BB-Request": "1"},
    )
    require(response.ok)
    return response.json()["data"]


def fit(locator):
    require(locator.evaluate("el => el.scrollWidth <= el.clientWidth + 1"))


def select_option(page, field, text):
    field.locator(".ant-select-selector").click()
    page.locator(".ant-select-dropdown:visible").get_by_text(text, exact=True).click()
    expect(field.locator(".ant-select-selection-item")).to_have_text(text)


def select_field(page, ident, text):
    field = page.locator(".ant-select").filter(has=page.locator("#" + ident))
    select_option(page, field, text)


def exercise_proxy_library(page, api, row, ident):
    # Never launch the profile with this deliberately unreachable test route.
    name = "Library-" + secrets.token_hex(5)
    profile_name = "Copy-" + secrets.token_hex(5)
    host = "proxy-fixture.test"
    proxy = {"server": f"socks5://{host}:1080", "authenticated": True}
    dialog = page.get_by_role("dialog")
    prompt = page.locator("dialog:modal")
    manage = dialog.get_by_role("button", name="管理代理库")
    entry = prompt.locator(".library-list li").filter(has_text=name)
    remove = entry.get_by_role("button", name="删除代理")
    replace = entry.get_by_role("button", name="替换代理", exact=True)

    with stage("save proxy independently of the profile draft"):
        row.get_by_title("编辑环境").click()
        dialog.get_by_role("button", name="代理设置").click()
        select_field(page, "proxy-protocol", "SOCKS5")
        dialog.locator("#server").fill(host)
        dialog.locator("#proxy-port").fill("1080")
        dialog.locator("#user").fill("synthetic-only-user")
        save = dialog.get_by_role("button", name="存入代理库")
        expect(save).to_be_disabled()
        dialog.locator("#pass").fill("synthetic-only-password")
        # Intercept clipboard writes in this synthetic page only.
        page.evaluate("""() => Object.defineProperty(navigator, 'clipboard', {
            configurable: true, value: {writeText: async v => { window.copied = v }}
        }) && true""")
        dialog.get_by_role("button", name="复制代理地址").click()
        require(page.evaluate("() => window.copied") == proxy["server"])
        page.evaluate("() => { delete navigator.clipboard; delete window.copied; }")
        save.click()
        field = prompt.get_by_label("代理名称")
        field.fill("候选词")
        for event in ({"isComposing": True}, {"keyCode": 229}):
            field.dispatch_event("keydown", {"key": "Enter", "bubbles": True, **event})
            expect(
                prompt.get_by_role("button", name="保存", exact=True)
            ).to_be_enabled()
        field.fill(name)
        with page.expect_response(ADMIN + "/api/v1/proxies/create") as created:
            field.press("Enter")
        prompt.wait_for(state="detached")
        record = created.value.json()["data"]
        require(record == {"id": record["id"], "name": name, **proxy})
        page.keyboard.press("Escape")
        prompt.get_by_role("button", name="放弃更改").click()
        dialog.wait_for(state="hidden")
        require(post(api, "environments/detail", id=ident)["proxy"] is None)

    with stage("search and reuse stored proxy without revealing credentials"):
        with page.expect_response(ADMIN + "/api/v1/editor") as editor:
            page.get_by_role("button", name="新建环境").click()
        library = editor.value.json()["data"]["proxies"]
        require(record in library)
        dialog.get_by_label("环境名称").fill(profile_name)
        dialog.get_by_role("button", name="代理设置").click()
        manage.click()
        search = prompt.get_by_label("搜索名称或地址")
        search.fill("missing-" + name)
        expect(prompt).to_contain_text("没有匹配的代理")
        search.fill(name)
        expect(entry).to_contain_text(proxy["server"])
        entry.get_by_role("button", name="选用").click()
        prompt.wait_for(state="detached")
        expect(dialog.locator("#server")).to_have_value(host)
        expect(dialog.locator("#proxy-port")).to_have_value("1080")
        for field in ("#user", "#pass"):
            expect(dialog.locator(field)).to_have_value("")
            expect(dialog.locator(field)).to_have_attribute("placeholder", "已保存")
        manage.click()
        expect(remove).to_be_disabled()
        expect(replace).to_be_disabled()
        page.keyboard.press("Escape")
        prompt.wait_for(state="detached")
        with page.expect_request(ADMIN + "/api/v1/environments/create") as creating:
            dialog.get_by_role("button", name="保存环境").click()
        payload = creating.value.post_data_json
        require(payload.get("proxyId") == record["id"] and "proxy" not in payload)
        copy = page.locator("tbody tr").filter(
            has=page.get_by_text(profile_name, exact=True)
        )
        copy.wait_for()
        (saved,) = post(api, "environments", name=profile_name)
        require(saved["proxy"] == proxy)

    with stage("review and replace only the library route"):
        copy.get_by_title("编辑环境").click()
        dialog.get_by_role("button", name="代理设置").click()
        dialog.locator("#server").fill("replacement.test")
        manage.click()
        search.fill(name)
        replacement = "socks5://replacement.test:1080"
        replace.click()
        expect(prompt.locator(".comparison dd")).to_have_text(
            [proxy["server"], replacement]
        )
        expect(prompt.get_by_role("button", name="取消", exact=True)).to_be_focused()
        page.keyboard.press("Escape")
        expect(replace).to_be_focused()
        replace.click()
        with page.expect_response(ADMIN + "/api/v1/proxies/update") as updated:
            prompt.get_by_role("button", name="确认替换").click()
        submitted = updated.value.request.post_data_json
        require(submitted["id"] == record["id"])
        route = submitted["proxy"]
        require(route["server"] == replacement)
        require(not route.get("username") and not route.get("password"))
        changed = updated.value.json()["data"]
        require(changed["id"] != record["id"])
        record = {
            **record,
            "id": changed["id"],
            "server": replacement,
            "authenticated": False,
        }
        require(changed == record)
        expect(entry).to_contain_text(replacement)

    with stage("remove library entry without changing its saved copy"):
        # Repeated Escape must not close the underlying native dialog.
        for action in ("cancel", "escape", "escape", "escape", "back"):
            remove.click()
            cancel = prompt.get_by_role("button", name="取消", exact=True)
            expect(cancel).to_be_focused()
            expect(prompt).to_contain_text(name)
            if action == "cancel":
                cancel.click()
            elif action == "escape":
                page.keyboard.press("Escape")
            else:
                page.evaluate("history.back()")
            expect(search).to_have_value(name)
            expect(remove).to_be_focused()
        page.evaluate("history.back()")
        expect(manage).to_be_focused()
        manage.click()
        expect(search).to_have_value("")
        remove.click()
        with page.expect_response(ADMIN + "/api/v1/proxies/delete") as deleted:
            prompt.get_by_role("button", name="确认删除").click()
        if len(library) > 1:
            search.wait_for()
            expect(entry).to_have_count(0)
            page.keyboard.press("Escape")
        prompt.wait_for(state="detached")
        require(deleted.value.json()["data"] == record)
        expect(manage).to_have_count(1 if len(library) > 1 else 0)
        page.keyboard.press("Escape")
        prompt.get_by_role("button", name="放弃更改").click()
        dialog.wait_for(state="hidden")
        require(post(api, "environments/detail", id=saved["id"])["proxy"] == proxy)
    with stage("refresh the profile list after a concurrent edit"):
        copy.get_by_title("编辑环境").click()
        field = dialog.get_by_label("环境名称")
        field.fill(profile_name + "-unsaved")
        updated = "revised.test"
        post(
            api,
            "environments/edit",
            id=saved["id"],
            proxy={"server": "http://" + updated + ":8080"},
        )
        with page.expect_response(ADMIN + "/api/v1/console/sync"):
            dialog.get_by_role("button", name="保存环境").click()
        expect(dialog).to_contain_text("环境已变更")
        expect(dialog.get_by_role("button", name="保存环境")).to_be_disabled()
        expect(field).to_have_value(profile_name + "-unsaved")

    with stage("keep the draft or explicitly reload a concurrent update"):
        review = dialog.get_by_role("button", name="核对更改", exact=True)
        with page.expect_response(ADMIN + "/api/v1/environments/detail") as detail:
            review.click()
        require(
            detail.value.ok
            and detail.value.request.post_data_json == {"id": saved["id"]}
        )
        values = prompt.locator("table tbody tr").filter(has_text="环境名称")
        expect(values.locator("td")).to_have_text(
            [profile_name, profile_name + "-unsaved", profile_name]
        )
        for private in (
            host,
            updated,
            "synthetic-only-password",
            "synthetic-only-user",
        ):
            expect(prompt).not_to_contain_text(private)
        prompt.get_by_role("button", name="重载最新设置", exact=True).click()
        prompt.get_by_role("button", name="保留草稿", exact=True).click()
        prompt.wait_for(state="detached")
        expect(field).to_have_value(profile_name + "-unsaved")
        expect(dialog.get_by_role("button", name="保存环境")).to_be_disabled()
        review.click()
        prompt.get_by_role("button", name="重载最新设置", exact=True).click()
        with page.expect_response(ADMIN + "/api/v1/environments/detail") as second:
            prompt.get_by_role("button", name="确认放弃并重载", exact=True).click()
        require(second.value.ok)
        prompt.wait_for(state="detached")
        expect(field).to_have_value(profile_name)
        expect(dialog.locator("#review-conflict")).to_have_count(0)
        dialog.get_by_role("button", name="代理设置").click()
        expect(dialog.locator("#server")).to_have_value(updated)
        page.keyboard.press("Escape")
        dialog.wait_for(state="hidden")
        copy.get_by_title("删除环境").click()
        dialog.get_by_role("button", name="确认删除").click()
        copy.wait_for(state="detached")
        require(not post(api, "environments", ids=[saved["id"]]))


def exercise_tag_manager(page, api):
    def tags(action, **fields):
        response = api.post("/browserTag/" + action, data=fields)
        require(response.ok)
        body = response.json()
        require(body["success"] is True)
        return body["data"]

    original = tags("list")
    prefix = secrets.token_hex(5)
    old, name, renamed = (label + prefix for label in ("Keep-", "Tag-", "Edit-"))
    existing = tags("create", tagName=old, tagColor="#1578FB")
    profile = decoy = None
    drawer = page.locator(".bb-drawer-tags .ant-drawer-content")
    prompt = page.locator("dialog:modal")
    rows = drawer.locator(".tag-list li")
    try:
        profile = post(api, "environments/create", name=old, tags=[existing["id"]])
        decoy = post(api, "environments/create", name=old + "-other", remark=old)
        page.keyboard.press("Alt+3")
        page.get_by_role("button", name="标签管理").click()
        linked = rows.filter(has_text=old)
        expect(linked).to_contain_text("1 个环境")
        expect(linked.get_by_title("标签已被使用，无法删除。")).to_be_disabled()
        with page.expect_response(ADMIN + "/api/v1/console/sync"):
            linked.locator("button.usage").click()
        drawer.wait_for(state="hidden")
        expect(page.locator(".tag-filter bdi")).to_have_text(old)
        items = page.locator(".profiles tbody .profile-link")
        expect(items).to_have_text([old])
        search = page.get_by_label("搜索环境")
        search.fill(old)
        expect(items).to_have_text([old])
        page.get_by_role("button", name="清除标签筛选", exact=True).click()
        expect(search).to_have_value(old)
        expect(search).to_be_focused()
        expect(items).to_have_text([old, old + "-other"])
        page.get_by_role("navigation", name="主导航").get_by_role(
            "button", name="分组管理"
        ).click()
        page.get_by_role("button", name="标签管理").click()
        expect(linked.locator("button.usage")).to_be_enabled()
        drawer.get_by_role("button", name="新建标签").click()
        prompt.get_by_label("标签名称").fill(" " + name + " ")
        prompt.get_by_role("button", name="创建标签").click()
        rows.filter(has_text=name).get_by_title("编辑标签").click()
        expect(prompt.get_by_label("标签名称")).to_have_value(name)
        prompt.get_by_label("标签名称").fill(renamed)
        prompt.get_by_label("标签颜色", exact=True).fill("#26ab87")
        prompt.get_by_role("button", name="保存", exact=True).click()
        edited = rows.filter(has_text=renamed)
        expect(edited).to_contain_text("#26AB87")
        edited.get_by_title("删除标签").click()
        expect(prompt).to_contain_text(renamed)
        prompt.get_by_role("button", name="确认删除").click()
        edited.wait_for(state="detached")
        require(tags("list") == [*original, existing])
        require(
            post(api, "environments/detail", id=profile["id"])["tags"]
            == [existing["id"]]
        )
    finally:
        for created in (profile, decoy):
            if created:
                post(api, "environments/delete", id=created["id"])
        tags("delete", id=existing["id"])
    require(tags("list") == original)
    page.keyboard.press("Escape")
    drawer.wait_for(state="hidden")
    page.keyboard.press("Alt+1")


def exercise_organization(page, api, group_id, group_name, tag):
    prefix = "Batch-" + secrets.token_hex(5)
    created = []
    search = page.get_by_label("搜索环境")
    chosen = page.locator(".profiles tbody input[type=checkbox]")
    modal = page.get_by_role("dialog")
    classes = page.get_by_role("button", name="批量整理", exact=True)
    try:
        for n in range(2):
            created.append(post(api, "environments/create", name=f"{prefix}-{n}")["id"])
        page.get_by_role("button", name="刷新", exact=True).click()
        search.fill(prefix)
        expect(chosen).to_have_count(2)
        expect(chosen.first).to_be_enabled()
        chosen.first.press("Space")
        review = page.get_by_role("button", name="只看已选", exact=True)
        expect(review).to_be_enabled()
        review.press("Enter")
        expect(review).to_have_attribute("aria-pressed", "true")
        expect(chosen).to_have_count(1)
        expect(chosen.first).to_be_checked()
        expect(search).to_have_value(prefix)
        review.press("Space")
        expect(review).to_have_attribute("aria-pressed", "false")
        expect(chosen).to_have_count(2)
        review.press("Enter")
        expect(chosen).to_have_count(1)
        chosen.first.press("Space")
        expect(chosen).to_have_count(2)
        expect(chosen.first).to_be_focused()
        expect(classes).to_have_count(0)
        pick_page = page.get_by_role("checkbox", name="选择本页已停止的环境")
        pick_page.click()
        page.get_by_role("button", name="批量清理缓存").click()
        expect(modal.locator(".cache-targets li")).to_have_count(2)
        with page.expect_response(ADMIN + "/api/v1/environments/cache-usage") as result:
            modal.get_by_role("button", name="估算大小").click()
        counted = result.value.json()["data"]
        require(
            counted["profiles"] == 2
            and counted["bytes"] == 0
            and not counted["partial"]
        )
        expect(modal.get_by_role("status")).to_contain_text("0 B")
        require(result.value.request.post_data_json["includeStorage"] is True)
        if counted["storage"] is not None:
            expect(modal.locator(".storage")).to_contain_text("驱动数据卷可用")
        modal.get_by_role("checkbox").click()
        expect(modal.get_by_role("status")).to_have_count(0)
        modal.get_by_role("button", name="取消", exact=True).click()
        classes.click()
        expect(modal).to_have_accessible_name("批量整理")
        select_field(page, "organize-group", group_name)
        select_field(page, "organize-remark", "替换备注")
        note = modal.locator("#organize-remark-text")
        note.fill("  ")
        expect(modal.get_by_role("button", name="保存", exact=True)).to_be_disabled()
        note.fill("Batch QA\n合成测试")
        expect(modal.locator(".remark-change.replace")).to_have_count(2)
        modal.locator(".ant-select:has(#organize-add) .ant-select-selector").click()
        page.locator(".ant-select-dropdown:visible").get_by_text(
            "QA-" + group_name, exact=True
        ).click()
        modal.locator(".ant-drawer-title").click()
        page.keyboard.press("Control+Shift+M")
        expect(modal).not_to_contain_text(prefix)
        page.keyboard.press("Control+Shift+M")
        expect(modal).to_contain_text(prefix)
        fit(modal)
        with page.expect_response(ADMIN + "/api/v1/console/organize") as result:
            modal.get_by_role("button", name="保存", exact=True).click()
        require(result.value.request.post_data_json["remark"] == "Batch QA\n合成测试")
        require(result.value.json()["data"] == {"updated": 2})
        modal.wait_for(state="hidden")
        expect(classes).to_have_count(0)
        with stage("apply browsing settings only to the filtered selection"):
            # Masking cleared the search. Restore it before selecting this page.
            search.fill(prefix)
            expect(chosen).to_have_count(2)
            expect(
                page.locator(".profiles tbody tr").filter(has_text=prefix)
            ).to_have_count(2)
            pick_page.click()
            page.get_by_role("button", name="批量设置", exact=True).click()
            expect(modal).to_have_accessible_name("批量设置")
            save = modal.get_by_role("button", name="保存", exact=True)
            expect(save).to_be_disabled()
            for key, label in (("blockImages", "开启"), ("disableGpu", "停用")):
                rule = modal.locator(".rule").filter(has=page.locator("#rule-" + key))
                rule.locator("label").filter(has_text=label).click()
            limit = modal.locator("#batch-image-limit")
            limit.fill("2097152")
            expect(save).to_be_disabled()
            limit.fill("64")
            cache_rule = modal.locator(".rule").filter(
                has=page.locator("#rule-diskCacheMiB")
            )
            cache_rule.locator("label").filter(has_text="自定义").click()
            cache = modal.locator("#batch-disk-cache")
            cache.fill("2048")
            expect(save).to_be_disabled()
            cache.fill("１２８")
            preview = modal.locator(".review li")
            expect(preview).to_have_count(2)
            expect(preview.filter(has_text=prefix)).to_have_count(2)
            with page.expect_response(ADMIN + "/api/v1/console/browsing") as result:
                save.click()
            body = result.value.request.post_data_json
            require(sorted(item["id"] for item in body["items"]) == sorted(created))
            patch = {
                "blockImages": True,
                "imageLimitKiB": 64,
                "disableGpu": True,
                "diskCacheMiB": 128,
            }
            require(body["browsing"] == patch)
            require(result.value.json()["data"] == {"updated": 2})
            modal.wait_for(state="hidden")
            expect(classes).to_have_count(0)
        changed = post(api, "environments", ids=created)
        require(
            len(changed) == 2
            and all(
                p["groupId"] == group_id
                and p["tags"] == [tag]
                and p["remark"] == "Batch QA\n合成测试"
                and p["browsing"] == patch
                for p in changed
            )
        )
    finally:
        for ident in created:
            post(api, "environments/delete", id=ident)
    search.fill("")
    page.get_by_role("button", name="刷新", exact=True).click()


def reject_duplicate_username(page, password, action):
    dialog = page.get_by_role("dialog")
    username = dialog.locator("#platform-user")
    check = dialog.locator("#check-username")
    save = dialog.get_by_role("button", name="保存环境", exact=True)
    prompt = page.locator("dialog:modal")
    verify = prompt.locator("#verify-account")
    confirm = prompt.get_by_role("button", name="检查并保存", exact=True)
    checked = ADMIN + "/api/v1/console/" + action + "-checked"
    ordinary = ADMIN + "/api/v1/environments/" + action
    attempts = []

    # Count only endpoint names. Checked saves carry the administrator password.
    def observe(request):
        if request.url in (ordinary, checked):
            attempts.append(request.url)

    expect(check).to_be_disabled()
    expect(check).not_to_be_checked()
    username.fill(SAMPLE_USERNAME)
    check.check()
    page.on("request", observe)
    try:
        save.click()
        expect(confirm).to_be_disabled()
        verify.fill("cancelled-fixture")
        prompt.get_by_role("button", name="取消", exact=True).click()
        prompt.wait_for(state="detached")
        expect(username).to_have_value(SAMPLE_USERNAME)
        expect(check).to_be_checked()
        require(not attempts)

        save.click()
        expect(verify).to_have_value("")
        expect(confirm).to_be_disabled()
        verify.fill(password)
        with page.expect_response(checked) as rejected:
            confirm.click()
        require(rejected.value.status == 409)
        require(rejected.value.json()["code"] == "account_name_taken")
        prompt.wait_for(state="detached")
        expect(dialog.locator("#editor-error")).to_contain_text(
            "已有相同的平台用户名，请核对。"
        )
        expect(username).to_be_focused()
        expect(username).to_have_value(SAMPLE_USERNAME)
        expect(username).to_have_attribute("aria-describedby", "editor-error")
        expect(check).to_be_checked()
        require(attempts == [checked])
    finally:
        page.remove_listener("request", observe)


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
    browsing = {
        "blockImages": True,
        "imageLimitKiB": 32,
        "diskCacheMiB": 64,
        "blockCamera": True,
        "blockClipboardRead": True,
        "limitAutoplay": True,
    }

    nav = page.get_by_role("navigation", name="主导航")
    page.emulate_media(color_scheme="light", reduced_motion="reduce")
    with stage("login"):
        page.goto(ADMIN, wait_until="networkidle")
        password_input.wait_for()
        page.evaluate("document.fonts.ready")
        fonts = page.evaluate("""performance.getEntriesByType("resource")
              .map(r => new URL(r.name).pathname).filter(p => p.endsWith(".woff2"))""")
        require(fonts and all(p.startswith("/assets/boring-console-") for p in fonts))
        card = page.locator(".login-card")
        submit = page.get_by_role("button", name="登录", exact=True)
        expect(submit).to_be_disabled()
        password_input.fill(password)
        viewport = page.viewport_size
        try:
            for size in (viewport, {"width": 390, "height": 844}):
                if size != viewport:
                    page.set_viewport_size(size)
                # Check both hit targets without sending a second login request.
                password_input.click(trial=True)
                submit.click(trial=True)
                fit(page.locator("main.login"))
                fit(card)
                require(
                    card.evaluate("""card => {
                        const box = card.getBoundingClientRect();
                        const style = getComputedStyle(card);
                        const main = card.parentElement;
                        const outer = getComputedStyle(main);
                        const left = parseFloat(outer.paddingLeft);
                        const room = main.clientWidth - left - parseFloat(outer.paddingRight);
                        const x = box.left - main.getBoundingClientRect().left;
                        return Math.abs(box.width - Math.min(414, room)) <= 1
                            && x >= left - 1 && x + box.width <= left + room + 1
                            && style.padding === "20px 22px"
                            && style.borderRadius === style.getPropertyValue("--co-radius-lg").trim();
                    }""")
                )
        finally:
            page.set_viewport_size(viewport)
        submit.click()
        page.get_by_role("button", name="新建环境").wait_for()
        fit(root)
        require(not post(api, "environments", name=name))

    with stage("unchanged console refresh"):
        with page.expect_response(ADMIN + "/api/v1/console/sync") as response:
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        previous = response.value.request.post_data_json
        require(set(previous) == {"revision", "profilesRevision"})
        require(all(len(value) == 64 for value in previous.values()))
        require(response.value.json()["data"] == {"revision": previous["revision"]})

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

    with stage("tag management and usage counts"):
        exercise_tag_manager(page, api)

    with stage("group confirmation and focus"):
        page.keyboard.press("Alt+3")
        expect(nav.get_by_role("button", name="分组管理")).to_have_attribute(
            "aria-current", "page"
        )
        page.get_by_role("button", name="新建分组").click()
        expect(dialog.get_by_label("分组名称")).to_be_focused()
        dialog.get_by_label("分组名称").fill(name)
        rank = dialog.get_by_label("排序值")
        rank.fill("1.5")
        dialog.get_by_role("button", name="保存", exact=True).click()
        expect(dialog.get_by_role("alert")).to_contain_text("排序值应为整数")
        rank.fill("-17")
        dialog.get_by_role("button", name="保存", exact=True).click()
        expect(row.locator(".group-order")).to_contain_text("-17")
        row.get_by_title("编辑分组").click()
        expect(rank).to_have_value("-17")
        rank.clear()
        dialog.get_by_role("button", name="保存", exact=True).click()
        expect(row.locator(".group-order")).to_contain_text("0")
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

    with stage("create a group without leaving the profile draft"):
        add_group = dialog.get_by_role("button", name="新建分组")
        add_group.click()
        prompt = page.locator("dialog:modal")
        group_input = prompt.get_by_label("分组名称")
        expect(group_input).to_be_focused()
        group_input.fill(name)
        page.keyboard.press("Control+Shift+M")
        expect(group_input).to_have_count(0)
        page.keyboard.press("Control+Shift+M")
        expect(group_input).to_have_value(name)
        expect(group_input).to_be_focused()
        with page.expect_response(ADMIN + "/api/group/add") as created:
            group_input.press("Enter")
        group_id = created.value.json()["data"]["id"]
        expect(add_group).to_be_focused()
        selected = dialog.locator(
            ".ant-select:has(#env-group) .ant-select-selection-item"
        )
        expect(selected).to_have_text(name)
        expect(dialog.get_by_label("环境名称")).to_have_value(name)

    with stage("numeric precision and invalid drafts"):
        wait = dialog.locator("#wait")
        wait.fill("1,5")
        dialog.get_by_role("button", name="指纹设置").click()
        dialog.get_by_role("button", name="保存环境").click()
        expect(wait).to_be_focused()
        expect(wait).to_have_attribute("aria-invalid", "true")
        expect(wait).to_have_value("1,5")
        wait.fill("１．１２５")
        dialog.get_by_role("button", name="指纹设置").click()
        width = dialog.locator("#width")
        width.fill("1280.6")
        dialog.get_by_role("button", name="基础设置").click()
        dialog.get_by_role("button", name="保存环境").click()
        expect(width).to_be_focused()
        expect(width).to_have_attribute("aria-invalid", "true")
        expect(width).to_have_value("1280.6")
        width.fill("１２８０")
        dialog.get_by_role("button", name="基础设置").click()

    with stage("save the profile with its new group"):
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
        require(profile["groupId"] == group_id)
        require(profile["startup"]["waitMs"] == 1125 and profile["size"][0] == 1280)
        require(profile["mode"] == "temporary" and profile["name"] == name)
        require(prefs.items() <= profile.items())
        ident = profile["id"]

    exercise_proxy_library(page, api, row, ident)

    with stage("tags, account protection and startup settings"):
        row.get_by_title("编辑环境").click()
        expect(dialog.locator("#wait")).to_have_value("1.125")
        dialog.locator("#wait").fill("0")
        dialog.locator("#env-platform").fill("example.test")
        add_group.click()
        group_input.fill(" " + name + " ")
        expect(prompt.get_by_role("alert")).to_contain_text("分组名称已存在")
        expect(prompt.get_by_role("button", name="创建分组")).to_be_disabled()
        page.keyboard.press("Escape")
        expect(add_group).to_be_focused()
        expect(dialog.locator("#env-platform")).to_have_value("example.test")
        dialog.get_by_role("button", name="新建标签").click()
        prompt.get_by_label("标签名称").fill("QA-" + name)
        prompt.get_by_role("button", name="创建标签").click()
        prompt.wait_for(state="detached")
        expect(dialog.locator(".tag-bar")).to_contain_text("QA-")
        dialog.locator("#platform-user").fill(SAMPLE_USERNAME)
        dialog.locator("#platform-password").fill("synthetic-sample")
        dialog.locator("#platform-totp").fill("dummy-fixture")
        dialog.locator(".tabs").get_by_role("button", name="Cookie", exact=True).click()
        sample = json.dumps(
            [{"name": "stage", "value": "synthetic", "domain": "probe.test"}]
        )
        draft = dialog.locator(".cookie-row textarea")
        draft.fill(sample)
        dialog.locator(".cookie-backup-open").click()
        expect(prompt.locator(".cookie-backup-cancel")).to_be_focused()
        expect(prompt).to_contain_text("1 条 Cookie")
        expect(prompt).not_to_contain_text("synthetic")
        expect(prompt).not_to_contain_text("probe.test")
        page.keyboard.press("Escape")
        prompt.wait_for(state="detached")
        dialog.locator(".bb-drawer-privacy").click()
        expect(draft).to_have_count(0)
        expect(dialog.locator("#platform-user")).to_have_count(0)
        dialog.get_by_role("button", name="显示敏感信息").click()
        expect(draft).to_have_value(sample)
        expect(dialog.locator("#platform-user")).to_have_value(SAMPLE_USERNAME)
        dialog.get_by_role("button", name="常用设置").click()
        dialog.locator(".setting").filter(has_text="禁止加载图片").get_by_role(
            "switch"
        ).click()
        limit = dialog.locator("#image-limit")
        expect(limit).to_have_value("0")
        for value in ("", "-1", "1.5", "2 3", "2097152"):
            limit.fill(value)
            limit.press("Tab")
            expect(limit).to_have_value(value)
            expect(limit).to_have_attribute("aria-invalid", "true")
        dialog.get_by_role("button", name="基础设置").click()
        page.keyboard.press("Control+Shift+M")
        expect(limit).to_have_count(0)
        page.keyboard.press("Control+Shift+M")
        dialog.get_by_role("button", name="保存环境").click()
        expect(limit).to_be_focused()
        expect(limit).to_have_attribute("aria-describedby", "editor-error image-help")
        expect(limit).to_have_value("2097152")
        expect(dialog.get_by_role("alert")).to_contain_text("拦截阈值")
        limit.fill("３２ KiB")
        limit.press("Tab")
        expect(limit).to_have_attribute("aria-invalid", "false")
        expect(limit).to_have_attribute("aria-describedby", "image-help")
        expect(limit).to_have_value("32")
        more = dialog.locator(".common-fields details.more > summary")
        more.click()
        autoplay = (
            dialog.locator(".setting")
            .filter(has_text="限制有声自动播放")
            .get_by_role("switch")
        )
        autoplay.click()
        expect(autoplay).to_have_attribute("aria-checked", "true")
        clipboard = dialog.locator(".setting").filter(has_text="剪贴板权限")
        select_option(page, clipboard, "禁止读取剪贴板")
        window_settings = dialog.locator("details.settings-card").filter(
            has=page.locator("#desktop-window-size")
        )
        window_settings.locator("summary").click()
        select_field(page, "desktop-window-size", "1366 × 768")
        select_field(page, "desktop-window-size", "自定义")
        outer_width = dialog.locator("#desktop-width")
        outer_height = dialog.locator("#desktop-height")
        expect(outer_height).to_have_value("768")
        # Opening the custom inputs alone must not pin the previous preset.
        select_field(page, "desktop-window-size", "1440 × 900")
        select_field(page, "desktop-window-size", "自定义")
        expect(outer_width).to_have_value("1440")
        expect(outer_height).to_have_value("900")
        outer_width.fill("499")
        window_settings.locator("summary").click()
        dialog.get_by_role("button", name="保存环境").click()
        expect(outer_width).to_be_focused()
        expect(outer_width).to_have_attribute("aria-invalid", "true")
        expect(outer_width).to_have_attribute(
            "aria-describedby", "editor-error desktop-window-help"
        )
        expect(outer_height).to_have_attribute(
            "aria-describedby", "desktop-window-help"
        )
        outer_width.fill("１０１０")
        expect(outer_width).to_have_attribute("aria-describedby", "desktop-window-help")
        outer_height.fill("640")
        disk_cache = dialog.locator("#disk-cache-mib")
        performance = dialog.locator("details.settings-card").filter(
            has=page.locator("#disk-cache-mib")
        )
        performance.locator("summary").click()
        disk_cache.fill("1.5")
        expect(disk_cache).to_have_attribute("aria-invalid", "true")
        disk_cache.fill("６４")
        expect(disk_cache).to_have_attribute("aria-invalid", "false")
        expect(dialog.locator("#width")).to_have_value("1280")
        dialog.get_by_role("button", name="指纹设置").click()
        dialog.locator(".permission-list label").filter(
            has_text="禁止使用摄像头"
        ).get_by_role("switch").click()
        dialog.get_by_role("button", name="保存环境").click()
        dialog.wait_for(state="hidden")
        profile = post(api, "environments/detail", id=ident)
        require(len(profile["tags"]) == 1 and profile["platform"] == "example.test")
        require("waitMs" not in profile.get("startup", {}))
        require(profile["startup"]["windowSize"] == [1010, 640])
        require("account" not in profile and "startupCookies" not in profile)
        require(profile["pendingCookieCount"] == 1)
        require(profile["browsing"] == browsing)
        row.get_by_title("编辑环境").click()
        expect(limit).to_have_value("32")
        expect(disk_cache).to_have_value("64")
        expect(dialog).to_contain_text("已加密保存平台账号")
        expect(dialog).to_contain_text("待导入 1 条 Cookie")
        dialog.get_by_role("button", name="替换账号").click()
        dialog.get_by_role("button", name="保存环境").click()
        expect(dialog.locator("#platform-user")).to_be_focused()
        expect(dialog).to_contain_text("请填写新账号，或选择保留原账号。")
        dialog.get_by_role("button", name="保留原账号").click()
        dialog.get_by_role("button", name="查看账号").click()
        prompt.locator("#verify-account").fill("wrong-for-test")
        prompt.get_by_role("button", name="查看账号").click()
        expect(prompt.get_by_role("alert")).to_contain_text("管理员密码错误")
        prompt.locator("#verify-account").fill(password)
        prompt.get_by_role("button", name="查看账号").click()
        prompt.wait_for(state="detached")
        expect(dialog.locator("#saved-username")).to_have_value(SAMPLE_USERNAME)
        page.keyboard.press("Control+Shift+M")
        expect(page.locator("#saved-username")).to_have_count(0)
        page.keyboard.press("Control+Shift+M")
        expect(dialog.get_by_role("button", name="查看账号")).to_be_visible()
        expect(page.locator("#saved-username")).to_have_count(0)
        page.keyboard.press("Escape")
        dialog.wait_for(state="hidden")

    with stage("return to the source details after discarding a nested edit"):
        row.locator(".profile-link").click()
        dialog.locator('[data-detail-action="edit"]').click()
        expect(dialog).to_have_accessible_name("编辑环境")
        dialog.locator("#env-name").fill("Uncommitted-" + secrets.token_hex(4))
        dialog.get_by_role("button", name="取消", exact=True).click()
        prompt.get_by_role("button", name="放弃更改").click()
        prompt.wait_for(state="detached")
        expect(dialog).to_have_accessible_name("环境详情")
        expect(dialog).to_contain_text(ident)
        expect(dialog.locator('[data-detail-action="edit"]')).to_be_focused()

    with stage("reuse browsing settings without account or pending cookies"):
        reused = "Reuse-" + secrets.token_hex(5)
        dialog.get_by_role("button", name="复用设置", exact=True).click()
        expect(dialog).to_have_accessible_name("新建环境")
        for field in (
            "#env-name",
            "#env-platform",
            "#platform-user",
            "#platform-password",
            "#platform-totp",
            "#urls",
            ".cookie-row textarea",
        ):
            expect(dialog.locator(field)).to_have_value("")
        dialog.locator("#env-name").fill(reused)

    with stage("cancel verification and reject a duplicate on create"):
        reject_duplicate_username(page, password, "create")
        require(not post(api, "environments", name=reused))
        dialog.locator("#platform-user").clear()
        expect(dialog.locator("#check-username")).not_to_be_checked()
        expect(dialog.locator("#check-username")).to_be_disabled()

    with stage("save the reused draft once without account data"):
        with page.expect_response(ADMIN + "/api/v1/environments/create") as result:
            dialog.get_by_role("button", name="保存环境").click()
        submitted = result.value.request.post_data_json
        private = {"id", "revision", "proxyId", "account", "startupCookies"}
        require(private.isdisjoint(submitted))
        require(submitted["urls"] == [] and submitted["proxy"] is None)
        saved = result.value.json()["data"]
        require(saved["id"] != ident and saved["name"] == reused)
        require(not saved["hasAccount"] and saved["pendingCookieCount"] == 0)
        require(saved["browsing"] == browsing and saved["tags"] == profile["tags"])
        duplicate = page.locator("tbody tr").filter(
            has=page.get_by_text(reused, exact=True)
        )

    with stage("cancel verification and reject a duplicate on edit"):
        duplicate.get_by_title("编辑环境").click()
        expect(dialog).to_have_accessible_name("编辑环境")
        reject_duplicate_username(page, password, "edit")
        (current,) = [
            item
            for item in console_sync(page)["environments"]
            if item["id"] == saved["id"]
        ]
        require(current["revision"] == saved["revision"] and not current["hasAccount"])
        dialog.get_by_role("button", name="取消", exact=True).click()
        prompt.get_by_role("button", name="放弃更改").click()
        prompt.wait_for(state="detached")
        dialog.wait_for(state="hidden")
        duplicate.get_by_title("删除环境").click()
        dialog.get_by_role("button", name="确认删除").click()
        duplicate.wait_for(state="detached")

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
        field = dialog.locator("#urls")
        field.fill("https://existing.test/keep")
        urls = ["https://one.test/items,a?tags=a,b", "https://two.test/"]
        # Exercise the paste event without touching the system clipboard.
        for split in (False, True):
            pasted = urls if split else urls * 6
            field.evaluate(
                """(field, text) => {
                    field.focus();
                    field.select();
                    const data = new DataTransfer();
                    data.setData('text/plain', text);
                    field.dispatchEvent(new ClipboardEvent('paste', {
                        clipboardData: data, bubbles: true, cancelable: true
                    }));
                }""",
                ",".join(pasted),
            )
            preview = page.locator("dialog:modal")
            expect(preview.locator("li")).to_have_text(pasted)
            if split:
                preview.get_by_role("button", name="拆分粘贴").click()
                expect(field).to_have_value("\n".join(urls))
            else:
                viewport = page.viewport_size
                page.set_viewport_size({"width": 740, "height": 360})
                # Chromium updates dynamic viewport units after the resize event.
                # Send End only when focus can scroll the inner region.
                page.wait_for_function(
                    """() => {
                        const modal = document.querySelector("dialog:modal");
                        const body = modal?.querySelector(".dialog-body");
                        if (!body || body.scrollHeight <= body.clientHeight) return false;
                        const box = modal.getBoundingClientRect();
                        return box.top >= 0 && box.bottom <= innerHeight;
                    }"""
                )
                preview.get_by_role("button", name="取消").press("Shift+Tab")
                expect(preview.locator("ol")).to_be_focused()
                page.keyboard.press("End")
                page.wait_for_function(
                    "() => document.querySelector('dialog:modal .dialog-body').scrollTop > 0"
                )
                require(
                    preview.evaluate("el => el.scrollHeight <= el.clientHeight + 1")
                )
                page.keyboard.press("Escape")
                page.set_viewport_size(viewport)
                expect(field).to_have_value("https://existing.test/keep")
            expect(field).to_be_focused()
        order = dialog.locator("#url-order li")
        field.fill("\n".join([*urls, urls[0]]))
        dialog.get_by_role("button", name="去重（1）", exact=True).click()
        expect(field).to_have_value("\n".join(urls))
        dialog.locator('[aria-controls="url-order"]').click()
        order.nth(1).locator(".edit").press("Alt+ArrowUp")
        expect(field).to_have_value("\n".join(reversed(urls)))
        order.nth(1).locator(".remove").click()
        expect(field).to_have_value(urls[1])
        field.fill("\n".join(f"https://example.test/{n}" for n in range(13)))
        dialog.get_by_role("button", name="选择超出的网址").click()
        require(
            field.evaluate("el=>el.value.slice(el.selectionStart,el.selectionEnd)")
            == "https://example.test/12"
        )
        field.fill("")
        dialog.get_by_role("button", name="常用设置").click()
        more = dialog.locator(".common-fields details.more")
        more.locator("summary").click()
        proxy_tab = dialog.get_by_role("button", name="代理设置")
        proxy_tab.click()
        page.keyboard.press("Tab")
        expect(dialog.locator("#proxy-source")).to_be_focused()
        page.keyboard.press("Shift+Tab")
        expect(proxy_tab).to_be_focused()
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
        expect(dialog.locator("#server")).to_be_focused()
        expect(more).to_have_attribute("open", "")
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

    with stage("organize stopped profiles and inspect caches without deleting them"):
        exercise_organization(page, api, group_id, name, profile["tags"][0])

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
        expect(
            dialog.get_by_role("columnheader", name="本次启动", exact=True)
        ).to_have_count(0)
        single = dialog.locator(".start-once")
        single.locator("summary").click()
        expect(single.get_by_role("button", name="以空白页启动")).to_be_enabled()
        single.get_by_text("指定网址", exact=True).click()
        address = single.locator("#start-once-url")
        once = single.get_by_role("button", name="用此网址启动")
        address.fill("https://example.test/a\nhttps://example.test/b")
        expect(single.locator("#start-once-error")).to_be_visible()
        expect(once).to_be_disabled()
        address.fill("https://example.test/once?part=1,2#section")
        expect(once).to_be_enabled()
        fit(single)
        single.locator("summary").click()
        expect(dialog).to_contain_text("1010 × 640")
        expect(dialog.locator(".resource-usage")).to_have_count(0)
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
            if setting == "常用设置":
                more.locator("summary").click()
                expect(autoplay).to_have_attribute("aria-checked", "true")
                expect(clipboard.locator(".ant-select-selection-item")).to_have_text(
                    "禁止读取剪贴板"
                )
                window_settings.locator("summary").click()
                select_field(page, "desktop-window-size", "自定义")
                expect(outer_width).to_have_value("1010")
                expect(outer_height).to_have_value("640")
                fit(window_settings.locator(".window-pair"))
                outer_width.fill("499")
                select_field(page, "desktop-window-size", "1280 × 720")
                page.keyboard.press("Control+Shift+M")
                expect(window_settings).to_have_count(0)
                page.keyboard.press("Control+Shift+M")
                select_field(page, "desktop-window-size", "自定义")
                expect(outer_width).to_have_value("499")
                expect(outer_height).to_have_value("640")
                # Revert to the original unlisted size. Ignore the inactive draft.
                select_field(page, "desktop-window-size", "1010 × 640")
                expect(outer_width).to_have_count(0)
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
        require(saved["browsing"] == browsing)
        require(saved["startup"]["windowSize"] == [1010, 640])

    with stage("console launch and read-only preview"):
        with page.expect_request(ADMIN + "/api/v1/console/start") as launching:
            row.get_by_role("button", name="启动").click()
        require(launching.value.post_data_json == {"id": ident})
        view = row.get_by_title("查看与接管")
        view.wait_for(timeout=45000)
        current = post(api, "environments/detail", id=ident)["instance"]
        require(current["state"] == "running" and current["preferences"] == prefs)
        require(current["browsing"] == browsing)
        target = {"id": ident, "instanceId": current["instanceId"]}
        fit(root)
        page.set_viewport_size({"width": 1280, "height": 850})
        page.keyboard.press("Alt+2")
        trigger = page.locator(".manage-resources")
        resources = page.locator(".bb-drawer-resources .resources")
        for attempt in range(2):
            with page.expect_response("**/api/v1/console/resources") as result:
                if attempt:
                    resources.locator(".resource-header button").click()
                else:
                    trigger.click()
            response = result.value
            require(
                response.ok and response.request.post_data_json == {"items": [target]}
            )
            data = response.json()["data"]
            require(len(data) == 1 and target.items() <= data[0].items())
            expect(resources.locator(".resource-list tbody tr")).to_have_count(1)
            expect(resources.locator(".summary dd")).to_have_count(3)
            if sys.platform == "linux":
                require(data[0]["processes"] > 0 and data[0]["sampleMs"] >= 490)
                expect(resources.locator(".summary dd").last).to_contain_text(
                    str(data[0]["processes"])
                )
            else:
                require(data[0].get("code") == "resources_unavailable")
                expect(resources.locator(".resource-list .issue")).to_be_visible()
            fit(resources)
        page.keyboard.press("Escape")
        resources.wait_for(state="hidden")
        expect(trigger).to_be_focused()
        page.keyboard.press("Alt+1")
        row.locator(".profile-link").click()
        expect(
            dialog.get_by_role("columnheader", name="本次启动", exact=True)
        ).to_be_visible()
        expect(dialog.locator(".start-once")).to_have_count(0)
        usage = dialog.locator(".resource-usage")
        expect(usage.get_by_role("status")).to_be_empty()
        with page.expect_response("**/api/v1/instances/resources") as result:
            usage.get_by_role("button", name="测量", exact=True).click()
        response = result.value
        require(response.request.post_data_json == target)
        if response.status == 422 and sys.platform != "linux":
            expect(usage).to_contain_text("当前系统不支持资源测量。")
        else:
            require(response.ok)
            data = response.json()["data"]
            require(data["processes"] > 0 and data["sampleMs"] >= 490)
            expect(usage).to_contain_text("内存（PSS）")
            expect(usage).to_contain_text("快照")
            expect(usage.get_by_role("button", name="重新测量")).to_be_visible()
            if data["pssMiB"] is not None:
                expect(usage.get_by_role("status")).to_contain_text("MiB")
        fit(usage)
        dialog.get_by_role("button", name="查看与接管").click()
        image = dialog.get_by_alt_text("实时浏览器画面")
        image.wait_for()
        require(
            image.evaluate("image => image.decode().then(() => image.naturalWidth > 0)")
        )
        expect(dialog.locator(".viewer-controls")).to_have_count(0)

    with stage("manual control without a connected program"):
        status = dialog.locator(".viewer-status")
        expect(status).to_contain_text("申请接管后可操作")
        request = dialog.get_by_role("button", name="申请接管")
        request.click()
        down = dialog.get_by_role("button", name="向下翻页")
        expect(down).to_be_enabled(timeout=15000)
        with page.expect_response("**/api/v1/window/key") as delivered:
            down.click()
        require(delivered.value.ok)
        body = delivered.value.request.post_data_json
        require(target.items() <= body.items() and body["key"] == "PageDown")
        require(isinstance(body.get("tabId"), str) and bool(body["tabId"]))
        with page.expect_response("**/api/v1/window/release") as released:
            dialog.get_by_role("button", name="交还控制权").click()
        require(released.value.ok)
        expect(request).to_be_enabled(timeout=15000)
        expect(status).to_contain_text("申请接管后可操作")
        expect(dialog.locator(".viewer-controls")).to_have_count(0)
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
        saved = console_sync(page)
        live = post(
            api,
            "start",
            id=ident,
            mode="resident",
            policy="fixed",
            preferences={"timezoneId": "Asia/Tokyo"},
        )
        update = console_sync(page, saved)
        require(set(update) == {"revision", "instances"})
        require(
            any(
                item["id"] == ident and item["instanceId"] == live["instanceId"]
                for item in update["instances"]
            )
        )
        page.get_by_role("button", name="刷新", exact=True).click()
        expect(row).to_contain_text("长期常驻")
        expect(row).to_contain_text("固定配置")
        row.locator(".profile-link").click()
        expect(dialog).to_contain_text("Asia/Tokyo")
        expect(dialog).to_contain_text("UTC")
        dialog.get_by_role("button", name="查看与接管").click()
        image.wait_for()
        expect(status).to_contain_text("自动化继续运行")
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
        page.keyboard.press("Alt+3")
        row.get_by_title("删除空分组").click()
        dialog.get_by_role("button", name="确认删除").click()
        row.wait_for(state="detached")
        page.keyboard.press("Alt+1")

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
            if "--review" in sys.argv[1:]:
                page.context.close()
                from console_review import exercise_review

                exercise_review(browser, ADMIN, Path("/tmp/console-review"))
        finally:
            browser.close()
            api.dispose()
    print("Desktop and mobile console checks passed")


if __name__ == "__main__":
    main()
