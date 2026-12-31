# 比特浏览器本地 API 兼容清单

[English](bitbrowser-api-compatibility.en.md) · 简体中文 · 比特浏览器 7.2.1

官方四页共 51 条 POST 路径。**基础实现 38 条**覆盖主要本地操作，**部分 13 条**仍有功能差异。另列 2 条旧版或调用方扩展。按公开文档核对，未与比特客户端逐项对测。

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
| `/browser/add` | 部分 | 按[支持字段](#窗口设置)创建本地窗口。空名称、空分组用默认值。 |
| `/browser/modify` | 部分 | 按 `id` 修改所传字段。省略设置保留原值，非空平台凭据拒绝写入。 |
| `/browser/update/partial` | 部分 | 传 `ids`。逐窗口合并设置。任一目标越权、占用或设置不合法则整批拒绝。 |
| `/browser/open` | 部分 | 返回 `ws`、`httpUrl`、`pid`、`coreVersion` 主版本及窗口信息。[启动参数](#打开与连接)限白名单，无 ChromeDriver 路径。 |
| `/browser/close` | 基础实现 | 按环境 ID 关闭，已停止时重复调用仍成功。可附加 `instanceId` 校验目标。 |
| `/browser/closing/reset` | 基础实现 | 传 `id`。对已断开且证实退出的进程收尾。仍在关闭、PID 不明或目录仍占用时拒绝重置。 |
| `/browser/delete` | 基础实现 | 永久删除已停止的环境及其本地配置目录。 |
| `/browser/detail` | 部分 | 按 `id` 读取设置、运行状态和代理认证标志。隐藏平台账号、代理凭据、Cookie 原文。 |
| `/browser/list` | 基础实现 | 按授权和条件筛选后分页。支持分组、名称子串、备注精确值、序号、`ownedByMe`、`opened` 及 `ids`。 |
| `/windowbounds` | 基础实现 | [本机 X11](desktop.md) 宫格或斜排。支持排序、间隔、偏移和 `screenId`。`ids` 优先于 `seqlist`，移动后核对实际位置。 |
| `/windowbounds/flexable` | 基础实现 | 按所选屏幕工作区排列。省略 `seqlist` 或传 `[]` 选中全部授权窗口。工作区不足则拒绝。 |
| `/browser/group/update` | 基础实现 | 按 `browserIds` 移动到 `groupId`，源和目标分组都需授权。 |
| `/browser/proxy/update` | 部分 | 整条替换。支持直连、自定义 HTTP(S)、SOCKS5 认证及 IPv6。动态提取、SSH、UDP 未实现。 |
| `/browser/remark/update` | 基础实现 | 按 `browserIds` 批量保存 `remark`。 |
| `/browser/close/byseqs` | 基础实现 | 接收整数数组 `seqs`，仅关闭授权范围内匹配的可见实例。 |
| `/browser/close/all` | 基础实现 | 传 `{}`。按密钥授权范围关闭调用时的实例，含启动中和人工窗口。等已开始的关闭完成，不波及后续重开。 |
| `/browser/pids` | 基础实现 | 返回所选可见窗口 ID 到浏览器进程号的映射。 |
| `/browser/pids/all` | 基础实现 | 返回驱动仍连接且通过进程探活的授权窗口 PID。无需外部 CDP 客户端。 |
| `/browser/pids/alive` | 基础实现 | 按 `ids` 筛选并探活，空数组返回空映射。 |
| `/browser/delete/ids` | 基础实现 | 传 1–100 个已停止窗口的 `ids`。整批验证、移出目录后提交。提交失败尝试回滚，目录冲突时保留隔离副本。 |
| `/cache/clear` | 部分 | 传 1–100 个已停止窗口的 `ids`。清理本地网页、图形和扩展安装包缓存。保留站点数据与已安装扩展，无云清理。 |
| `/cache/clear/exceptExtensions` | 基础实现 | 同样校验目录占用和链接。另保留扩展安装包缓存。 |
| `/browser/ports` | 部分 | 返回授权窗口到十进制端口**字符串**的映射。所有实例共用 CDP 入口。须使用完整的单次连接地址。 |
| `/checkagent` | 部分 | 全范围密钥显式传代理。仅访问[自有检测地址](bit-proxy.md)。HTTPS 可返回 IP、地区、时区，`checkExists=1` 可查询该端点的使用记录。 |
| `/browser/fingerprint/random` | 部分 | 传 `browserId`，返回已支持的偏好和随机测试视口 `size`。无写入、不生成虚构设备身份。 |
| `/browser/cookies/set` | 基础实现 | 向运行中上下文写入标准数组。传名称、值及 URL 或域名。按域名写入时路径默认 `/`。 |
| `/browser/cookies/clear` | 部分 | 支持在线和离线。离线时 `saveSynced` 默认 `true`，同时清空一次性导入队列。无云同步。 |
| `/browser/cookies/get` | 基础实现 | 返回目标上下文 Cookie，含 `session`、`sameParty` 和可用的分区字段。 |
| `/browser/cookies/format` | 基础实现 | 接受名值串、JSON 数组或单条对象。可用 `hostname` 补域名。支持 `expirationDate`、SameSite 和分区键。 |
| `/alldisplays` | 基础实现 | [本机 X11](desktop.md)。全范围密钥可在开窗前查询。分组密钥需要本组桌面窗口。未知信息标为 `unknown` 或 `0`。 |
| `/rpa/run` | 部分 | 按 `id` 启动[本地预登记任务](bit-rpa.md)，在页面就绪后返回 `runId`。不导入比特私有流程。 |
| `/rpa/stop` | 基础实现 | 按 `id` 停止最近一轮并等待清理。建议带 `ifRunId` 防止重试时误停下一轮。 |
| `/autopaste` | 部分 | 仅向[已授权的本机前台页面](bit-tools.md#中文)的焦点文本框插入一次纯文本。需精确匹配 `browserId` 和 `url`。 |
| `/utils/readexcel` | 基础实现 | [本机显式授权](bit-tools.md#中文)后，按 `filepath` 读取 `.xlsx` 首表，返回二维数组。详见大小及路径限制。 |

### 窗口设置

窗口写入的目标只选 `id`、`ids` 或 `browserIds`。Cookie 操作只选 `id` 或 `browserId`，运行中可加 `instanceId` 和 `context`。停止后仅可清理默认上下文。只移除 Cookies 数据库及 SQLite 辅助文件，保留历史和站点存储。旧的实例标识不能用于离线清理。

新增、修改和批量修改共用以下字段。只提交要改的字段。布尔开关传 `true` 或 `false`，省略时保留各窗口原值。列表和详情返回保存的设置。

| 字段 | 行为 |
| --- | --- |
| `name`、`groupId`、`remark`、`platform` | 名称、分组、备注、公开平台名称或网址。平台值最多 128 字符，不能包含账号、查询或片段。 |
| `url`、`workbench` | 最多 12 个 HTTP(S) 地址，用逗号分隔。原样回写 `url` 时保留各窗口原有的网址列表。`localserver` 在无待打开网址时显示本地首页，默认 `disable`。 |
| `browserFingerPrint` | 见下表。只合并指定字段。空对象不能单独用于修改。 |
| `randomFingerprint` | 只控制测试视口。`true` 每次启动重抽，结果可能重复。`false` 使用已保存尺寸。原生 `auto` 仅临时实例重抽。重连不重抽。桌面主页面随窗口调整，SDK 新建上下文沿用本次测试视口。 |
| `cookie` | 传 JSON 数组字符串，仅下次启动成功时导入。空串保留原队列，`"[]"` 清空。批次最多 5,000 条且原始数据合计不超过 1 MiB。 |
| `isSynOpen` | 固定禁止多开。只接受并返回 JSON 整数 `0`。 |
| `abortImage`、`abortImageMaxSize` | 开启时，`0` 拦截全部。正整数按 KiB 计，拦截声明大小不低于阈值的 HTTP(S) 图片。未知大小放行。 |
| `stopWhileNetError` | 启动前通过本次连接检测自有地址。失败时停止，不消耗待导入 Cookie。 |
| `abortMedia` | 限制有声自动播放。静音视频仍可自动播放，预加载不受影响。 |
| `disableClipboard` | 禁止网站读取剪贴板。关闭此项不解除原生读写禁令。 |
| `muteAudio`、`disableGpu`、`disableNotifications` | 静音、关闭硬件加速、拒绝网站通知。无头模式默认静音。 |
| `credentialsEnableService`、`disableTranslatePopup`、`memorySaver` | 仅完整 Chromium 生效。设为 `true` 分别禁止保存密码提示、关闭翻译、开启内存节省。 |
| `clearCookiesBeforeLaunch`、`clearHistoriesBeforeLaunch` | 启动时清理 Cookie、访问历史。清历史与恢复上次标签页互斥。 |
| `clearCacheFilesBeforeLaunch`、`clearCacheWithoutExtensions` | 清理本地可重建缓存。前者包含扩展安装包，后者保留安装包。两项不能同时开启，均保留扩展设置。 |

未知字段和非空平台凭据会被拒绝。云同步、IP 变化检测和 SOCKS5 UDP 开关只接受关闭状态。`duplicateCheck` 仅接受整数 `0`。

| `browserFingerPrint` 字段 | 取值与行为 |
| --- | --- |
| `size` | 两个 320–4096 的整数。可将预览结果作为 `browserFingerPrint` 传给新增或修改接口，并设 `randomFingerprint=false` 固定该视口。列表和详情的顶层 `size` 是保存值，运行时的 `instance.size` 是本次测试视口。 |
| `isIpCreateLanguage`、`languages` | 同时传布尔值 `false` 和一个语言标签，如 `zh-CN`。空串恢复系统语言。 |
| `ignoreHttpsErrors` | 仅接受 `false`，始终校验证书。 |
| `openWidth`、`openHeight` | 成对整数，宽 500–8192，高 200–8192。映射到 `startup.windowSize`，仅设置桌面窗口初始外框尺寸。 |
| `doNotTrack` | 字符串 `"1"` 开启 DNT 请求头，`"0"` 关闭。 |
| `position` | 字符串 `"2"` 禁止定位，`"0"` 恢复浏览器默认权限。不接受自动授权或坐标。 |
| `isIpCreateTimeZone`、`timeZone` | 同时传布尔值 `false` 和 IANA 时区名，如 `Asia/Shanghai`。不接受 IP 推断或 `timeZoneOffset`。 |

### 打开与连接

- 窗口列表和详情只返回本地自建窗口。`belongToMe` 为 `true`，`isShare`、`isDelete`、`isRemove` 为 `0`。`ownedByMe` 不改变密钥授权范围。
- 窗口按 `seq` 精确查找，或按 `minSeq`、`maxSeq` 闭区间过滤。两种方式互斥。`sort` 接受 `asc`（默认）和 `desc`。启动和停止中的窗口不计为已打开。
- `queue=true` 串行处理排队启动，轮到时复核权限。启动继承 `startup.waitMs`。环境被占用时默认立即返回 `environment_busy`，设置等待后超时返回 `wait_timeout`。
- `ignoreDefaultUrls=true` 时可传仅本次生效的 HTTP(S) `newPageUrl`，不恢复或替换上次标签页。对应[原生接口](api.md)的 `ignore_urls=true` 和 `start_url`。
- `args` 接受 `--headless`、`--headless=new`、`--incognito`（本次临时环境）、`--mute-audio`、`--disable-notifications`、`--disable-gpu`。仅本次生效。
- `requireAttachment=true` 时，60 秒内未完成 CDP 连接且无人确认接管的启动会回收。默认关闭。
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
| `/extralog/detail` | 基础实现 | 传整数 `id`，可带 `name`。返回 UTC 创建时间、本地所有者 `local` 和随机库标识。旧记录缺失字段返回空字符串。 |
| `/extralog/clear` | 基础实现 | 只接受 `{}`。清空本地库全部记录，无法撤销。 |

## 旧版与调用方扩展 · 2 条

[旧版窗口接口](https://doc.bitbrowser.net/zh/api-jie-kou-wen-dang/liu-lan-qi-jie-kou)与[官方更新日志](https://doc.bitbrowser.cn/updatelog)用于核对版本变化。

| POST 路径 | 状态 | 行为与差异 |
| --- | --- | --- |
| `/browser/update` | 部分 | 兼容旧版合并入口。指定有效 ID 时修改。仅省略 ID、传 `null` 或空字符串时创建。字段限制同新增及修改接口。 |
| `/browser/opened/ids` | 基础实现 | 调用方扩展，返回授权范围内可见的窗口 ID 数组。未计入当前四页官方路径。 |

[接口实现](../boringbrowser/api.py) · [字段映射](../boringbrowser/compat.py) · [基础测试](../tests/test_compat.py) · [兼容性测试](../tests/test_compat_extra.py)
