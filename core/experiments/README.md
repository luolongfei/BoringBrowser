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

Chromium 161.0.8219.4 · Linux arm64 容器 · 1 KiB 阈值。每组 6 轮，全通过。回环服务器每 5 ms 写 4 KiB。下表为中位数，原生补丁尚未实测。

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
