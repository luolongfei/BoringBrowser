# 0002 · 图片响应大小

[补丁](0002-image-response-limit.patch)默认关闭。开启时，在 Blink 解码前按 HTTP(S) 响应头拦截图片。`max_bytes` 为正整数。声明长度小于阈值、缺少有效长度或使用分块传输时放行。

```sh
BB_EXPERIMENT=image-limit bash core/build.sh --probe
python core/experiments/smoke_image_limit.py
python core/experiments/smoke_image_limit.py --patched /path/to/patched/chrome
python -m core.experiments.measure_images --patched /path/to/patched/chrome --rounds 6
```

首条命令仅编译对象并回退。其余命令用回环 SVG 验证。`measure_images` 轮换默认、CDP 和原生拦截，统计加载耗时与服务器正文写入量。写入量不等于客户端接收量。`--executable` 可对照原版与 CDP。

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
