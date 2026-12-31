# Local RPA tasks

[简体中文](#中文) · [BitBrowser API](https://help.bitbrowser.cn/api-documentation/browser-window-interface)

Register tasks on the driver and call them by ID. BitBrowser's task files and cloud scheduler are not imported.

1. Create a dedicated test profile. Use its ID in `browserId`.
2. Set `BB_RPA_TASKS` in the driver's environment or the Compose `.env` file. Use your own authorized page and its exact final HTTP(S) URL. Keep credentials out of this configuration.
3. Start the driver. It reads the registry on the first RPA request. Restart the driver after tasks finish to change it. Unset the variable to disable all tasks.

```dotenv
BB_RPA_TASKS='{"smoke":{"browserId":"PROFILE_ID","url":"https://qa.example.test/","steps":[{"waitFor":"ready"},{"click":"details"},{"waitFor":"done"},{"assertTitle":"Done"}]}}'
```

Use `POST`, `Content-Type: application/json`, a group-authorized `X-Api-Key` and body `{"id":"smoke"}` for each call.

| Route | Result |
| --- | --- |
| `/rpa/run` | Opens the registered URL. Acknowledges startup at DOM ready. Check status for the final outcome. |
| `/rpa/stop` | Cancels this run and waits for cleanup. Repeated calls return its last state until a new run starts. |
| `/v1/rpa/status` | BoringBrowser extension. Returns the current or last state without stopping the task. |

`data` contains `id`, `browserId`, `runId`, `state`, and when available `instanceId` and a safe `error` code. States are `idle`, `starting`, `running`, `stopping`, `completed`, `stopped` and `failed`. The driver keeps the latest receipt per task across HTTP API restarts and clears it on shutdown.

For safe retries, send `{"id":"smoke","ifRunId":"<runId>"}` to `/rpa/stop`. Use `data.runId` from run or status. Each run gets a new 32-character lowercase hex ID before launch. `idle` has `runId: null`. A mismatch returns `instance_changed` and leaves the current run intact. Omitting `ifRunId` targets the latest run.

- Up to 64 tasks in 64 KiB, 1–32 steps each. `waitFor` waits for a visible element. `click` targets one element. Both use a literal `data-testid`. IDs match `[A-Za-z0-9_-]{1,64}`. `assertTitle` compares the exact title (≤256 characters). `waitMs` accepts 1–30,000 integer milliseconds. No scripts or selector expressions.
- Startup allows 120 seconds. Each step allows 31 seconds, excluding operator checkpoints. Keep steps on the same URL. A redirect can load before the next URL check. A changed URL stops further steps.
- Existing instances are busy. The job overrides saved URLs for this launch only. Normal startup cleanup and Cookie import apply. Temporary and persistent instances close when the task ends. Resident instances stay open after startup. Close them separately before rerunning. Unclaimed resident instances are reclaimed on startup failure.

## 中文

沿用比特的任务 ID 调用方式。任务在本地驱动注册，不导入比特私有任务或云端计划。

1. 创建专用测试环境，将上例的 `PROFILE_ID` 换成环境 ID。填写获准测试的 HTTP(S) 页面完整地址和步骤，配置中勿放凭据。
2. 在驱动环境或 Compose 的 `.env` 设置 `BB_RPA_TASKS`。首次调用时加载。修改后等任务结束再重启驱动，移除变量可停用。
3. 三个接口均以 POST 发送 JSON `{"id":"smoke"}`，附带有权访问该环境分组的 `X-Api-Key`。

`/rpa/run` 在页面 DOM 就绪时返回启动回执。用自有接口 `/v1/rpa/status` 查询结果。`/rpa/stop` 等待取消和清理完成。重启 HTTP API 保留任务和每个任务的最近一次回执，关闭驱动后清除。

重试停止时，建议发送 `{"id":"smoke","ifRunId":"<runId>"}`。用启动或查询结果中的 `data.runId` 替换占位符。每轮启动前生成 32 位小写十六进制 ID，未启动时为 `null`。重复停止同一轮返回其最终状态。标识不匹配返回 `instance_changed`，不影响新一轮。只传 `id` 则始终指向最近一轮。

- `data.state` 依次可能为未启动、启动中、运行中、停止中、已完成、已停止、失败，对应上文七个状态。失败仅返回安全错误码。
- 配置最多 64 KiB、64 个任务，每任务 1–32 步。`waitFor` 等待元素可见，`click` 点击单个元素，均使用字面量 `data-testid`。ID 仅含 1–64 个英文字母、数字、下划线或短横线。`assertTitle` 精确比较标题（最多 256 字符），`waitMs` 等待 1–30,000 整数毫秒。不能提交脚本或选择器。
- 启动上限 120 秒，每步 31 秒。步骤之间可确认人工接管，暂停时间另计。页面跳转可能早于地址复查，若地址变化则停止后续步骤。
- 环境已占用时直接报错。启动网址仅本次覆盖，仍按配置清理及导入 Cookie。任务结束后关闭临时和持久化实例。常驻实例启动成功后保留，再次执行前需单独关闭。启动失败时回收尚未被接管的常驻实例。
