# 程序接入

本机单个程序可直接使用 `Driver`。多个程序共享同一台驱动时，先按[部署说明](deployment.md)启动独立的驱动与 HTTP API，使用 Python `Client`、[TypeScript 客户端](../sdk/node/README.md) 或直接请求端点。管理后台可单独停用。

## 本机环境与代理

```python
import asyncio
import os
from boringbrowser import Driver

async def main():
    proxy = {
        "server": os.environ["TEST_PROXY_URL"],
        "username": os.environ["TEST_PROXY_USER"],
        "password": os.environ["TEST_PROXY_PASSWORD"],
    }
    async with Driver(root="./var/local") as driver:
        env_id = driver.configure(name="桌面回归", mode="persistent",
                                  policy="fixed", size=[1440, 900])
        async with await driver.launch(env_id, proxy=proxy, wait_ms=5000) as session:
            await session.page.set_content("<p>测试中</p>")
            context = await session.new_context()
            try:
                page = await context.new_page()
                await page.set_content("<p>独立上下文</p>")
            finally:
                await context.close()

asyncio.run(main())
```

将 `proxy` 传给 `configure` 可保存环境默认值，传给 `launch` 则只覆盖本次启动。给 `new_context(proxy=...)` 传入另一份配置可为该上下文单独指定代理。地址采用 `http://host:port` 或 `socks5://host:port` 格式，认证信息分字段传入。不需要认证时省略用户名和密码。代理回环适配器与其所在上下文或实例一起关闭。每个驱动独占一个数据目录。

## 远程实例与人工接管

客户端从调用方环境变量读取一个已有 API Key，默认访问本机 8831。示例创建一个临时测试环境，任务完成后删除配置。若需保留环境，保存首次创建的 ID，后续直接使用该 ID。

```python
import asyncio
import os
from boringbrowser import Client

async def main():
    url = os.getenv("BB_API_URL", "http://127.0.0.1:8831")
    async with Client(url, os.environ["BB_API_KEY"]) as api:
        env = await api.create(name="页面回归", mode="temporary")
        async with api.task(env["id"], wait_ms=5000) as task:
            await task.page.set_content("<button>保存</button>")
            await task.checkpoint()
            await task.page.get_by_role("button", name="保存").click()
        await api.delete(env["id"])

asyncio.run(main())
```

`checkpoint()` 是脚本可以安全停下的位置。管理员申请接管时，下一次检查会暂挂脚本，后台确认暂停后才允许人工点击和输入。归还控制后检查返回，脚本应重新读取页面状态。断线默认留出 300 秒重新连接。仅使用裸 CDP 且未调用检查接口的脚本无法自动确认接管。API 服务离线时原有 CDP 连接继续可用，新的管理请求和检查点需要 API 恢复。

常驻模式下，退出 `api.task` 后浏览器仍在。使用 `async with api.attach(await api.connect(env_id)) as task` 接回原页面。若希望终止该实例，调用 `await api.stop(task.info)`。同一实例同时只允许一条通过驱动中继的 CDP 控制连接。

## HTTP 与 CDP

请求使用 JSON POST，带 `X-Api-Key` 和 `Content-Type: application/json`，无参数时发送 `{}`。检查 HTTP 状态和 `success`。成功从 `data` 取值，失败读取 `code`、`msg`。前缀为 `/v1` 的接口为项目自有 API。比特浏览器接口另见[兼容清单](bitbrowser-api-compatibility.md)。

| 路径 | 调用要点 |
| --- | --- |
| `/v1/health`、`/v1/groups` | 服务健康检查，列出有权限的分组 |
| `/v1/environments` | 可传 `groupId`、`name` 或 `ids` 筛选 |
| `/v1/environments/create` | 传入环境配置。返回 `id`，后续用它指定环境 |
| `/v1/environments/detail`、`/v1/environments/edit` | 传 `id`，编辑时附加变化字段。代理密码不回显 |
| `/v1/environments/delete` | 删除已停止环境及其持久化目录，无法撤销 |
| `/v1/instances` | 返回授权范围内实例的 `id`、`instanceId`、`pid`、状态及视口等信息 |
| `/v1/start` | 必传 `id`，可选 `mode`、`policy`、`proxy`、`wait_ms`、`ignore_urls`。成功返回实例信息和 `ws` |
| `/v1/connect` | 为已运行实例取得新票据。可传 `instanceId` 防止连到后续任务 |
| `/v1/checkpoint` | 传 `id` 和 `instanceId`，安全点暂停或返回当前状态 |
| `/v1/finish`、`/v1/stop` | 建议始终同时传 `id`、`instanceId`。前者按生命周期结束任务，后者关闭指定实例 |
| `/v1/stop-all` | 关闭当前 Key 授权组内的活动实例，包含后台人工打开的实例 |
| `/v1/cookies/get`、`/v1/cookies/set`、`/v1/cookies/clear` | 操作运行中实例，指定 `id`、`instanceId`。默认上下文为 `default`。设置时传 `cookies` 数组 |
| `/v1/preview` | 抽取一个标准测试视口，返回 `size`，不写入环境 |

保存的配置包括 `name`、`groupId`、`remark`、`urls`、`mode`、`policy`、`size`、`proxy` 和 `tags`。默认分组是 `default`。模式取 `temporary`、`persistent`、`resident`。策略取 `auto`、`fixed`、`random`。视口格式为 `[宽度, 高度]`，每边 320 至 4096 像素。默认新建配置为按需持久化，Python 省略环境 ID 的直接启动为临时模式。

收到 `ws` 后在 60 秒内用 Playwright 的 `connect_over_cdp` 或 `connectOverCDP` 连接。不要输出整个响应。票据只使用一次，重连需要重新取得。持有连接即拥有该实例页面操作权限。

| 错误 | 处理 |
| --- | --- |
| `environment_busy` | 默认立即返回。另一次启动可指定 0 到 3600000 的 `wait_ms` |
| `wait_timeout` | 到期仍被占用。先查实例状态，避免重复启动 |
| `environment_changed`、`instance_changed` | 等待期间配置变更或旧任务已结束。重新确认目标 |
| `task_ended` | 接管等待到期或实例结束，停止当前脚本 |
| `driver_unavailable` | 恢复驱动连接后核对状态再操作，避免重放已完成的请求 |
