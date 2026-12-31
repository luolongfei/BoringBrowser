# 浏览器工程参考

[English](engineering-references.en.md) · **简体中文**

先消除无人使用的实例、重复扫描和空闲轮询。保留浏览器沙箱、站点隔离、证书校验及自动化标识。资源结论只看[同版本实测](windows.md)，不按其他项目的宣传数字估算。

## 按任务选择

- 单次任务用 `temporary`。要保留登录状态用 `persistent`。[结束任务](api.md)后两者都关闭浏览器。
- 只有下次任务要继续操作当前页面时才用 `resident`。结束这一组任务后调用 `/v1/stop`。
- [服务](deployment.md)默认在最后一个实例退出 60 秒后回收控制进程。直接使用 Python `Driver` 时显式配置 `idle_seconds` 才会回收。
- 内存紧张时可对照测试 `BB_COMPACT_CONTROLLER=1`。[单实例旧版实测](benchmark.md)共享控制进程 PSS 中位数从 150.90 降至 129.34 MiB。该差值只计一次。

## 已落地

| 公开证据 | 问题 | BoringBrowser 验收 |
| --- | --- | --- |
| CloakBrowser [无人连接](https://github.com/CloakHQ/CloakBrowser/commit/a4713cf163143697492d0457d8527bcd6c03654d)、[空闲计时](https://github.com/CloakHQ/CloakBrowser/commit/008e0c503ea2fd1d7407ba2c17e071fea63fdd55)、[关闭被取消](https://github.com/CloakHQ/CloakBrowser/commit/6550f3ad6cc473ae75ddb00c16a827a4ff2e0ece) | 启动方消失后浏览器仍在运行 | 启用[按需回收](../tests/test_launch_handoff.py)后，CDP 连接成功或确认人工接管均保留实例。只读取连接信息无效。旧票据不能关闭新实例。 |
| GoLogin SDK [复用下载](https://github.com/gologinapp/gologin/commit/1f191c94f48de4208c8a4ce614fa4e4f9b7438ef)、[延迟加载](https://github.com/gologinapp/gologin/commit/15de064088b086a2abbdec96579e87653db0cd52) | 重复工作和启动依赖 | [相同缓存估算共用一次扫描](../tests/test_bit_cache_scan.py)，[仅管理环境时不加载 Playwright](../tests/test_client_imports.py)。 |
| Moltskin [退出核对](https://github.com/yushui2022/Moltskin-Browser/blob/ee83ecad0a035288e89e09b9c609066da2be0f07/moltskin/services/core/_launcher/reconcile.py#L34-L72)、[Camoufox Profile Manager](https://github.com/polyackiy/camoufox-profile-manager/commit/ab2a0f9e0e47d2d3918c2a7e78feb769f0060c34) | 控制连接断开时进程可能仍在写文件 | [核对进程及启动时间](../tests/test_bit_closing.py)。未确认退出时阻止复用目录，无后台轮询。 |
| OpenBrowser [先释放 SQLite 文件](https://github.com/sheying2013/OpenBrowser/commit/021fbdecdf2ade74d4d4a3bad31089f645a17613)、GoLogin [区分站点数据与缓存](https://github.com/gologinapp/gologin/commit/76a76c34c42a4b7f2d10eebd079e9cfaac501e7e) | 清理时仍有写入或误删站点数据 | [离线清理](../tests/test_bit_storage.py)拒绝占用和链接目录，只移动指定文件。[缓存清理](../tests/test_cache.py)保留 IndexedDB 和扩展配置。 |
| Simprint [任务结束选项](https://github.com/Simprint/simprint/commit/35d8b156c582ac3dadc36803c4b2dbcee92fc7c3) | 自动化结束时窗口去留不明确 | [本地流程](../tests/test_bit_rpa_live.py)可按运行 ID 停止。[正常收尾](../boringbrowser/driver.py#L465-L467)关闭临时和持久化实例，保留常驻实例。 |
| Donut Browser [设置页启动行为](https://github.com/donutbrowser/donutbrowser/commit/cd28531588383b48b29dd5f5458851ab3c87b5e4)、Fury [长列表滚动修复](https://github.com/furyteamtop/fury-antidetect-browser/commit/cd95643ed8f068136ad00d881ed6322401a7adc1) | 首屏额外工作与重复布局 | 保留分页和按需抽屉。[后台停轮询](../frontend/test-editor-return.mjs)，[按 ID 和运行状态缩小查询范围](../tests/test_profile_retention.py)。 |
| [AliasMode 调度](https://github.com/aliasmode/aliasmode/blob/6a577f07c9d13cb704c85f017013e9fc42b56683/lifecycle-admission.ts#L164-L182) | 启动占满名额时无法释放其他实例 | [关闭独立于启动额度](../tests/test_starting_capacity.py)。[已有关闭任务](../tests/test_bit_closing.py)不占用后续窗口的清理名额。 |
| [Fingerprint Chromium 补丁检查](https://github.com/adryfish/fingerprint-chromium/blob/81d2916326a6757f08e2078ea22070f0a4bbbca0/devutils/check_patch_files.py#L50-L112) | 编译后才发现补丁清单有误 | [分片构建前校验](../core/ci/test_patch_inventory.py)注册路径、重复、缺件、语法和目标。源码就绪后再检查应用与回退。 |

### 公开更新记录

| 记录 | 本项目如何核对 |
| --- | --- |
| BotBrowser [接受 Cookie 后刷新](https://github.com/botswin/BotBrowser/blob/2af9f6bdcd1cd1fc9b022e0372c4f3a10698b2e3/CHANGELOG.md#L747)、[配色崩溃](https://github.com/botswin/BotBrowser/blob/2af9f6bdcd1cd1fc9b022e0372c4f3a10698b2e3/CHANGELOG.md#L1199)、[多上下文](https://github.com/botswin/BotBrowser/blob/2af9f6bdcd1cd1fc9b022e0372c4f3a10698b2e3/CHANGELOG.md#L512) | [回环页面](../tests/test_bit_storage_live.py)同时验证刷新、配色、表单、上下文关闭与 Cookie 隔离。未复现其内部崩溃，也未做并发压测。 |
| ShardBrowser [v0.1.1](https://github.com/ProxyShard/ShardBrowser/releases/tag/v0.1.1) | 等待[浏览器可连接及启动步骤完成](../boringbrowser/driver.py)，不以固定延时判断成功。 |

更新日志只能证明维护者报告过这些问题。启动器、SDK、测试代码的开源许可不代表相应内核全部公开。

## 保留实验

| 公开改动 | 决策与失败条件 |
| --- | --- |
| Camoufox（daijro/camoucat）[反复关页](https://github.com/daijro/camoucat/commit/ad11fa344753081f09e56b16ac877a6d24c7b48b)、[扩展初始化](https://github.com/daijro/camoucat/commit/25249990bbba6490b140b4b89b272ff0df6cd86d)、[窗口管理器迟到](https://github.com/daijro/camoucat/commit/ce83ab8c1aa9cc69a29b459d754aa36854b96644) | Firefox 的回收周期不直接用于 Chromium。后续测长任务 PSS 走势、操作延迟及扩展状态。桌面分别核对开窗前后的真实显示器与尺寸。 |
| [Verge Browser 暂停与恢复](https://github.com/zzzgydi/verge-browser/blob/90ad42a72414a6687c8774466f7b0af4253a8198/apps/api-server/app/services/lifecycle.py#L235-L282) | 保留人工接管时的页面。空闲休眠只考虑无任务、无连接的实例。验证持久数据可恢复、旧连接失效、迟到回调不影响新实例后再启用。 |
| Brave [更新检查泄漏](https://github.com/brave/brave-core/commit/8cad1b5de6c028eb28f2ae63b9cb10c73d7ef6d1)、[弃置标签后重绑](https://github.com/brave/brave-core/commit/4f3a162525c09c31a8d7ae397de7d5415df59b7c) | 已验证[标签回调释放](../tests/test_tab_snapshot_lifetime.py)和[断连清理](../tests/test_disconnect_listener.py)。暂不额外弃置标签，待核对表单、扩展与接管目标。 |
| ungoogled-chromium [关闭确认补丁](https://github.com/ungoogled-software/ungoogled-chromium/commit/984e2bdb07f7d0f73d8188ccbaa14aa6a11ecbdc) | 最后标签页关闭涉及多个调用点。继续保留上游关闭逻辑，验证[扩展、前进后退与下载](../tests/test_desktop_linux.py)。 |

## 自研补丁

按[正式补丁加载规则](../core/build.sh#L60-L64)，当前没有启用项。三项 [C++ 实验](../core/experiments/README.md)均可独立回退。

| 引入提交 | 当前状态 |
| --- | --- |
| [预测加载](https://github.com/luolongfei/BoringBrowser/commit/d7ff278aaab4f4641acfbedad6235e85cc0286c0) | 关闭后候选链接导航变慢，未采用。 |
| [图片响应上限](https://github.com/luolongfei/BoringBrowser/commit/0de0bfbe2eb68e6d1807520ea095c3840a99a91a) | [Chromium 159 候选包](https://github.com/luolongfei/BoringBrowser/actions/runs/52743869739)包含，默认关闭。需分别比较小图开销与大图节省量。 |
| [按需创建地址栏建议](https://github.com/luolongfei/BoringBrowser/commit/9ecf2fd80012c5f3f99ce91c58e06f58306d9b73) | 实现和测试对象编译、回退通过，尚无整包行为及资源数据。 |

在 [CloakBrowser 公开快照](https://github.com/CloakHQ/CloakBrowser/tree/07f4ba2ec5b97cb926ba9328652edf7dfb52e542)未找到可对照的 Chromium C++ 补丁。上述三项可追溯到本仓库提交。原生 SOCKS5 模块属于[驱动](../core/native/)，独立于内核补丁。
