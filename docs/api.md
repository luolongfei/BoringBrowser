# Python 与 HTTP API

[English](api.en.md) · **简体中文**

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
            await task.page.set_content("<button>Save</button>")
            await task.checkpoint()
            await task.page.get_by_role("button", name="Save").click()
        await api.delete(env["id"])

asyncio.run(main())
```

清理已停止环境的缓存用 `await api.clear_cache(env_id)`。

## HTTP

发送 JSON POST，带 `Content-Type: application/json` 和 `X-Api-Key`，无参数时传 `{}`。检查 HTTP 状态和 `success`，成功取 `data`，失败读 `code` 和 `msg`。

| 路径 | 参数与行为 |
| --- | --- |
| `/v1/health`、`/v1/groups` | 健康检查、授权分组 |
| `/v1/environments` | 按 `groupId`、`name` 或 `ids` 筛选 |
| `/v1/environments/create` | 新建环境，返回 `id` |
| `/v1/environments/detail`、`/v1/environments/edit` | 传 `id`。停止后可提交变更字段 |
| `/v1/environments/delete` | 永久删除已停止环境及其持久化目录 |
| `/v1/environments/clear-cache` | 传 `ids`（1–100 个已停止环境）。`includeExtensionCache` 可同时清理扩展安装包缓存。保留 Cookie、站点存储和扩展设置 |
| `/v1/instances` | 列出授权实例和 `instanceId` |
| `/v1/start` | 必传 `id`，可选 `mode`、`policy`、`proxy`、`preferences`、`wait_ms`、`ignore_urls` |
| `/v1/connect` | 为运行中实例签发新连接票据 |
| `/v1/checkpoint` | 在安全位置确认人工接管请求 |
| `/v1/finish`、`/v1/stop` | 前者结束任务，常驻实例保留。后者关闭实例 |
| `/v1/stop-all` | 关闭授权组内的活动实例，含人工打开的窗口 |
| `/v1/cookies/get`、`/v1/cookies/set`、`/v1/cookies/clear` | 读取、设置、清空 Cookie。传 `context` 选择上下文，设置时附 `cookies` 数组 |
| `/v1/preview` | 随机选择一次视口，不写入环境 |

Cookie 接口仅接受 `/v1/instances` 列出的 `context`。CDP 创建的上下文直接调用 SDK 的 `context.cookies()`。

操作运行中的任务时同时传 `id` 和 `instanceId`，防止误操作新实例。`data.ws` 仅可用一次，60 秒内连接。重连前先断开已有连接。禁止记录连接地址和凭据。

## 配置

- `mode` 取 `temporary`、`persistent`、`resident`。保存环境默认按需持久化，匿名启动默认临时。
- `policy` 取 `fixed`、`random`、`auto`。自动策略仅在临时实例启动时重新抽取测试视口。`size` 为 `[宽, 高]`，每边 320–4096 像素。
- `proxy` 接受 `server`（带端口的 HTTP 或 SOCKS5 地址），可附 `username` 和 `password`。启动参数仅本次生效。上下文单独使用 `task.new_context(proxy=...)`。
- 新建或编辑时直接传 `locale`、`timezoneId`、`colorScheme`、`reducedMotion`。启动和新上下文用 `preferences` 覆盖选定字段。
- `wait_ms` 默认 0，环境占用时可等待最多 3600000 毫秒。超时先查实例状态再重试。

```python
prefs = {"locale": "zh-CN", "timezoneId": "Asia/Shanghai", "colorScheme": "dark"}
async with api.task(env_id, preferences=prefs) as task:
    context = await task.new_context(preferences={"reducedMotion": "reduce"})
    await context.close()
```

## 人工接管

在可暂停的步骤前调用 `checkpoint()`。交还后重新读取页面。已确认接管的任务断线 300 秒后结束，仅常驻实例保留页面，可用 `connect` 接回。

脚本确认暂停后，可用滚轮、触控板、翻页键和方向键滚动。
