# 借用运行中的浏览器

[English](sdk.en.md) · **简体中文**

SDK 和[共享驱动](deployment.md)请使用相同版本。设置 `BB_API_KEY`，服务地址 `BB_API_URL` 默认是 `http://127.0.0.1:8831`。无需 Web 后台。

查询环境时，省略 `ids` 返回所有匹配项。`client.environments(ids=[])` 和 `client.environments({ ids: [] })` 均返回空列表。Node.js 传入 `ids: undefined` 会报错。

仅本次启动打开指定网址时，Python 传 `ignore_urls=True, start_url="https://example.test/"`，Node.js 传 `{ ignoreUrls: true, startUrl: "https://example.test/" }`，重连时不可传。

先不带参数运行脚本。每行显示环境 `id` 和本次启动的 `instanceId`。从同一行复制两项，分别填入下方命令的 `ID` 和 `INSTANCE_ID`。

| 操作 | 效果 |
| --- | --- |
| `pages` | 用 Playwright 统计默认上下文的页面数，退出只断开连接 |
| `cdp` | Python 直接统计 CDP 页面目标，范围可能包含其他上下文 |
| `finish` | 结束任务，临时和持久化实例停止，常驻实例保留 |
| `stop` | 关闭指定实例，含常驻实例 |

两套 SDK 的 `finish` 和 `stop` 都只传两个 ID，无需连接 CDP。常驻实例在 `finish` 后仍占用环境，重启前请先调用 `stop`。

正常交还保留 `instanceId`。重启实例或常驻自动化任务[接管超时](api.md#人工接管)会更换 ID。遇到 `instance_changed` 时重新查询列表，确认目标后再重连、结束任务或关闭实例。

## Python

保存为 `active.py`。运行 `python active.py` 查看列表，再运行 `python active.py pages ID INSTANCE_ID`。将 `pages` 换成 `cdp` 可免去客户端 Playwright 进程。

```python
import asyncio
import os
import sys

from boringbrowser import Client


async def main():
    url = os.getenv("BB_API_URL", "http://127.0.0.1:8831")
    async with Client(url, os.environ["BB_API_KEY"]) as api:
        if len(sys.argv) == 1:
            for row in await api.instances():
                print(row["id"], row["instanceId"])
            return

        if len(sys.argv) != 4 or not all(sys.argv[1:]):
            raise SystemExit("Pass an action, id and instanceId")
        action, env, instance = sys.argv[1:]
        ref = {"id": env, "instanceId": instance}
        if action == "pages":
            async with api.connection(env, instance_id=instance) as session:
                await session.checkpoint()
                print(len(session.context.pages))
        elif action == "cdp":
            async with api.cdp_connection(env, instance_id=instance) as link:
                await link.checkpoint()
                result = await link.send("Target.getTargets")
                print(sum(t["type"] == "page" for t in result["targetInfos"]))
        elif action == "finish":
            await api.finish(ref)
        elif action == "stop":
            await api.stop(ref)
        else:
            raise SystemExit("Use pages, cdp, finish or stop")


asyncio.run(main())
```

在 `task` 或 `cdp_task` 中，同一客户端成功对同一实例执行 `stop` 或 `finish` 后，退出时不会再次发送 `finish`。

## Node.js

[构建 SDK](../sdk/node/README.md) 后，将脚本保存为 `sdk/node/active.mjs`。在该目录运行 `node active.mjs` 查看列表，再运行 `node active.mjs pages ID INSTANCE_ID`。

```js
import { Client } from "./dist/index.js";

const key = process.env.BB_API_KEY;
if (!key) throw new Error("Set BB_API_KEY");
const client = Client.remote(
  process.env.BB_API_URL ?? "http://127.0.0.1:8831",
  key,
);
const [action, id, instanceId] = process.argv.slice(2);
try {
  if (action === undefined) {
    for (const row of await client.instances()) {
      console.log(row.id, row.instanceId);
    }
  } else if (process.argv.length !== 5 || !id || !instanceId) {
    throw new Error("Pass an action, id and instanceId");
  } else if (action === "finish" || action === "stop") {
    await client[action]({ id, instanceId });
  } else if (action === "pages") {
    await client.withConnection(
      id,
      async (session) => {
        await session.checkpoint();
        console.log(session.context.pages().length);
      },
      { instanceId },
    );
  } else {
    throw new Error("Use pages, finish or stop");
  }
} finally {
  await client.close();
}
```

每个实例同时只允许一个 CDP 连接。先断开原连接，再借用。退出借用或任务后再关闭客户端。

在 `client.task` 回调里，同一客户端对原实例成功执行 `session.stop()`、`session.finish()`、`client.stop(row)` 或 `client.finish(row)` 后，退出时不会重复结束任务。

参见[启动与自动清理](api.md#http)。

## 本地 RPA 任务

先在驱动[注册任务](bit-rpa.md#中文)。以下方法都返回 `RpaReceipt`。启动回执表示页面已就绪，最终结果看 `state` 和 `error`。

| 操作 | Python | Node.js |
| --- | --- | --- |
| 启动 | `run = await api.run_rpa("smoke")` | `const run = await client.runRpa("smoke")` |
| 查询 | `await api.rpa_status("smoke")` | `await client.rpaStatus("smoke")` |
| 仅停止本次运行 | `if run["runId"]: await api.stop_rpa("smoke", if_run_id=run["runId"])` | `if (run.runId) await client.stopRpa("smoke", { ifRunId: run.runId })` |

查询返回当前或最近一次运行，首次启动前 `runId` 为 `null`。停止时传入启动回执的非空 `runId`。如果任务已重新启动，接口返回 `instance_changed`。省略条件会停止当前运行。启动请求超时或取消后先查询状态，SDK 不会自动重试或停止任务。
