# TypeScript SDK

在仓库根目录安装 Python 包和测试用 Chromium 后，执行以下命令。示例代码从 `sdk/node` 目录运行。

```sh
npm --prefix sdk/node ci
npm --prefix sdk/node run build
PYTHON="$PWD/.venv/bin/python" node sdk/node/test.mjs
```

## 本机运行

本地客户端通过标准输入输出管理自己的 Python 驱动，无需部署 HTTP API 或管理后台。每个活跃驱动使用独立的数据目录。若使用虚拟环境，先激活环境或指定 `PYTHON`。

```js
import { Client } from "./dist/index.js";

const client = Client.local({ python: process.env.PYTHON, data: "./var/test" });
try {
  const { id } = await client.create({ name: "本地测试", mode: "temporary" });
  const task = await client.launch(id, { policy: "fixed", waitMs: 5000 });
  try {
    await task.page.setContent("<h1>Local test</h1>");
    console.log(await task.page.textContent("h1"));
  } finally {
    await task.finish();
  }
} finally {
  await client.close();
}
```

`policy: "auto"` 会按生命周期选择策略。临时实例默认每次启动选择测试视口，按需持久化和常驻实例默认固定。`policy: "fixed"` 仅覆盖本次运行。结束本地客户端会一并关闭它管理的浏览器。

## 通过独立 HTTP API 连接

准备已授权的环境 ID。以下示例在常驻任务完成后断开，随后使用新的连接票据回到原页面。只在需要正式终止该实例时调用 `stop()`。

```js
import { Client } from "./dist/index.js";

const client = Client.remote(process.env.BB_API_URL, process.env.BB_API_KEY);
try {
  const session = await client.launch(process.env.BB_ENV_ID, {
    mode: "resident",
  });
  await session.checkpoint();
  await session.page.setContent("<p>Ready</p>");
  await session.finish();
  const again = await client.connect(session.info.id);
  try {
    console.log(await again.page.textContent("p"));
  } finally {
    await again.stop();
  }
} finally {
  await client.close();
}
```

- `finish()` 按生命周期结束任务，`disconnect()` 仅释放 CDP 连接。重复 `stop()` 对已停止的实例无副作用。如果环境已被新实例占用，旧句柄会报告 `instance_changed`。
- 连接票据仅可使用一次。成功连接后 `session.info.ws` 为短期票据的空占位符。直接调用底层 `call()` 可能返回原始票据，避免记录完整响应。
- `Client.local({timeoutMs})` 和 `Client.remote(url, key, {timeoutMs})` 的普通管理请求默认超时为 300 秒。启动请求另计 `waitMs`，协作暂停等待驱动交还。超时后请先查询实例状态，客户端不会自动重放请求。
