# 0003 · 按需创建地址栏建议

[补丁](0003-omnibox-on-demand.patch)仅用于 Chromium 159 经典建议面板，默认关闭。窗口初显或地址栏聚焦时可跳过内容创建，首次显示建议时走上游 `kOnDemand`。保留原有聚焦优先级。完整面板、WebUI 接管键盘选择或未启用稳定首帧时沿用上游策略。

```sh
BB_EXPERIMENT=omnibox bash core/build.sh --probe
```

[Chromium 159 · Linux x64](https://github.com/luolongfei/BoringBrowser/actions/runs/52764473021) 的实现对象由 `cea5e303913e` 变为 `ebf313f4d33d`，[测试对象](tests/omnibox-on-demand.patch)由 `4363480a45dd` 变为 `dbee3d147d11`（SHA-256 前缀）。回退后两者完整哈希均一致。

运行测试须同时应用两个补丁并链接 `browser_tests`。筛选 `Classic/OmniboxWebUIPopupDemandParamBrowserTest.CreationAndFirstMatch/*`，检查两帧后、聚焦后、首条建议和再次收起的状态。

Linux ARM64 原版 Chromium 161，单窗口空白页与 200 行页面各 3 次。Top Chrome WebUI 私有页中位数 29.17 MiB。启动跟踪显示原版立即加载建议，改成聚焦时加载也在启动期间触发。该进程的占用不能当作补丁收益。

运行时比较同一补丁构建的 `OmniboxWebUIPopupDeferCreation:create_on_demand/false` 与 `/true`，另测未指定参数的基线。核对空闲内存、首次建议延迟、连续方向键选择、输入法、无障碍焦点与窗口切换。异常时移除参数。对象编译不验证运行效果。

# 0002 · 图片响应大小

[补丁](0002-image-response-limit.patch)默认关闭。开启时，在 Blink 解码前按 HTTP(S) 响应头拦截图片。`max_bytes` 为正整数。声明长度小于阈值、缺少有效长度或使用分块传输时放行。

```sh
BB_EXPERIMENT=image-limit bash core/build.sh --probe
python core/experiments/smoke_image_limit.py
python core/experiments/smoke_image_limit.py --patched /path/to/patched/chrome
python -m core.experiments.measure_images --patched /path/to/patched/chrome --rounds 6
```

[Chromium 159 · Linux x64](https://github.com/luolongfei/BoringBrowser/actions/runs/52711972322) 的 `resource_loader.o` 在补丁前后分别为 `2c321ac2b830`、`12273f7c4fdc`（SHA-256 前缀），回退后完整哈希一致。

验证包通过[驱动对照](../../tests/test_candidate_images.py)后，可设置 `BB_NATIVE_IMAGE_LIMIT=1` 并指定包内 `BB_CHROME`。只处理正阈值，媒体拦截仍走 CDP。驱动核对可执行文件摘要，不匹配时在清理环境前返回 `native_image_limit_unavailable`。设回 `0` 使用 CDP。

首条命令仅编译对象并回退。其余命令用回环 SVG 验证。`measure_images` 轮换默认、CDP 和原生拦截，统计加载耗时与服务器正文写入量。写入量不等于客户端接收量。`--executable` 可对照原版与 CDP。

[自编译 Chromium 159.0.8154.112 · Linux x64](https://github.com/luolongfei/BoringBrowser/actions/runs/52743869739) 通过驱动与边界测试。阈值 1 KiB。每 5 ms 写 4 KiB。每组 6 轮，36 轮均成功。下表为中位数。

| SVG 负载 | 模式 | 耗时 | 服务器写入 | 进程树 PSS | CPU 时间 |
| --- | --- | ---: | ---: | ---: | ---: |
| 32 × 512 B | 默认 | 93.50 ms | 16 KiB | 509.42 MiB | 290 ms |
| 32 × 512 B | CDP | 110.90 ms | 16 KiB | 510.97 MiB | 330 ms |
| 32 × 512 B | 原生 | 95.10 ms | 16 KiB | 509.54 MiB | 285 ms |
| 8 × 128 KiB | 默认 | 336.65 ms | 1,024 KiB | 516.18 MiB | 180 ms |
| 8 × 128 KiB | CDP | 14.15 ms | 44 KiB | 511.89 MiB | 40 ms |
| 8 × 128 KiB | 原生 | 19.10 ms | 120 KiB | 510.47 MiB | 30 ms |

小图放行时原生更快。大图拦截时 CDP 更早结束，服务器写入更少。保持 CDP 默认值。未观察到稳定的内存优势。

Chromium 161.0.8219.4 · Linux arm64 容器 · 同一阈值。每组 6 轮，全通过。

| SVG 负载 | 模式 | 耗时 | 正文写入 | 进程树 PSS | CPU 时间 |
| --- | --- | ---: | ---: | ---: | ---: |
| 32 × 512 B | 默认 | 21.5 ms | 16 KiB | 280.1 MiB | 105 ms |
| 32 × 512 B | CDP | 36.9 ms | 16 KiB | 279.4 MiB | 130 ms |
| 8 × 128 KiB | 默认 | 373.6 ms | 1,024 KiB | 288.4 MiB | 105 ms |
| 8 × 128 KiB | CDP | 6.1 ms | 32 KiB | 281.3 MiB | 5 ms |

# 0001 · 页面预测加载

[补丁](0001-default-no-preloading.patch)仅改变[注册默认值](https://chromium.googlesource.com/chromium/src/+/320e043c27115e490236803d38a3bac84239eff5/chrome/browser/preloading/preloading_prefs.cc)，保留显式偏好和管理策略。**暂不启用**，点击预测目标时等待更久。

## 编译

[Chromium 159 · Linux x64](https://github.com/luolongfei/BoringBrowser/actions/runs/52688691116) 的 `preloading_prefs.o` 在应用补丁后 SHA-256 前缀从 `a8e084b06098` 变为 `83520a276f6c`，回退后完整哈希一致。

```sh
bash core/build.sh --prepare
python3 core/ci/v8_profile.py
bash core/build.sh --probe
```

## 行为

Chromium 161.0.8219.4 · macOS arm64 · 本机回环站点。每组 5 轮，45 次均成功。使用同一可执行文件分别测试默认、标准和关闭偏好。候选页响应体 64 KiB，固定延迟 80 ms。

| 场景 | 默认 | 标准 | 关闭 |
| --- | ---: | ---: | ---: |
| 停留后离开，候选页请求数 | 5 | 5 | 0 |
| 点击候选链接，就绪中位数 | 110 ms | 98 ms | 188 ms |
| 点击其他链接，就绪中位数 | 193 ms | 183 ms | 205 ms |

```sh
python -m playwright install --no-shell chromium
python -m core.experiments.measure_preloading --rounds 5 > preloading.jsonl
```

`BB_CHROME` 可指定完整 Chromium。上线前须在 Linux 上对比原版与补丁版的请求量、PSS、CPU 和导航耗时，复测显式偏好、管理策略和表单提交。
