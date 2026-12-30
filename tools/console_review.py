# SPDX-License-Identifier: GPL-3.0-only
"""Review the shipped console with fixed local responses and no login."""

import re

from playwright.sync_api import expect

_TAG = {"id": "release", "tagName": "发布验收", "tagColor": "#2563EB"}
_ARCHIVE = {"id": "release-archive", "tagName": "发布验收归档", "tagColor": "#64748B"}
_LINKED = ["会员中心", "结算流程", "订单回归", "表单校验", "搜索结果"]
_DRAFT = "订单回归 · 快速检查"
_USERNAME = "demo-reviewer"
_MARKER = "preview-only"


def _snapshot():
    groups = [
        {"id": "default", "groupName": "未分组"},
        {"id": "automation", "groupName": "自动化测试"},
        {"id": "daily", "groupName": "日常浏览"},
        {"id": "acceptance", "groupName": "应用验收"},
    ]
    names = [
        "下载与导出",
        "扩展验证",
        "文档查阅",
        "首页巡检",
        "会员中心",
        "结算流程",
        *(f"回归样例 {i:02}" for i in range(1, 45)),
        "订单回归",
        "打印预览",
        "界面缩放",
        "表单校验",
        "搜索结果",
        "收藏夹整理",
    ]
    sizes = {2: [1440, 900], 3: [1366, 768], 4: [1280, 800], 5: [1536, 864]}
    modes = {1: "temporary", 4: "temporary", 6: "resident"}
    proxies = {2: "http://proxy.test:8080", 3: "socks5://relay.test:1080"}
    rows = []
    for seq, name in enumerate(names, 1):
        group = groups[{1: 1, 3: 2, 4: 1, 6: 1}.get(seq, 3)]
        mode = modes.get(seq, "persistent")
        rows.append(
            {
                "id": f"demo-{seq:06d}",
                "seq": seq,
                "name": name,
                "revision": f"row-{seq}",
                "groupId": group["id"],
                "groupName": group["groupName"],
                "mode": mode,
                "policy": "auto",
                "effectivePolicy": "random" if mode == "temporary" else "fixed",
                "size": sizes.get(seq, [1280, 720]),
                "locale": "zh-CN",
                "timezoneId": "Asia/Shanghai",
                "colorScheme": "dark",
                "reducedMotion": "reduce",
                "urls": [],
                "remark": "",
                "proxy": {"server": proxies[seq], "authenticated": False}
                if seq in proxies
                else None,
                "instance": None,
            }
        )
        if name in _LINKED:
            rows[-1].update(tags=[_TAG["id"]], tagNames=[_TAG["tagName"]])
        if name == "打印预览":
            # Text search would include this row. An exact tag filter must not.
            rows[-1].update(
                tags=[_ARCHIVE["id"]],
                tagNames=[_ARCHIVE["tagName"]],
                remark=_TAG["tagName"],
            )
        if name == "订单回归":
            # This flag lets the UI offer replacement. There is no stored
            # account, and the reveal endpoint is never allowed.
            rows[-1].update(hasAccount=True, browsing={"diskCacheMiB": 64})
    rows[5]["instance"] = {
        "id": rows[5]["id"],
        "instanceId": "demo-resident",
        "mode": "resident",
        "state": "running",
        "policy": "fixed",
        "size": [1280, 720],
        "proxyServer": None,
    }
    return {
        "revision": "demo-view",
        "profilesRevision": "demo-profiles",
        "catalogRevision": "demo-groups",
        "groups": groups,
        "environments": rows,
    }


def exercise_review(browser, admin, shots):
    """Capture seven views in a new context. No credentials or API client."""
    stage = "isolated context"
    problems = []
    frames = {}
    desktop = {"width": 1280, "height": 900}
    data = _snapshot()
    titles = [row["name"] for row in data["environments"]]
    target = next(row for row in data["environments"] if row["name"] == "订单回归")
    latest = {
        **target,
        "name": "订单回归 · 全量检查",
        "revision": "row-51-updated",
        "size": [1440, 900],
        "startup": {"waitMs": 15000},
        "browsing": {"memorySaver": True, "diskCacheMiB": 128},
    }
    read_only = {
        admin + "/api/v1/health": {"ok": True},
        admin + "/api/v1/console/tags": {
            "catalogRevision": data["catalogRevision"],
            "tags": [{**_TAG, "used": len(_LINKED)}, {**_ARCHIVE, "used": 1}],
        },
        admin + "/api/v1/editor": {
            "system": "Linux",
            "arch": "x86_64",
            "canCheckProxy": False,
            "proxies": [],
            "tags": [_TAG, _ARCHIVE],
        },
    }
    checked = admin + "/api/v1/console/edit-checked"
    duplicated = conflicted = False
    static = re.compile(re.escape(admin) + r"/assets/[\w.-]+\.(?:js|css|svg|woff2|txt)")

    def intercept(route):
        nonlocal duplicated, conflicted
        request = route.request
        url = request.url
        if request.method == "GET" and (url == admin + "/" or static.fullmatch(url)):
            # Never follow a redirect out of the static allowlist.
            response = route.fetch(
                headers={"Accept-Encoding": "identity"}, max_redirects=0, timeout=15000
            )
            if response.status == 200 and "set-cookie" not in response.headers:
                return route.fulfill(response=response)
        elif request.method == "POST" and url.startswith(admin + "/api/v1/"):
            fields = request.post_data_json
            if not isinstance(fields, dict):
                problems.append("blocked request")
                return route.abort()
            if url in read_only and fields == {}:
                return route.fulfill(json={"success": True, "data": read_only[url]})
            if url == admin + "/api/v1/console/sync" and fields.keys() <= {
                "revision",
                "profilesRevision",
            }:
                same = fields.get("revision") == data["revision"]
                body = {"revision": data["revision"]} if same else data
                return route.fulfill(json={"success": True, "data": body})
            if (
                url == checked
                and not duplicated
                and not conflicted
                and fields.keys() == {"password", "environment"}
                and fields["password"] == _MARKER
                and isinstance(draft := fields["environment"], dict)
                and draft.get("id") == target["id"]
                and draft.get("revision") == target["revision"]
                and draft.get("name") == target["name"]
                and draft.get("account") == {"username": _USERNAME}
                and draft.get("urls") == []
                and not {"startupCookies", "proxy", "proxyId"} & draft.keys()
            ):
                duplicated = True
                return route.fulfill(
                    status=409, json={"success": False, "code": "account_name_taken"}
                )
            if (
                url == admin + "/api/v1/environments/edit"
                and not conflicted
                and fields.get("id") == target["id"]
                and fields.get("revision") == target["revision"]
                and fields.get("name") == _DRAFT
                and fields.get("startup") == {"waitMs": 5000}
                and fields.get("urls") == []
                and not {"account", "startupCookies", "proxy"} & fields.keys()
            ):
                # Publish the competing snapshot for the automatic refresh.
                # The submitted draft is rejected and never becomes saved data.
                conflicted = True
                data["revision"] = "demo-view-updated"
                data["profilesRevision"] = "demo-profiles-updated"
                data["environments"][data["environments"].index(target)] = latest
                return route.fulfill(
                    status=409, json={"success": False, "code": "profile_changed"}
                )
            if (
                url == admin + "/api/v1/environments/detail"
                and conflicted
                and fields == {"id": target["id"]}
            ):
                return route.fulfill(json={"success": True, "data": latest})
        problems.append("blocked request")
        route.abort()

    def capture(name):
        page.mouse.move(2, 2)
        page.evaluate("document.fonts.ready.then(() => true)")
        page.wait_for_function("""() => !document.getAnimations().some(a =>
            a.playState === 'running' && Number.isFinite(a.effect?.getComputedTiming().endTime))""")
        passwords = page.locator("input[type=password]")
        if name == "duplicate.png":
            # The prompt must be gone. Only the empty replacement inputs remain.
            expect(
                page.locator("dialog:modal, #verify-account, [data-account-reveal]")
            ).to_have_count(0)
            expect(passwords).to_have_count(2)
            for field in ("platform-password", "platform-totp"):
                expect(page.locator(f"#{field}[type=password]")).to_have_value("")
            expect(page.locator("#platform-user")).to_have_value(_USERNAME)
        else:
            expect(passwords).to_have_count(0)
        if (
            problems
            or context.cookies()
            or len(context.pages) != 1
            or page.url != admin + "/"
        ):
            raise RuntimeError
        frames[name] = page.screenshot(animations="disabled", caret="hide")

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def box(name):
        return rows.filter(has=button(name)).locator("input[type=checkbox]")

    def block_socket(socket):
        problems.append("blocked socket")
        socket.close()

    try:
        with browser.new_context(
            locale="zh-CN",
            viewport=desktop,
            service_workers="block",
            accept_downloads=False,
            reduced_motion="reduce",
            color_scheme="light",
        ) as context:
            page = context.new_page()
            page.set_default_timeout(15000)
            page.route("**/*", intercept)
            page.route_web_socket("**/*", block_socket)
            page.on("pageerror", lambda _: problems.append("page error"))
            stage = "synthetic first page"
            page.goto(admin + "/", wait_until="domcontentloaded")
            rows = page.locator(".profiles tbody tr")
            names = rows.locator(".profile-link")
            pager = page.locator(".pagination [aria-live]")
            count = page.locator(".organize-bar [role=status]")
            expect(names).to_have_text(titles[:50], timeout=15000)
            expect(pager).to_have_text("1 / 2")
            expect(box("结算流程")).to_be_disabled()
            for name in ("文档查阅", "首页巡检"):
                expect(box(name)).to_be_enabled()
                box(name).press("Space")
                expect(box(name)).to_be_checked()

            stage = "cross-page selection"
            button("下一页").click()
            expect(names).to_have_text(titles[50:])
            expect(pager).to_have_text("2 / 2")
            expect(count).to_contain_text("其他页已选 2")
            box("订单回归").press("Space")
            expect(count).to_contain_text("已选 3 / 100")
            review = button("只看已选")
            review.press("Enter")
            expect(review).to_have_attribute("aria-pressed", "true")
            expect(names).to_have_text(["文档查阅", "首页巡检", "订单回归"])
            expect(rows.locator("input:checked")).to_have_count(3)
            expect(pager).to_have_count(0)
            capture("selection.png")

            stage = "compact selection"
            for width in (320, 390):
                page.set_viewport_size({"width": width, "height": 844})
                expect(review).to_be_in_viewport()
                expect(button("取消选择")).to_be_in_viewport()
                page.wait_for_function("""() => ['html','.co-content','.organize-bar','.profiles']
                    .every(s => { const el = document.querySelector(s);
                    return el && el.scrollWidth <= el.clientWidth + 1; })""")
            capture("selection-mobile.png")

            stage = "deselect and restore page"
            box("文档查阅").press("Space")
            expect(names).to_have_text(["首页巡检", "订单回归"])
            expect(box("首页巡检")).to_be_focused()
            review.press("Space")
            expect(review).to_have_attribute("aria-pressed", "false")
            expect(names).to_have_text(titles[50:])
            expect(pager).to_have_text("2 / 2")
            expect(box("订单回归")).to_be_checked()
            expect(count).to_contain_text("其他页已选 1")
            button("上一页").click()
            expect(box("文档查阅")).not_to_be_checked()
            expect(box("首页巡检")).to_be_checked()
            button("取消选择").click()
            expect(review).to_have_count(0)
            expect(rows.locator("input:checked")).to_have_count(0)

            stage = "one-off address preview"
            page.set_viewport_size(desktop)
            button("首页巡检").click()
            dialog = page.get_by_role("dialog", name="环境详情", exact=True)
            once = dialog.locator(".start-once")
            once.locator("summary").click()
            once.get_by_text("指定网址", exact=True).click()
            address = once.locator("#start-once-url")
            launch = once.get_by_role("button", name="用此网址启动", exact=True)
            expect(launch).to_be_disabled()
            address.fill("https://example.test/once?part=1,2#section")
            expect(launch).to_be_enabled()
            expect(address).to_be_in_viewport()
            expect(launch).to_be_in_viewport()
            capture("once.png")

            stage = "exact tag references"
            once.locator("summary").click()
            expect(address).to_have_count(0)
            page.keyboard.press("Escape")
            dialog.wait_for(state="hidden")
            navigation = page.get_by_role("navigation", name="主导航", exact=True)
            navigation.get_by_role("button", name="分组管理", exact=True).click()
            button("标签管理").click()
            tags = page.get_by_role("dialog", name="标签管理", exact=True)
            entry = tags.locator(".tag-list li").filter(
                has=page.get_by_text(_TAG["tagName"], exact=True)
            )
            entry.get_by_role("button", name="查看关联的 5 个环境", exact=True).click()
            tags.wait_for(state="hidden")
            banner = page.locator(".tag-filter")
            expect(banner.locator("bdi")).to_have_text(_TAG["tagName"])
            expect(
                banner.get_by_role("button", name="清除标签筛选")
            ).to_be_in_viewport()
            expect(names).to_have_text(_LINKED)
            expect(box("结算流程")).to_be_disabled()
            expect(box(target["name"])).to_be_enabled()
            expect(rows.locator("input:checked")).to_have_count(0)
            expect(rows.last).to_be_in_viewport()
            capture("tag-filter.png")

            stage = "collapsed common settings"
            rows.filter(has=button(target["name"])).get_by_title("编辑环境").click()
            editor = page.get_by_role("dialog", name="编辑环境", exact=True)
            field = editor.locator("#env-name")
            expect(field).to_have_value(target["name"])
            save = editor.get_by_role("button", name="保存环境", exact=True)
            expect(save).to_be_enabled()
            editor.get_by_role("button", name="常用设置", exact=True).click()
            common = editor.locator(".common-fields")
            expect(common.locator("details:not([open])")).to_have_count(3)
            media = common.locator("details.more > summary")
            expect(media).to_have_text("媒体、提示与剪贴板")
            expect(media).to_be_in_viewport()
            hints = common.locator("summary .overview")
            expect(hints).to_have_text(
                ["缓存、历史与窗口尺寸", "硬件加速、省内存与磁盘缓存"]
            )
            expect(hints.last).to_be_in_viewport()
            capture("common.png")

            stage = "reject a synthetic duplicate username"
            editor.get_by_role("button", name="基础设置", exact=True).click()
            editor.get_by_role("button", name="替换账号", exact=True).click()
            username = editor.locator("#platform-user")
            username.fill(_USERNAME)
            check = editor.locator("#check-username")
            check.check()
            save.click()
            prompt = page.locator("dialog:modal")
            prompt.locator("#verify-account").fill(_MARKER)
            with page.expect_response(checked) as rejected:
                prompt.get_by_role("button", name="检查并保存", exact=True).click()
            if rejected.value.status != 409 or not duplicated:
                raise RuntimeError

            stage = "duplicate warning without verification prompt"
            prompt.wait_for(state="detached")
            warning = editor.locator("#editor-error")
            expect(warning).to_contain_text("已有相同的平台用户名，请核对。")
            expect(warning).to_be_in_viewport()
            expect(username).to_be_focused()
            expect(username).to_have_attribute("aria-describedby", "editor-error")
            expect(check).to_be_checked()
            expect(check).to_be_in_viewport()
            capture("duplicate.png")

            stage = "discard the synthetic replacement"
            editor.get_by_role("button", name="保留原账号", exact=True).click()
            expect(username).to_have_count(0)
            expect(warning).to_have_count(0)

            stage = "reject a synthetic edit"
            field.fill(_DRAFT)
            editor.locator("#wait").fill("5")
            with page.expect_response(admin + "/api/v1/environments/edit") as response:
                save.click()
            if response.value.status != 409 or not conflicted:
                raise RuntimeError
            expect(save).to_be_disabled()
            expect(field).to_have_value(_DRAFT)
            expect(names).to_have_text(
                [latest["name"] if name == target["name"] else name for name in _LINKED]
            )

            stage = "three-way change review"
            editor.get_by_role("button", name="核对更改", exact=True).click()
            review = page.get_by_role("dialog", name="核对更改", exact=True)
            table = review.get_by_role("table", name="核对更改", exact=True)
            expect(table.locator("thead th")).to_have_text(
                ["设置项", "原值", "草稿", "最新值"]
            )
            differences = [
                ["环境名称", target["name"], _DRAFT, latest["name"]],
                ["窗口尺寸", "1280 × 720", "1280 × 720", "1440 × 900"],
                ["占用时等待（秒）", "0", "5", "15"],
                ["省内存模式", "已关闭", "已关闭", "已开启"],
                ["磁盘缓存建议值", "64 MiB", "64 MiB", "128 MiB"],
            ]
            expect(table.locator("tbody tr")).to_have_count(len(differences))
            for index, values in enumerate(differences):
                row = table.locator("tbody tr").nth(index)
                expect(row.locator("th, td")).to_have_text(values)
            expect(table).to_be_in_viewport(ratio=0.99)
            expect(review.get_by_role("button", name="保留草稿")).to_be_visible()
            expect(review.get_by_role("button", name="重载最新设置")).to_be_enabled()
            capture("conflict.png")

        stage = "save verified screenshots"
        if problems:
            raise RuntimeError
        shots.mkdir(parents=True, exist_ok=True)
        if any(shots.iterdir()):
            raise FileExistsError
        for name, image in frames.items():
            with (shots / name).open("xb") as output:
                output.write(image)
    except Exception as exc:
        # Assertions can include page content. Report only our stage and line.
        trace = exc.__traceback__
        line = None
        while trace:
            if trace.tb_frame.f_code.co_filename == __file__:
                line = trace.tb_lineno
            trace = trace.tb_next
        raise SystemExit(
            f"Console review failed during {stage} ({type(exc).__name__}, console_review.py line {line})"
        ) from None
