# Python 与 HTTP API

[English](api.en.md) · **简体中文** · [用 SDK 连接已有实例](sdk.md)

本机使用 [Driver](../README.zh-CN.md)。共享驱动按[部署指南](deployment.md)启动，客户端将 `BB_KEYS` 中的一个密钥设为 `BB_API_KEY`。

```python
import asyncio
import os
from boringbrowser import Client

async def main():
    url = os.getenv("BB_API_URL", "http://127.0.0.1:8831")
    async with Client(url, os.environ["BB_API_KEY"]) as api:
        env = await api.create(name="Demo", mode="temporary")
        async with api.task(env["id"], wait_ms=5000) as task:
            await task.checkpoint()
            await task.page.set_content("<button>Save</button>")
            await task.checkpoint()
            await task.page.get_by_role("button", name="Save").click()
        await api.delete(env["id"])

asyncio.run(main())
```

用 `await api.cache_usage(env_id)` 估算缓存，`await api.clear_cache(env_id)` 清理。两者都可传多个已停止环境的 ID。

Linux 下，`await task.resources()` 或 `await api.resources(instance)` 测量约 0.5 秒，返回进程数 `processes`、总内存 `pssMiB`、单核百分比 `cpuPercent` 和采样时长 `sampleMs`。缺测返回 `null`。其他系统返回 `resources_unavailable`。

在 Python 任务中，用同一个客户端显式 `stop` 或 `finish` 成功后，退出任务不会再发结束请求。等任务退出后再关闭客户端。

## 直接 CDP

只发命令时用 `cdp_task`。客户端不启动 Playwright 子进程。需要定位器、事件订阅、自动等待或新建带代理的上下文时，用 `task`。

```python
async with api.cdp_task(env_id, wait_ms=5000) as link:
    await link.checkpoint()
    targets = await link.send("Target.getTargets")
    pages = [p["targetId"] for p in targets["targetInfos"] if p["type"] == "page"]
```

重连常驻实例用 `async with api.attach_cdp(await api.connect(env_id, instance_id=instance_id)) as link`。退出只断开本次连接。操作指定页面时，向 `Target.attachToTarget` 传 `targetId` 和 `flatten=True`，后续 `send` 传 `session_id`。

同一连接串行，忽略事件。默认 `timeout=30` 秒，包含排队。命令发出后取消或超时会断开连接，结果未知，不自动重试。用新票据重连并核对页面状态后再决定是否重试。

## 分组与标签

仅调用 HTTP 管理接口时，客户端不加载 Playwright。分组写入和标签管理需要全范围密钥。

```python
group = await api.create_group("Review", sort_num=-1)
tag = await api.create_tag("Ready", "#3366EF")
await api.edit(env_id, groupId=group["id"])
await api.update_tags(env_id, add=[tag["id"]])
```

通过 `groups()` 和 `tags()` 查询，`edit_group()` 和 `edit_tag()` 修改。删除前先移走环境或解除标签引用，再调用 `delete_group()` 或 `delete_tag()`。

## HTTP

API 默认地址为 `http://127.0.0.1:8831`。发送 JSON POST，带 `Content-Type: application/json` 和 `X-Api-Key`，无参数时传 `{}`。检查 HTTP 状态和 `success`，成功取 `data`，失败读 `code` 和 `msg`。

| 路径 | 参数与行为 |
| --- | --- |
| `/v1/health`、`/v1/groups` | 健康检查、授权分组 |
| `/v1/environments` | 可组合 `groupId`、`name` 和 `ids` 筛选。省略 `ids` 不限 ID，传 `[]` 返回空列表。仅接受有效 ID 字符串数组，按保存顺序返回匹配的授权环境，每个环境只返回一次 |
| `/v1/environments/create` | 新建环境，返回 `id` |
| `/v1/environments/detail`、`/v1/environments/edit` | 传 `id`。停止后可提交变更字段 |
| `/v1/environments/delete` | 永久删除已停止环境及其持久化目录 |
| `/v1/environments/cache-usage` | 参数同清理接口。返回环境数、目录数、文件数和逻辑字节数 `bytes`。`partial=true` 表示统计不完整 |
| `/v1/environments/clear-cache` | 传 `ids`（1–100 个已停止环境）。`includeExtensionCache` 可同时清理扩展安装包缓存。保留 Cookie、站点存储和扩展设置 |
| `/v1/instances` | 列出授权实例和 `instanceId` |
| `/v1/instances/resources` | 传 `id` 和 `instanceId`，按需采样 Linux 浏览器进程树 |
| `/v1/start` | 必传 `id`，可选 `mode`、`policy`、`proxy`、`preferences`、`browsing`、`wait_ms`、`ignore_urls`、`start_url`、`requireAttachment`、[桌面模式](desktop.md)的 `headed` |
| `/v1/connect` | 为运行中实例签发新连接票据 |
| `/v1/checkpoint` | 在安全位置确认人工接管请求 |
| `/v1/finish`、`/v1/stop` | 前者结束任务，常驻实例保留。后者关闭实例 |
| `/v1/stop-all` | 仅接受 `{}`，拒绝筛选字段。关闭授权组内的活动实例，含人工打开的窗口 |
| `/v1/cookies/get`、`/v1/cookies/set`、`/v1/cookies/clear` | 读取、设置、清空 Cookie。传 `context` 选择上下文，设置时附 `cookies` 数组 |
| `/v1/preview` | 随机选择一次视口，不写入环境 |

`/v1/start` 传 `ignore_urls: true` 仅本次打开空白页。驱动 0.3.10 起，可同时传 `start_url` 只打开一个不含登录凭据的 HTTP(S) 网址。跳过配置网址，不读取或替换上次标签页。清理和待导入 Cookie 仍生效。重连不接受这两个参数。

`/v1/instances/resources` 返回 `processes`、`pssMiB`、`cpuPercent` 和 `sampleMs`。单核满载为 100%。缺测返回 `null`，实例变更后需重新获取 ID。后台的批量测量与卷空间查询仅限管理员会话。

Cookie 接口仅接受 `/v1/instances` 列出的 `context`。CDP 创建的上下文直接调用 SDK 的 `context.cookies()`。

操作运行中实例时同时传 `id` 和 `instanceId`。在 60 秒内使用 `/v1/start` 或 `/v1/connect` 返回的完整 `data.ws`。每张票据仅可握手一次，重连前先断开已有连接。

CDP 默认端口为 8830。若需查询连接地址，将 `ws` 换成 `http`、`wss` 换成 `https`，保留票据路径并追加 `/json/version`。原生客户端用 GET 获取 `webSocketDebuggerUrl`，查询不消耗票据。勿向 CDP 发送 `X-Api-Key`，勿记录连接地址和凭据。

`/v1/start` 默认允许独立运行。两种 SDK 的 `client.task` 和 Python 的 `client.cdp_task` 自动传 `requireAttachment: true`。启动后 60 秒内没有成功连接 CDP，也没有确认人工接管时，驱动回收该实例。已接管的任务按[接管规则](#人工接管)处理。关闭远程客户端会取消本客户端的等待，已提交的操作不会自动重试。SDK 只返回已知错误码，其他错误码统一显示 `request_failed`。

从 0.3.6 起，SDK 和驱动配套使用时，自动清理会把启动响应的 `startId` 作为 `ifStartId` 随 `id`、`instanceId` 一起传回。其他连接已接手或人工已确认接管时，启动失败回滚不再关闭实例。手动关闭保持原行为。

## 配置

- `mode` 取 `temporary`、`persistent`、`resident`。保存环境默认按需持久化，匿名启动默认临时。
- `policy` 控制测试视口。`fixed` 使用已保存的 `size`（`[宽, 高]`，每边 320–4096 像素），`random` 每次启动重抽，`auto` 仅临时实例重抽，其余使用固定值。结果可能重复，重连不重抽。编辑器「随机窗口尺寸」只抽一次，并将草稿改为 `fixed`。
- `proxy.server` 接受带端口的 HTTP、HTTPS 或 SOCKS5 地址。认证时分别传入 `username` 和 `password`，两者须成对提供。编辑环境时传 `proxy: null` 可清除代理。启动默认继承环境代理，另传代理仅本次生效。
- 上下文默认继承本次代理。`await task.new_context(proxy=...)` 仅覆盖新上下文，认证失败不会回退。重连不能更换代理。管理 API 不返回保存的凭据。CDP 可完全控制浏览器，只授予可信程序。
- 新建或编辑时直接传 `locale`、`timezoneId`、`colorScheme`、`reducedMotion`。启动和新上下文用 `preferences` 覆盖选定字段。
- `wait_ms` 取 0 至 3600000 毫秒，继承 `startup.waitMs`，默认 0。环境占用和[两项容量限制](deployment.md)共用这段时间。设为 0 时，环境占用返回 409，实例总数或同时启动数已满分别返回 429 `instance_limit` 或 `startup_limit`。等待超时返回 408 `wait_timeout`。
- `platform` 为平台名称，`tags` 为标签 ID 数组。平台账号仅管理员可用。
- `startup` 支持 `waitMs`、`showHome`、`requireNetwork`、`restoreTabs`、`clearCookies`、`clearHistory`、`cache`（`keep`、`resources`、`all`）。恢复标签与清除历史互斥。
- `requireNetwork` 使用本次连接检测 [BB_PROXY_CHECK_URL](deployment.md)。配置无效返回 `proxy_check_unavailable`。检测未通过返回 `network_check_failed`。启动页返回 407 时报告 `proxy_check_failed`。两种情况均保留待导入 Cookie。
- `startupCookies` 接受 Cookie 对象数组，成功启动后清空。详情仅返回 `pendingCookieCount`。
- `browsing` 的开关为布尔值，图片阈值和磁盘缓存建议值为整数。保存时整组替换，启动时逐项覆盖。详见[编辑器](editor.md)。

| 浏览设置 | 键 |
| --- | --- |
| 加载与声音 | `blockImages`、`imageLimitKiB`、`blockMedia`、`limitAutoplay`、`muteAudio` |
| 权限与隐私 | `blockNotifications`、`blockClipboard`、`blockClipboardRead`、`blockCamera`、`blockLocation`、`blockMicrophone`、`doNotTrack` |
| 浏览器 | `disableGpu`、`memorySaver`、`diskCacheMiB`、`blockTranslation`、`blockPasswordPrompt` |

`browsing.diskCacheMiB` 向完整 Chromium 请求 1–2047 MiB 的[磁盘缓存](https://raw.githubusercontent.com/chromium/chromium/320e043c27115e490236803d38a3bac84239eff5/components/policy/resources/templates/policy_definitions/Miscellaneous/DiskCacheSize.yaml)，实际用量可超出。启动传 `0` 仅本次恢复浏览器默认值，实例信息会省略该字段。此设置不会切换内核，Headless Shell 可能忽略它。

`startup.windowSize` 指定桌面窗口初始外框，如 `[1280, 720]`。宽度 500–8192，高度 200–8192。省略时由系统决定。桌面主页面随窗口调整，无头主页面使用本次启动选定的测试视口。两种模式下，SDK 通过 `new_context()` 或 `newContext()` 另建的上下文都沿用该视口。

`blockImages=true` 时，`imageLimitKiB` 默认为 0，禁止加载所有图片。设为正整数时，按响应声明大小拦截。`limitAutoplay` 限制有声自动播放。`blockMedia` 拦截音视频请求。`blockClipboardRead` 禁止读取，`blockClipboard` 禁止读写。

```python
prefs = {"locale": "zh-CN", "timezoneId": "Asia/Shanghai", "colorScheme": "dark"}
async with api.task(env_id, preferences=prefs) as task:
    context = await task.new_context(preferences={"reducedMotion": "reduce"})
    await context.close()
```

## CDP 上下文

独立驱动和本地 Node 客户端使用 [Playwright 控制器副本](../boringbrowser/controller_source.py)，只接管自身创建的上下文。源文件校验不符时停止启动。嵌入式 Python 默认使用原版，对接外部 CDP 时指定 `Driver(external_cdp=True)`。

## 人工接管

管理员专用的 `/v1/console/start` 默认传 `id`，不发放 CDP 票据。「仅本次启动」还需传 `revision` 和 `ignore_urls: true`，可选 `start_url`。首次心跳确认收票后可接管。交还或超时后保留窗口，恢复只读。

程序启动的实例、曾建立 CDP 连接或调用过 `checkpoint()` 的实例需要脚本确认暂停。后台在收到接管票据后才用首次心跳请求暂停。未确认收票的申请最多保留 10 秒，脚本继续运行。

在可暂停的步骤前调用 `checkpoint()`。交还后重新读取页面。隐藏接管标签页会暂停截图和心跳。已确认接管的自动化任务若超过 `BB_RECONNECT_SECONDS`（默认 300 秒）未收到心跳，临时和持久化实例停止。常驻实例保留页面并更换 `instanceId`，重连前请查 `/v1/instances`。

接管后可用滚轮、触控板或单指滑动。将焦点移到画面上后，可用翻页键和方向键滚动。
