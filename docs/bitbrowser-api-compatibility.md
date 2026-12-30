# 比特浏览器本地 API 兼容清单

参考比特浏览器 7.2.1。官方 4 页共 51 条 POST 路径，另列 2 条旧版或调用方扩展。**基础实现**覆盖主要操作，**部分**存在已知差异，**未支持**暂不可用。未与比特客户端逐项对测。

- 默认地址 `http://127.0.0.1:8831`。发送 JSON，附 `X-Api-Key`，无参数时发送 `{}`。
- 同时检查 HTTP 状态和 `success`。成功读取 `data`。业务错误可能返回 HTTP 200 和 `success: false`，详见 `code`、`msg`。
- `id` 指环境，`instanceId` 指本次启动。密钥按组授权，运行中禁止编辑或删除环境。
- 分页从 0 开始，默认 10 条，上限 100 条。

## 窗口和辅助功能 · 35 条

[官方窗口接口](https://help.bitbrowser.cn/api-documentation/browser-window-interface)

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/health` | 基础实现 | 需要鉴权，成功时额外返回 `data.ok`。 |
| `/browser/add` | 部分 | 支持名称、分组、备注、逗号分隔的网址及代理。默认组 `default`。不接受平台凭据或非空 `browserFingerPrint`。 |
| `/browser/modify` | 部分 | 按 `id` 修改已支持字段。未提供任何可改字段时返回错误。 |
| `/browser/update/partial` | 部分 | 按 `ids` 批量修改。任一目标无权访问或已占用，整批拒绝。 |
| `/browser/open` | 部分 | 返回 `ws`、`pid`、`coreVersion` 主版本及窗口信息。无 `http` 和 ChromeDriver 路径。启动选项见下文。 |
| `/browser/close` | 基础实现 | 按环境 ID 关闭，已停止时重复调用仍成功。可附加 `instanceId` 校验目标。 |
| `/browser/closing/reset` | 部分 | 检查关闭状态，实际仍在关闭时返回错误，不强制改写运行状态。 |
| `/browser/delete` | 基础实现 | 永久删除已停止的环境及其本地配置目录。 |
| `/browser/detail` | 部分 | 返回 `url`、`opened`、代理类型、主机、端口与认证标志，隐藏代理账号和密码。 |
| `/browser/list` | 部分 | 按组、ID、名称子串、备注、`opened` 和序号过滤。单管理员下 `ownedByMe` 不改变范围。 |
| `/windowbounds` | 未支持 | 桌面窗口尺寸和排列。 |
| `/windowbounds/flexable` | 未支持 | 桌面窗口自适应排列。保留官方路径拼写。 |
| `/browser/group/update` | 基础实现 | 按 `browserIds` 移动到 `groupId`，源和目标分组都需授权。 |
| `/browser/proxy/update` | 部分 | 直连及自定义 HTTP、HTTPS、SOCKS5 认证。拒绝动态提取，忽略 IP 查询渠道。 |
| `/browser/remark/update` | 基础实现 | 按 `browserIds` 批量保存 `remark`。 |
| `/browser/close/byseqs` | 基础实现 | 接收整数数组 `seqs`，仅关闭授权范围内匹配的可见实例。 |
| `/browser/close/all` | 部分 | 关闭授权组内所有可见实例，含人工打开的窗口。返回关闭数量。 |
| `/browser/pids` | 基础实现 | 返回所选可见窗口 ID 到浏览器进程号的映射。 |
| `/browser/pids/all` | 基础实现 | 返回 CDP 仍连接且通过进程探活的授权窗口 PID。 |
| `/browser/pids/alive` | 基础实现 | 按 `ids` 筛选并探活，空数组返回空映射。 |
| `/browser/delete/ids` | 部分 | 一次最多 100 个，仅删除已停止的本地环境及其目录。 |
| `/cache/clear` | 部分 | 传 `ids`，清理 1–100 个已停止环境的本地网页、图形及扩展安装包缓存。保留站点数据和扩展设置，无云缓存。 |
| `/cache/clear/exceptExtensions` | 部分 | 同上，另保留扩展安装包缓存。 |
| `/browser/ports` | 部分 | 返回整数形式的共享 CDP 接入端口。每个实例的授权路径不同，仅凭端口无法连接。 |
| `/checkagent` | 未支持 | 代理连通性检测。 |
| `/browser/fingerprint/random` | 部分 | 仅返回标准测试视口的 `size` 预览，不生成完整指纹对象，也不写回窗口配置。 |
| `/browser/cookies/set` | 部分 | 对运行中的指定上下文写入标准 Cookie 数组，需要名称、值，以及网址或域名和路径。 |
| `/browser/cookies/clear` | 部分 | 仅清理运行中窗口的目标上下文，未实现离线清理、云端同步或 `saveSynced`。 |
| `/browser/cookies/get` | 部分 | 返回运行中上下文的 Playwright Cookie 数组，附加字段可能不同。 |
| `/browser/cookies/format` | 部分 | 接受名值串、JSON 数组或单条对象。缺少域名和网址时需 `hostname`，无云同步。 |
| `/alldisplays` | 未支持 | 桌面显示器枚举。 |
| `/rpa/run` | 未支持 | 执行比特 RPA 任务。 |
| `/rpa/stop` | 未支持 | 停止比特 RPA 任务。 |
| `/autopaste` | 未支持 | 访问系统剪贴板并粘贴。 |
| `/utils/readexcel` | 未支持 | 根据客户端路径读取主机上的表格文件。 |

- 窗口按 `seq` 精确查找，或按 `minSeq`、`maxSeq` 闭区间过滤。两种方式互斥。`sort` 接受 `asc`（默认）和 `desc`。启动和停止中的窗口不计为已打开。
- `queue=true` 串行处理排队启动，轮到时复核权限。已占用的环境仍报错。`ignoreDefaultUrls=true` 时可传仅本次生效的 HTTP(S) `newPageUrl`。
- `args` 只接受 `--headless`、`--headless=new` 和映射为临时模式的 `--incognito`，不透传命令行。
- `ws` 票据限用一次，60 秒有效。重连调用 `/v1/connect`。禁止记录票据、凭据和 Cookie。

## 分组 · 5 条

[官方分组接口](https://help.bitbrowser.cn/api-documentation/browser-group-interface)。分组写入要求全范围密钥。

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/group/list` | 基础实现 | 按 `sortNum` 升序分页。`all=true` 在权限范围内按每页 100 条返回。 |
| `/group/add` | 基础实现 | 创建 `groupName`，可传整数 `sortNum`，返回 ID。 |
| `/group/edit` | 基础实现 | 按 ID 重命名，省略 `sortNum` 时保留原排序。 |
| `/group/delete` | 基础实现 | 只能删除空的非默认分组。 |
| `/group/detail` | 基础实现 | 返回 `id`、`groupName` 和已设置的 `sortNum`。 |

## 窗口标签 · 5 条

[官方标签接口](https://help.bitbrowser.cn/api-documentation/browser-window-tags)。标签操作要求全范围密钥。

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/browserTag/list` | 基础实现 | 返回本地标签数组。 |
| `/browserTag/create` | 基础实现 | 支持名称和六位十六进制颜色，标签上限 20 个。 |
| `/browserTag/update` | 基础实现 | 按 ID 更新标签名称或颜色。 |
| `/browserTag/delete` | 基础实现 | 接受 `ids` 或单个 `id`。任一标签仍被使用或不存在，整批拒绝。 |
| `/browserTag/updateRelation` | 基础实现 | 按 `browserId` 添加和移除标签，单个环境最多关联 3 个标签。 |

## 本地库 · 6 条

[官方本地库接口](https://help.bitbrowser.cn/api-documentation/local-db-data-interface)。本地库操作要求全范围密钥，记录独立于窗口。

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/extralog/list` | 基础实现 | 支持 `page_size`、`search_key`、`search_value` 模糊查询和 `order_by`。默认 ID 降序。 |
| `/extralog/add` | 基础实现 | 必填 `log_name`、`log_key`、`log_type`、`log_value`，可含描述、备注和附加信息。 |
| `/extralog/update` | 基础实现 | 按记录 ID 修改所传字段。 |
| `/extralog/delete` | 基础实现 | 按记录 ID 删除单条本地记录。 |
| `/extralog/detail` | 部分 | 返回已保存字段和 UTC 创建时间，旧记录可能无时间。不提供平台用户身份。 |
| `/extralog/clear` | 基础实现 | 清空本地库全部记录，无法撤销。 |

## 旧版与调用方扩展 · 2 条

[旧版窗口接口](https://doc.bitbrowser.net/zh/api-jie-kou-wen-dang/liu-lan-qi-jie-kou)与[官方更新日志](https://doc.bitbrowser.cn/updatelog)用于核对版本变化。

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/browser/update` | 部分 | 兼容旧版合并入口。有 ID 时修改，未提供 ID 时创建。字段限制同新增及修改接口。 |
| `/browser/opened/ids` | 基础实现 | 调用方扩展，返回授权范围内可见的窗口 ID 数组。未计入当前四页官方路径。 |

[接口实现](../boringbrowser/api.py) · [字段映射](../boringbrowser/compat.py) · [基础测试](../tests/test_compat.py) · [兼容性测试](../tests/test_compat_extra.py)
