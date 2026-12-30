# 比特浏览器本地 API 兼容清单

用于迁移授权的标准网页兼容性测试。以比特浏览器 7.2.1 客户端为首轮参考，按官方帮助中心四个页面中明确写出的 POST 路径去重，共 51 条。另列旧版及调用方用到的 2 条路径。文档中的 `/undefined` 缺少可核实的路径，单独搁置。

本表通过静态核对 [路由](../boringbrowser/api.py)、[HTTP 与 CDP 服务](../boringbrowser/server.py) 和 [Cookie 操作](../boringbrowser/control.py) 得出。**基础实现**表示具备主要操作，**部分**表示已知输入、输出或行为差异，**未支持**表示无法完成文档规定的操作。尚未用两套服务逐项对照回包，任何一项都不代表完整兼容。

## 接入约定

- 独立 HTTP API 默认在本机 8831 端口接收 POST。请求头带 `X-Api-Key` 和 `Content-Type: application/json`，无参数时发送 `{}`。Web 后台使用 8832 端口。
- 同时检查 HTTP 状态和响应体。成功时读取 `success` 与 `data`，业务错误可能返回 HTTP 200 和 `success: false`，另附 `code` 和 `msg`。缺少或错用密钥会被拒绝。未知路由和不支持的字段处理方式可能不同。
- 密钥的分组范围同时限制窗口列表、连接、进程、端口和批量操作。只对合成数据执行关闭、删除及清理测试。日志中不要记录密钥、连接票据、Cookie 或代理凭据。
- 窗口 ID 对应保存的环境，`instanceId` 对应本次启动。运行中的环境拒绝修改和删除。分页从 0 开始，默认 10 条，单页最多 100 条。

## 窗口和辅助功能 · 35 条

[官方窗口接口](https://help.bitbrowser.cn/api-documentation/browser-window-interface)

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/health` | 基础实现 | 需要鉴权，成功时额外返回 `data.ok`。 |
| `/browser/add` | 部分 | 创建本地环境。支持名称、分组、备注、网址及基本代理。非空 `browserFingerPrint` 会报错，不保存平台账号密码。 |
| `/browser/modify` | 部分 | 按 `id` 修改支持的配置字段。未知字段可能被忽略，需读回核实。 |
| `/browser/update/partial` | 部分 | 按 `ids` 批量修改受支持字段，先检查全部目标的权限和占用状态。 |
| `/browser/open` | 部分 | 返回 `data.ws` 与进程信息，未提供 `http`、ChromeDriver 路径或完整版本信息。支持 `ignoreDefaultUrls`，将 `--incognito` 映射为临时实例。未实现任意启动参数、`queue` 或 `newPageUrl`。已占用时返回错误。 |
| `/browser/close` | 基础实现 | 按环境 ID 关闭，已停止时重复调用仍成功。可附加 `instanceId` 校验目标。 |
| `/browser/closing/reset` | 部分 | 检查关闭状态，实际仍在关闭时返回错误，不强制改写运行状态。 |
| `/browser/delete` | 基础实现 | 永久删除已停止的环境及其本地配置目录。 |
| `/browser/detail` | 部分 | 返回本地环境与实例信息，代理只展示地址和认证标志。 |
| `/browser/list` | 部分 | 支持分页、分组、名称和 ID 过滤。序号范围、排序、归属和是否打开等过滤项未完全覆盖。 |
| `/windowbounds` | 未支持 | 桌面窗口尺寸和排列。 |
| `/windowbounds/flexable` | 未支持 | 桌面窗口自适应排列。保留官方路径拼写。 |
| `/browser/group/update` | 基础实现 | 按 `browserIds` 移动到 `groupId`，源和目标分组都需授权。 |
| `/browser/proxy/update` | 部分 | 支持直连和 HTTP、HTTPS、SOCKS5 主机、端口与账号密码。未实现第三方代理平台提取和 IP 查询渠道配置。 |
| `/browser/remark/update` | 基础实现 | 按 `browserIds` 批量保存 `remark`。 |
| `/browser/close/byseqs` | 基础实现 | 接收整数数组 `seqs`，仅关闭授权范围内匹配的可见实例。 |
| `/browser/close/all` | 部分 | 仅关闭密钥获准管理的可见实例，包含该范围内由其他入口打开的窗口。返回关闭数量。 |
| `/browser/pids` | 基础实现 | 返回所选可见窗口 ID 到浏览器进程号的映射。 |
| `/browser/pids/all` | 部分 | 返回驱动登记的可见进程，未单独探测系统进程存活性。 |
| `/browser/pids/alive` | 部分 | 依据驱动状态按 `ids` 筛选，未独立探测进程。 |
| `/browser/delete/ids` | 部分 | 删除已停止的本地环境，不涉及云端。迁移时按官方每批最多 100 条调用。 |
| `/cache/clear` | 未支持 | 清理窗口全部缓存。 |
| `/cache/clear/exceptExtensions` | 未支持 | 清理缓存并保留扩展数据。 |
| `/browser/ports` | 部分 | 返回整数形式的共享 CDP 接入端口。每个实例的授权路径不同，仅凭端口无法连接。 |
| `/checkagent` | 未支持 | 代理连通性检测。 |
| `/browser/fingerprint/random` | 部分 | 仅返回标准测试视口的 `size` 预览，不生成完整指纹对象，也不写回窗口配置。 |
| `/browser/cookies/set` | 部分 | 对运行中的指定上下文写入标准 Cookie 数组，需要名称、值，以及网址或域名和路径。 |
| `/browser/cookies/clear` | 部分 | 仅清理运行中窗口的目标上下文，未实现离线清理、云端同步或 `saveSynced`。 |
| `/browser/cookies/get` | 部分 | 返回运行中上下文的 Playwright Cookie 数组，附加字段可能不同。 |
| `/browser/cookies/format` | 未支持 | 不转换 Cookie 字符串或非标准输入。 |
| `/alldisplays` | 未支持 | 桌面显示器枚举。 |
| `/rpa/run` | 未支持 | 执行比特 RPA 任务。 |
| `/rpa/stop` | 未支持 | 停止比特 RPA 任务。 |
| `/autopaste` | 未支持 | 访问系统剪贴板并粘贴。 |
| `/utils/readexcel` | 未支持 | 根据客户端路径读取主机上的表格文件。 |

可见实例不包含正在启动或停止的窗口。CDP 连接票据限用一次，签发后 60 秒内有效。重新连接已有实例时使用自研接口 `POST /v1/connect` 取得新地址。不要把一次性地址持久化为节点配置。

## 分组 · 5 条

[官方分组接口](https://help.bitbrowser.cn/api-documentation/browser-group-interface)。分组写入要求全范围密钥。

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/group/list` | 部分 | 按密钥范围分页，未实现 `all` 开关的额外语义。 |
| `/group/add` | 部分 | 通过 `groupName` 创建并返回 ID，未保存 `sortNum`。 |
| `/group/edit` | 部分 | 支持按 ID 重命名，未实现分组排序。 |
| `/group/delete` | 基础实现 | 只能删除空的非默认分组。 |
| `/group/detail` | 部分 | 返回 `id` 和 `groupName`。 |

## 窗口标签 · 5 条

[官方标签接口](https://help.bitbrowser.cn/api-documentation/browser-window-tags)。标签操作要求全范围密钥。

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/browserTag/list` | 基础实现 | 返回本地标签数组。 |
| `/browserTag/create` | 基础实现 | 支持名称和六位十六进制颜色，标签上限 20 个。 |
| `/browserTag/update` | 基础实现 | 按 ID 更新标签名称或颜色。 |
| `/browserTag/delete` | 部分 | 仅支持未关联标签的单个 `id`，官方示例的批量 `ids` 需转换。 |
| `/browserTag/updateRelation` | 基础实现 | 按 `browserId` 添加和移除标签，单个环境最多关联 3 个标签。 |

## 本地库 · 6 条

[官方本地库接口](https://help.bitbrowser.cn/api-documentation/local-db-data-interface)。本地库操作要求全范围密钥，记录独立于窗口。

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/extralog/list` | 部分 | 当前分页使用 `pageSize`。官方 `page_size`、搜索和排序未适配。 |
| `/extralog/add` | 部分 | 保存键、名称、值、类型与描述等字段，未映射 `log_remark` 和 `log_extra_info`。 |
| `/extralog/update` | 部分 | 按记录 ID 修改已支持字段。 |
| `/extralog/delete` | 基础实现 | 按记录 ID 删除单条本地记录。 |
| `/extralog/detail` | 部分 | 按记录 ID 返回已存字段，未补充平台用户信息。 |
| `/extralog/clear` | 基础实现 | 清空本地库全部记录，无法撤销。 |

## 旧版与调用方扩展 · 2 条

[旧版窗口接口](https://doc.bitbrowser.net/zh/api-jie-kou-wen-dang/liu-lan-qi-jie-kou)与[官方更新日志](https://doc.bitbrowser.cn/updatelog)用于核对版本变化。

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/browser/update` | 部分 | 兼容旧版合并入口。有 ID 时修改，未提供 ID 时创建。字段限制同新增及修改接口。 |
| `/browser/opened/ids` | 基础实现 | 调用方扩展，返回授权范围内可见的窗口 ID 数组。未计入当前四页官方路径。 |

## 回归检查

[驱动测试](../tests/test_driver.py)覆盖一部分查询、打开、CDP 连接、HTTP 服务重启和分组隔离行为。新增兼容项时，用独立测试环境记录请求字段、响应类型、实际影响范围与异常结果。若依赖未实现字段，先暂停该调用的迁移，保留原有配置以便回退。
