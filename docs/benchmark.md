# Linux 浏览器基准

[English](benchmark.en.md) · **简体中文** · [运行记录](https://github.com/luolongfei/BoringBrowser/actions/runs/52706384734) · [源码](https://github.com/luolongfei/BoringBrowser/tree/267a3cf)

Linux x64，4 个逻辑 CPU，Playwright 1.66.1。每实例独立进程、固定视口。离线页面每 100 毫秒更新 200 行，采样 5 秒。容器跑 3 轮取中位数，宿主机跑 1 轮。

| 浏览器 | 实例 | 成功 / 尝试 | 合计 PSS (MiB) | CPU | 启动 P95 (ms) | 就绪 P95 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Headless Shell 161 · Docker | 1 | 3 / 3 | 207.07 | 3.80% | 102 | 143 |
| Headless Shell 161 · Docker | 4 | 12 / 12 | 437.25 | 14.99% | 302 | 366 |
| Headless Shell 161 · Docker | 8 | 24 / 24 | 735.23 | 31.95% | 604 | 731 |
| Chrome 158 · 宿主机 | 1 | 1 / 1 | 379.49 | 5.98% | 353 | 421 |
| Chrome 158 · 宿主机 | 4 | 4 / 4 | 915.94 | 22.74% | 883 | 1058 |
| Chrome 158 · 宿主机 | 8 | 8 / 8 | 1616.96 | 48.68% | 1886 | 2012 |

- PSS 为采样末浏览器进程树合计，不含驱动和后台。CPU 按单核 100% 计。缺测记作 `null`。
- 每轮最多 8 个实例，P95 等于该轮最慢值。两组版本不同，不能计算优化比例或推算业务容量。
- **空闲回收** · 含 Python 的驱动进程树测 3 轮。最后一个浏览器关闭后，回收控制进程释放 PSS 的中位数为 130.60 MiB。再次启动至就绪中位数 379 ms。测试阈值 1 秒，服务默认 60 秒。
- **重复启动** · 5 轮共 25 次任务均成功，常驻复用 4 次，实际启动和关闭各 21 次。

## 复测

```sh
python -m tools.benchmark --counts 1 4 8 --seconds 5 --rounds 3
python -m tools.soak --count 4 --rounds 5 --seconds 3
python -m tools.idle_benchmark --rounds 3 --idle-seconds 1
```

使用非 root 账户并保留沙箱。通过 `BB_CHROME` 指定对照版本，保持机器、参数和负载一致。[历史 ARM64 记录](https://github.com/luolongfei/BoringBrowser/blob/e677605/docs/benchmark.md)
