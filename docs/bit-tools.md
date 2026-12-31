# Local Excel and paste

[简体中文](#中文) · [Desktop setup](desktop.md) · [BitBrowser API](https://doc.bitbrowser.net/api-docs/browser-profiles)

Both calls default to off. Use Linux X11, `BB_DESKTOP=1` on the local driver and API, loopback only and no `BB_CDP_URL`. Send JSON POST to `http://127.0.0.1:8831` with a full-scope `X-Api-Key` (`"*"`). Group keys and console sessions are rejected.

Set only the grants you need on the driver. Replace the path, profile ID and final URL with authorized test targets. Never include secrets. Unset a grant and restart the driver after tasks finish to revoke it.

```sh
export BB_BIT_EXCEL_FILES='["/srv/qa/orders.xlsx"]'
export BB_BIT_PASTE_TARGETS='{"PROFILE_ID":["https://qa.example.test/form"]}'
```

| Route | JSON body | Successful `data` |
| --- | --- | --- |
| `/utils/readexcel` | `{"filepath":"/srv/qa/orders.xlsx"}` | First sheet as rows, e.g. `[["item","qty"],["A",2]]` |
| `/autopaste` | `{"browserId":"PROFILE_ID","url":"https://qa.example.test/form"}` | `true` if text insertion succeeded |

- Excel reads one explicitly listed regular file per call. No links, macros or formula execution. Blank cells and formulas without cached values become `null`. Numbers and booleans retain their types. Date serials, cached results and escape sequences such as `_x000A_` are returned as stored. The [official guide](https://help.bitbrowser.cn/api-documentation/browser-window-interface) leaves the output layout unspecified.
- Paste requires `/usr/bin/xprop`, a window manager reporting the active X11 window and PID, and one visible page in the only browser context. Use HTTPS or local loopback. The exact URL includes the query and fragment. Optional `instanceId` pins a specific launch.
- Focus an editable text, search, telephone, URL, email or textarea control in the top document. The page must already have clipboard read permission. The driver never grants permission or receives the text. **The target page can read inserted text.** Use test data only. One frame later the browser prepares plain text, rechecks the target and inserts once. No typing simulation. On timeout check the field before retrying.

## 中文

[比特官方说明](https://help.bitbrowser.cn/api-documentation/browser-window-interface) · [本机桌面设置](desktop.md)

两个接口默认关闭。Linux X11 下，驱动与 API 均设 `BB_DESKTOP=1`，只监听本机，不设 `BB_CDP_URL`。用全范围密钥（`"*"`）通过 `X-Api-Key` 向本机 8831 发送上表的 JSON POST。分组密钥和后台会话不能调用。

在驱动端按需设置上例两项授权。换成获准的文件、环境 ID 和最终网址，勿含凭据。撤销时移除相应变量，等任务结束后重启驱动。

- **表格**仅接受逐字匹配的常规 `.xlsx` 文件绝对路径，拒绝符号链接和硬链接。返回首个工作表的二维数组。空单元格和无缓存值的公式返回 `null`。保留数字、布尔值、日期序号、公式缓存值及 `_x000A_` 等转义原文。不运行宏或公式。官方未规定返回布局。
- **粘贴**需要 `/usr/bin/xprop`，窗口管理器须提供活动窗口和进程号。仅限前台有头实例，唯一上下文中只有一个页面。精确匹配 HTTPS 或本机回环网址，含查询和片段。可附 `instanceId` 锁定本次启动。
- 顶层页面须已有剪贴板读取权限，并聚焦在可见、可编辑的文本、搜索、电话、网址、邮箱或多行文本框。浏览器等待一帧、读取纯文本并复核目标，单次插入。驱动不授权、不接收文本。**目标页面可读到插入内容**，仅使用测试数据。超时先核对输入框再重试。

| Limit · 限制 | Value · 值 |
| --- | --- |
| Grants · 授权 | 64 files · 64 profiles × 64 URLs |
| XLSX · 文件 | 2 MiB · 512 ZIP entries · 16 MiB expanded · 4 MiB per XML part |
| Worksheet · 工作表 | 5,000 rows · 256 columns · 50,000 cells · 1 MiB JSON |
| Text · 文本 | 1–16,384 UTF-16 units |
| Paste · 粘贴 | 2 s in the page · 页面内限时 2 秒 |
| Concurrency · 并发 | 1 read + 1 paste per driver · 每个驱动各 1 个 |
