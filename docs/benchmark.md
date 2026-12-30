# Linux 浏览器基准

[English](benchmark.en.md) · **简体中文** · [运行记录](https://github.com/luolongfei/BoringBrowser/actions/runs/52700892043) · [源码](https://github.com/luolongfei/BoringBrowser/tree/04a130b)

Linux x64，4 个逻辑 CPU，Playwright 1.66.1。每实例独立进程、固定视口。离线页面每 100 毫秒更新 200 行，采样 5 秒。容器跑 3 轮取中位数，宿主机跑 1 轮。

| 浏览器 | 实例 | 成功 / 尝试 | 合计 PSS (MiB) | CPU | 启动 P95 (ms) | 就绪 P95 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Headless Shell 161 · Docker | 1 | 3 / 3 | 206.94 | 5.00% | 105 | 154 |
| Headless Shell 161 · Docker | 4 | 12 / 12 | 437.89 | 21.97% | 331 | 407 |
| Headless Shell 161 · Docker | 8 | 24 / 24 | 735.14 | 41.54% | 609 | 800 |
| Chrome 158 · 宿主机 | 1 | 1 / 1 | 378.13 | 3.39% | 270 | 315 |
| Chrome 158 · 宿主机 | 4 | 4 / 4 | 914.32 | 17.96% | 760 | 882 |
| Chrome 158 · 宿主机 | 8 | 8 / 8 | 1625.69 | 38.53% | 1507 | 1655 |

- PSS 为采样末浏览器进程树合计，不含驱动和后台。CPU 按单核 100% 计。缺测记作 `null`。
- 每轮最多 8 个实例，P95 等于该轮最慢值。两组版本不同，不能计算优化比例或推算业务容量。
- **空闲回收** · 含 Python 的驱动进程树测 3 轮。最后一个浏览器关闭后，回收控制进程释放 PSS 的中位数为 132.25 MiB。再次启动至就绪中位数 447 ms。测试阈值 1 秒，服务默认 60 秒。
- **重复启动** · 5 轮共 25 次任务均成功，常驻复用 4 次，实际启动和关闭各 21 次。

## 复测

```sh
python -m tools.benchmark --counts 1 4 8 --seconds 5 --rounds 3
python -m tools.soak --count 4 --rounds 5 --seconds 3
python -m tools.idle_benchmark --rounds 3 --idle-seconds 1
```

使用非 root 账户并保留沙箱。通过 `BB_CHROME` 指定对照版本，保持机器、参数和负载一致。[历史 ARM64 记录](https://github.com/luolongfei/BoringBrowser/blob/e677605/docs/benchmark.md)
