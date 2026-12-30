# 实验 0001 · 按需加载页面

此目录与自动应用的 `core/patches/` 分开。默认构建保持原样。实验补丁已经在固定版本的单文件副本上完成应用和回退检查，尚未编译或测量。

## 假设和边界

自动化任务可能从未访问浏览器提前加载的页面。对没有设置预加载偏好的环境，尝试关闭页面预测加载，测量减少的无效请求和资源开销，以及真正点击链接时增加的等待。该偏好仅影响采用 Chromium 预加载资格检查的路径，不能保证关闭所有预取、预连接或站点主动加载的资源。

固定版本见 [revisions.env](../revisions.env)。[上游枚举](https://chromium.googlesource.com/chromium/src/+/320e043c27115e490236803d38a3bac84239eff5/chrome/browser/preloading/preloading_prefs.h)的默认值仍映射为标准预加载。[偏好注册和读取逻辑](https://chromium.googlesource.com/chromium/src/+/320e043c27115e490236803d38a3bac84239eff5/chrome/browser/preloading/preloading_prefs.cc)允许使用已有的关闭选项。实验只改注册默认值，保留用户显式选择与管理策略。已存在但从未显式选过预加载方式的环境也会继承新默认值。不要使用日常用户目录测试。

## 试验与撤回

在完整同步的 Linux x64 Chromium 源码树中，先构建基线，再使用完全相同的 GN 参数构建实验版。以下命令从 BoringBrowser 根目录执行。`SRC` 指向专用于实验且干净的 Chromium 源码目录，已经初始化 depot_tools。

```bash
set -euo pipefail
source core/revisions.env
: "${SRC:?Set SRC to the Chromium source directory}"
test "$(git -C "$SRC" rev-parse HEAD)" = "$CHROMIUM_REV"
patch="$PWD/core/experiments/0001-default-no-preloading.patch"
git -C "$SRC" apply --check --index "$patch"
git -C "$SRC" apply "$patch"
git -C "$SRC" diff --check
(cd "$SRC" && autoninja -C out/BB -j 3 chrome)
```

使用测试专用配置目录，在浏览器性能设置中切换回标准预加载，验证用户选择仍然有效。删除实验改动时在同一个 shell 执行下列命令，再按基线重新构建。实验期间若显式修改过偏好，应换用新测试目录。

```bash
git -C "$SRC" apply --check -R "$patch"
git -C "$SRC" apply -R "$patch"
git -C "$SRC" diff --exit-code -- chrome/browser/preloading/preloading_prefs.cc
```

## 判定条件

1. 在同一台机器上使用完整 Chrome 目标和独立干净配置，交替运行两版。先在本地合成站点确认基线确实发生预测加载，检查启动参数没有预先关闭该能力。两版均无预测请求时无法从该样本判断收益。
2. 分别测试停留后关闭、点击预测目标和普通跳转。记录请求数与字节、进程树 PSS、CPU、首个可用页面与后续导航耗时、样本数和成功率。比较中位数和第 95 百分位。空白页与单页离线基准无法单独验证该改动。
3. 检查显式偏好与管理策略优先级，验证正常导航、资源请求和表单提交。若节省量处于波动范围、后续导航明显变慢或功能异常，维持上游默认值。只有确认收益并更新功能清单后才考虑移入自动应用目录。
