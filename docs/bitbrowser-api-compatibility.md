# 比特浏览器本地 API 兼容清单

参考比特浏览器 7.2.1。官方 4 页共 51 条 POST 路径，另列 2 条旧版或调用方扩展。**基础实现**覆盖主要操作，**部分**存在已知差异，**未支持**暂不可用。未与比特客户端逐项对测。

- 默认地址 `http://127.0.0.1:8831`。发送 JSON，附 `X-Api-Key`，无参数时发送 `{}`。
- 同时检查 HTTP 状态和 `success`。成功读取 `data`。业务错误可能返回 HTTP 200 和 `success: false`，详见 `code`、`msg`。
- `id` 指环境，`instanceId` 指本次启动。密钥按组授权，运行中禁止编辑或删除环境。
- 分页从 0 开始，默认 10 条，上限 100 条。
- 通用编辑回写相同的代理协议、主机和端口时，同时省略 `proxyUserName` 和 `proxyPassword` 会保留各窗口自己的认证。两项都传空字符串可清除。切换地址不沿用旧凭据。
- 分组和标签写入拒绝冲突目标与未知字段。更新标签关系需传 `addTagIds` 或 `removeTagIds`。

## 窗口和辅助功能 · 35 条

[官方窗口接口](https://help.bitbrowser.cn/api-documentation/browser-window-interface)

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/health` | 基础实现 | 需要鉴权，成功时额外返回 `data.ok`。 |
| `/browser/add` | 部分 | 支持下列窗口设置和自定义代理。默认组 `default`。 |
| `/browser/modify` | 部分 | 按 `id` 修改，至少传一个支持的窗口设置。 |
| `/browser/update/partial` | 部分 | 按 `ids` 批量修改。任一目标无权访问或已占用，整批拒绝。 |
| `/browser/open` | 部分 | 返回 `ws`、`httpUrl`、`pid`、`coreVersion` 主版本及窗口信息。无 ChromeDriver 路径。 |
| `/browser/close` | 基础实现 | 按环境 ID 关闭，已停止时重复调用仍成功。可附加 `instanceId` 校验目标。 |
| `/browser/closing/reset` | 部分 | 检查关闭状态，实际仍在关闭时返回错误，不强制改写运行状态。 |
| `/browser/delete` | 基础实现 | 永久删除已停止的环境及其本地配置目录。 |
| `/browser/detail` | 部分 | 返回窗口设置、`opened`、代理地址与认证标志。隐藏平台账号、代理凭据和 Cookie 内容。 |
| `/browser/list` | 部分 | 先按授权组和条件筛选，再排序分页。支持 `groupId`、`ids`、名称子串、`remark` 精确匹配、`opened` 和序号。省略 `remark` 不限备注，传 `""` 只查空备注。 |
| `/windowbounds` | 部分 | [本机 X11](desktop.md) 宫格或斜排。`ids` 优先于 `seqlist`。仅授权范围内的可见窗口。 |
| `/windowbounds/flexable` | 部分 | 按屏幕工作区自适应排列。省略 `seqlist` 或传 `[]` 选中全部授权窗口。 |
| `/browser/group/update` | 基础实现 | 按 `browserIds` 移动到 `groupId`，源和目标分组都需授权。 |
| `/browser/proxy/update` | 部分 | 替换整条连接配置。支持直连和自定义 HTTP、HTTPS、SOCKS5 认证。传 `isIpv6` 时须与主机地址一致。接受 `ipCheckService` 字符串，但不查询 IP。拒绝动态提取。 |
| `/browser/remark/update` | 基础实现 | 按 `browserIds` 批量保存 `remark`。 |
| `/browser/close/byseqs` | 基础实现 | 接收整数数组 `seqs`，仅关闭授权范围内匹配的可见实例。 |
| `/browser/close/all` | 部分 | 只接受 `{}`。关闭授权组内所有可见实例，含人工打开的窗口。返回关闭数量。 |
| `/browser/pids` | 基础实现 | 返回所选可见窗口 ID 到浏览器进程号的映射。 |
| `/browser/pids/all` | 基础实现 | 返回驱动仍连接且通过进程探活的授权窗口 PID。无需外部 CDP 客户端。 |
| `/browser/pids/alive` | 基础实现 | 按 `ids` 筛选并探活，空数组返回空映射。 |
| `/browser/delete/ids` | 部分 | 一次最多 100 个，仅删除已停止的本地环境及其目录。 |
| `/cache/clear` | 部分 | 传 `ids`，清理 1–100 个已停止环境的本地网页、图形及扩展安装包缓存。保留站点数据和扩展设置，无云缓存。 |
| `/cache/clear/exceptExtensions` | 部分 | 同上，另保留扩展安装包缓存。 |
| `/browser/ports` | 部分 | 返回授权窗口的 CDP 接入端口。设置 `BB_CDP_URL` 后取该地址的端口，省略时 WS 用 80、WSS 用 443。连接须保留完整票据路径。 |
| `/checkagent` | 部分 | 全范围密钥可检测显式提供的 HTTP(S)、SOCKS5 代理。仅访问[自有地址](deployment.md)，返回 `ok`、`elapsedMs`，无 IP 归属信息。 |
| `/browser/fingerprint/random` | 部分 | 仅返回标准测试视口的 `size` 预览，不生成完整指纹对象，也不写回窗口配置。 |
| `/browser/cookies/set` | 部分 | 对运行中的指定上下文写入标准 Cookie 数组，需要名称、值，以及网址或域名和路径。 |
| `/browser/cookies/clear` | 部分 | 仅清理运行中窗口的目标上下文，未实现离线清理、云端同步或 `saveSynced`。 |
| `/browser/cookies/get` | 部分 | 返回运行中上下文的 Playwright Cookie 数组，附加字段可能不同。 |
| `/browser/cookies/format` | 部分 | 接受名值串、JSON 数组或单条对象。缺少域名和网址时需 `hostname`，无云同步。 |
| `/alldisplays` | 部分 | 从运行中的 X11 窗口读取显示器尺寸与工作区。屏幕 ID 仅在本次驱动运行期间有效。 |
| `/rpa/run` | 未支持 | 执行比特 RPA 任务。 |
| `/rpa/stop` | 未支持 | 停止比特 RPA 任务。 |
| `/autopaste` | 未支持 | 访问系统剪贴板并粘贴。 |
| `/utils/readexcel` | 未支持 | 根据客户端路径读取主机上的表格文件。 |

### 窗口设置

关闭窗口、删除标签和 Cookie 读写遇到多余字段或冲突目标会拒绝请求。Cookie 读写只选 `id` 或 `browserId`，可加 `instanceId` 和 `context`。仅 `set` 接收 `cookies`。窗口写入只选 `id`、`ids` 或 `browserIds`。

新增、修改和批量修改共用以下字段。只提交要改的字段。布尔开关传 `true` 或 `false`，省略时保留各窗口原值。列表和详情返回保存的设置。

| 字段 | 行为 |
| --- | --- |
| `name`、`groupId`、`remark`、`platform` | 名称、分组、备注、公开平台名称或网址。平台值最多 128 字符，不能包含账号、查询或片段。 |
| `url`、`workbench` | 最多 12 个 HTTP(S) 地址，用逗号分隔。原样回写 `url` 时保留各窗口原有的网址列表。`localserver` 在无待打开网址时显示本地首页，默认 `disable`。 |
| `browserFingerPrint` | 仅接受下表字段。省略的字段保留原值。空对象不能单独用于修改。列表和详情仅返回已启用或指定的项。 |
| `isSynOpen` | 固定禁止多开。只接受并返回 JSON 整数 `0`。 |
| `abortImage`、`abortImageMaxSize` | 开启时，`0` 拦截全部。正整数按 KiB 计，拦截声明大小不低于阈值的 HTTP(S) 图片。未知大小放行。 |
| `stopWhileNetError` | 启动前通过本次连接检测自有地址。失败时停止，不消耗待导入 Cookie。 |
| `abortMedia` | 限制有声自动播放。静音视频仍可自动播放，预加载不受影响。 |
| `disableClipboard` | 禁止网站读取剪贴板。关闭此项不解除原生读写禁令。 |
| `muteAudio`、`disableGpu`、`disableNotifications` | 静音、关闭硬件加速、拒绝网站通知。无头模式默认静音。 |
| `credentialsEnableService`、`disableTranslatePopup`、`memorySaver` | 仅完整 Chromium 生效。设为 `true` 分别禁止保存密码提示、关闭翻译、开启内存节省。 |
| `clearCookiesBeforeLaunch`、`clearHistoriesBeforeLaunch` | 启动时清理 Cookie、访问历史。清历史与恢复上次标签页互斥。 |
| `clearCacheFilesBeforeLaunch`、`clearCacheWithoutExtensions` | 清理本地可重建缓存。前者包含扩展安装包，后者保留安装包。两项不能同时开启，均保留扩展设置。 |

未知字段、非空平台凭据和 Cookie 会被拒绝。`randomFingerprint` 仅控制测试视口随机尺寸。暂不支持同一目录多开和云同步。

| `browserFingerPrint` 字段 | 取值与行为 |
| --- | --- |
| `openWidth`、`openHeight` | 成对整数，宽 500–8192，高 200–8192。映射到 `startup.windowSize`，仅设置桌面窗口初始外框尺寸。 |
| `doNotTrack` | 字符串 `"1"` 开启 DNT 请求头，`"0"` 关闭。 |
| `position` | 字符串 `"2"` 禁止定位，`"0"` 恢复浏览器默认权限。不接受自动授权或坐标。 |
| `isIpCreateTimeZone`、`timeZone` | 同时传布尔值 `false` 和 IANA 时区名，如 `Asia/Shanghai`。不接受 IP 推断或 `timeZoneOffset`。 |

### 打开与连接

- 窗口列表和详情只返回本地自建窗口。`belongToMe` 为 `true`，`isShare`、`isDelete`、`isRemove` 为 `0`。`ownedByMe` 不改变密钥授权范围。
- 窗口按 `seq` 精确查找，或按 `minSeq`、`maxSeq` 闭区间过滤。两种方式互斥。`sort` 接受 `asc`（默认）和 `desc`。启动和停止中的窗口不计为已打开。
- `queue=true` 串行处理排队启动，轮到时复核权限。启动继承 `startup.waitMs`。环境被占用时默认立即返回 `environment_busy`，设置等待后超时返回 `wait_timeout`。
- `ignoreDefaultUrls=true` 时可传仅本次生效的 HTTP(S) `newPageUrl`，不恢复或替换上次标签页。对应[原生接口](api.md)的 `ignore_urls=true` 和 `start_url`。
- `args` 只接受 `--headless`、`--headless=new` 和映射为临时模式的 `--incognito`，不透传命令行。
- CDP 客户端可直接连接 `ws`，也可将完整的 `httpUrl` 传给 Playwright。明文连接另返回不含协议的 `http`，需保留票据路径。WSS 对应 HTTPS，仅返回 `ws` 和 `httpUrl` 两种地址。
- 所有地址共用一张 60 秒票据。`GET {httpUrl}/json/version` 返回 `webSocketDebuggerUrl`，不消耗票据。WebSocket 握手时消耗一次，同一实例同时只允许一个连接。重连用 `/v1/connect` 换取新 `ws`。禁止记录连接地址、凭据和 Cookie。

## 分组 · 5 条

[官方分组接口](https://help.bitbrowser.cn/api-documentation/browser-group-interface)。分组写入要求全范围密钥。分组与标签名称分别去重，去除两端空白、按 NFC 规范化后忽略大小写。

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/group/list` | 基础实现 | 按 `sortNum` 升序分页，未设按 0 排序，同值保留原顺序。`all=true` 在权限范围内按每页 100 条返回。 |
| `/group/add` | 基础实现 | 创建 `groupName`，可传安全整数 `sortNum`，返回 ID。 |
| `/group/edit` | 基础实现 | 按 ID 重命名，省略 `sortNum` 时保留原排序。 |
| `/group/delete` | 基础实现 | 只能删除空的非默认分组。 |
| `/group/detail` | 基础实现 | 返回 `id`、`groupName` 和已设置的 `sortNum`。 |

## 窗口标签 · 5 条

[官方标签接口](https://help.bitbrowser.cn/api-documentation/browser-window-tags)。标签操作要求全范围密钥。

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/browserTag/list` | 基础实现 | 返回本地标签数组。 |
| `/browserTag/create` | 基础实现 | 名称 1–50 字符，颜色为 `#RRGGBB`，标签上限 20 个。 |
| `/browserTag/update` | 基础实现 | 按 ID 更新标签名称或颜色。 |
| `/browserTag/delete` | 基础实现 | 接受 1–20 项的 `ids` 或单个 `id`。任一标签仍被使用或不存在，整批拒绝。 |
| `/browserTag/updateRelation` | 基础实现 | 按 `browserId` 增删标签。保留旧顺序，按传入顺序追加。拒绝未知 ID 和增删冲突。最多 3 个，历史超限允许删减。 |

## 本地库 · 6 条

[官方本地库接口](https://help.bitbrowser.cn/api-documentation/local-db-data-interface)。本地库操作要求全范围密钥，记录独立于窗口。

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/extralog/list` | 基础实现 | 支持 `page_size`、`search_key`、`search_value` 模糊查询和 `order_by`。默认 ID 降序。 |
| `/extralog/add` | 基础实现 | 必填 `log_name`、`log_key`、`log_type`、`log_value`，可含描述、备注和附加信息。 |
| `/extralog/update` | 基础实现 | 按记录 ID 修改所传字段。 |
| `/extralog/delete` | 基础实现 | 按记录 ID 删除单条本地记录。升级后，删除或清空不再重用旧 ID。 |
| `/extralog/detail` | 部分 | 返回已保存字段和 UTC 创建时间，旧记录可能无时间。不提供平台用户身份。 |
| `/extralog/clear` | 基础实现 | 只接受 `{}`。清空本地库全部记录，无法撤销。 |

## 旧版与调用方扩展 · 2 条

[旧版窗口接口](https://doc.bitbrowser.net/zh/api-jie-kou-wen-dang/liu-lan-qi-jie-kou)与[官方更新日志](https://doc.bitbrowser.cn/updatelog)用于核对版本变化。

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/browser/update` | 部分 | 兼容旧版合并入口。指定有效 ID 时修改。仅省略 ID、传 `null` 或空字符串时创建。字段限制同新增及修改接口。 |
| `/browser/opened/ids` | 基础实现 | 调用方扩展，返回授权范围内可见的窗口 ID 数组。未计入当前四页官方路径。 |

[接口实现](../boringbrowser/api.py) · [字段映射](../boringbrowser/compat.py) · [基础测试](../tests/test_compat.py) · [兼容性测试](../tests/test_compat_extra.py)
