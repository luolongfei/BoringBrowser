# Linux benchmarks

**English** · [简体中文](benchmark.md) · [Headed and headless](windows.en.md) · [Run](https://github.com/luolongfei/BoringBrowser/actions/runs/52729993468) · [Source](https://github.com/luolongfei/BoringBrowser/tree/977d0c6)

Linux x64, 4 logical CPUs, Playwright 1.66.1. Each instance has a separate process tree and fixed viewport. An offline page updates 200 rows every 100 ms for 5 seconds. Docker results are medians of three rounds. Host Chrome ran once.

| Browser | Instances | Passed / attempted | Total PSS (MiB) | CPU | Launch P95 (ms) | Ready P95 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Headless Shell 161 · Docker | 1 | 3 / 3 | 216.58 | 4.20% | 104 | 148 |
| Headless Shell 161 · Docker | 4 | 12 / 12 | 443.63 | 15.98% | 284 | 377 |
| Headless Shell 161 · Docker | 8 | 24 / 24 | 741.68 | 38.54% | 573 | 720 |
| Chrome 158 · host | 1 | 1 / 1 | 380.64 | 5.39% | 343 | 421 |
| Chrome 158 · host | 4 | 4 / 4 | 926.09 | 21.95% | 992 | 1075 |
| Chrome 158 · host | 8 | 8 / 8 | 1621.98 | 47.86% | 1952 | 2088 |

- PSS covers browser trees at the end of sampling, excluding the driver and console. CPU uses 100% per core. Missing readings are `null`.
- At most eight samples per round make P95 the slowest observation. Different browser versions preclude a savings estimate. Real workloads need separate capacity tests.
- **Idle release** · Across three rounds the driver tree, including Python, released a median 130.85 MiB PSS after the last browser closed. Median relaunch to ready took 427 ms. The test used a 1 s timeout. The service defaults to 60 s.
- **Reuse** · All 25 tasks passed in five rounds. Four resident reuses, 21 launches and 21 closes.

## Shared controller

One instance per run. Four runs per mode in alternating order. Each run reads 200 rows 180 times and captures three JPEGs. Values are medians.

| BB_COMPACT_CONTROLLER | Controller PSS (MiB) | Total PSS with browser (MiB) | Total CPU time (ms) | Ready (ms) |
| --- | ---: | ---: | ---: | ---: |
| 0 (default) | 151.06 | 439.80 | 905 | 410 |
| 1 | 129.86 | 417.29 | 885 | 399 |

Instances share one controller. The memory difference applies once per driver.

## Reproduce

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

Run as a non-root user with the sandbox enabled. Set `BB_CHROME` to compare builds on the same machine with identical flags and workloads.
