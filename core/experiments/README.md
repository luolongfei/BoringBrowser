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
