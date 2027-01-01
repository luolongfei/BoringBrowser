# Linux 浏览器基准

[Chromium 159 性能候选版](linux-performance.md)单独记录同一托管机上的新旧内核、同版 Chrome 和两个开源浏览器对照，包括新标签页延迟与回退方法。

[English](benchmark.en.md) · **简体中文** · [有界面与无头](windows.md) · [运行记录](https://github.com/luolongfei/BoringBrowser/actions/runs/52764431623) · [源码](https://github.com/luolongfei/BoringBrowser/tree/9ecf2fd)

Linux x64，4 个逻辑 CPU，Playwright 1.66.1。每实例独立进程、固定视口。离线页面每 100 毫秒更新 200 行，采样 5 秒。容器跑 3 轮取中位数，宿主机跑 1 轮。

| 浏览器 | 实例 | 成功 / 尝试 | 合计 PSS (MiB) | CPU | 启动 P95 (ms) | 就绪 P95 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Headless Shell 161 · Docker | 1 | 3 / 3 | 216.68 | 3.60% | 124 | 173 |
| Headless Shell 161 · Docker | 4 | 12 / 12 | 444.93 | 17.78% | 359 | 462 |
| Headless Shell 161 · Docker | 8 | 24 / 24 | 743.14 | 38.54% | 686 | 876 |
| Chromium 159 · 完整内核无头 | 1 | 3 / 3 | 514.87 | 11.59% | 344 | 403 |
| Chromium 159 · 完整内核无头 | 4 | 12 / 12 | 1083.01 | 53.33% | 1493 | 1625 |
| Chromium 159 · 完整内核无头 | 8 | 24 / 24 | 1963.86 | 121.17% | 3015 | 3338 |
| Chrome 158 · 宿主机 | 1 | 1 / 1 | 379.58 | 4.59% | 231 | 272 |
| Chrome 158 · 宿主机 | 4 | 4 / 4 | 925.77 | 19.16% | 739 | 792 |
| Chrome 158 · 宿主机 | 8 | 8 / 8 | 1622.63 | 36.91% | 1269 | 1402 |

- [自编译 Chromium 159.0.8154.112](https://github.com/luolongfei/BoringBrowser/actions/runs/52743869739) 使用完整内核无头模式。原生图片限制关闭。三轮共 39 次启动，无缺测。
- PSS 为采样末浏览器进程树合计，不含驱动和后台。CPU 按单核 100% 计。缺测记作 `null`。
- 每轮最多 8 个实例，P95 等于该轮最慢值。各组版本不同，不能计算优化比例或推算业务容量。
- **空闲回收** · 含 Python 的驱动进程树测 3 轮。最后一个浏览器关闭后，回收控制进程释放 PSS 的中位数为 132.27 MiB。再次启动至就绪中位数 483 ms。测试阈值 1 秒，服务默认 60 秒。
- **重复启动** · 5 轮共 25 次任务均成功，常驻复用 4 次，实际启动和关闭各 21 次。

## 共享控制进程

同一容器、单实例，交替运行两种模式各 4 次。每轮回读 200 行文本 180 次，截图 3 次。下表为中位数。

| BB_COMPACT_CONTROLLER | 控制进程 PSS (MiB) | 含浏览器总 PSS (MiB) | 总 CPU 时间 (ms) | 就绪 (ms) |
| --- | ---: | ---: | ---: | ---: |
| 0（默认） | 150.90 | 429.92 | 1040 | 470 |
| 1 | 129.34 | 406.52 | 1010 | 464 |

控制进程由多个实例共享。内存差值不能按实例数相乘。

## 复测

在 [Runtime CI](../.github/workflows/ci.yml) 手动勾选 `measure`。托管机额外运行资源基准。日常 `pytest` 默认跳过标记为 `measure` 的实测用例。`linux-x64-client-metrics` 单独统计 Python 客户端及其子进程，占用不含驱动和浏览器。

```sh
python -m tools.benchmark --counts 1 4 8 --seconds 5 --rounds 3
python -m tools.soak --count 4 --rounds 5 --seconds 3
python -m tools.idle_benchmark --rounds 3 --idle-seconds 1
python -m tools.controller_benchmark --count 1 --rounds 4
for flag in 0 1 1 0; do
  BB_COMPACT_CONTROLLER=$flag python -m tools.resident_benchmark \
    --count 2 --cycles 3 --iterations 60 --interval 0.02
done
```

使用非 root 账户并保留沙箱。通过 `BB_CHROME` 指定对照版本，保持机器、参数和负载一致。[历史 ARM64 记录](https://github.com/luolongfei/BoringBrowser/blob/e677605/docs/benchmark.md)
