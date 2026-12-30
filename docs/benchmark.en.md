# Linux benchmarks

**English** · [简体中文](benchmark.md) · [Run](https://github.com/luolongfei/BoringBrowser/actions/runs/52721231343) · [Source](https://github.com/luolongfei/BoringBrowser/tree/e77bc96)

Linux x64, 4 logical CPUs, Playwright 1.66.1. Each instance has a separate process tree and fixed viewport. An offline page updates 200 rows every 100 ms for 5 seconds. Docker results are medians of three rounds. Host Chrome ran once.

| Browser | Instances | Passed / attempted | Total PSS (MiB) | CPU | Launch P95 (ms) | Ready P95 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Headless Shell 161 · Docker | 1 | 3 / 3 | 216.80 | 4.99% | 130 | 179 |
| Headless Shell 161 · Docker | 4 | 12 / 12 | 444.24 | 19.57% | 387 | 466 |
| Headless Shell 161 · Docker | 8 | 24 / 24 | 742.76 | 43.92% | 720 | 929 |
| Chrome 158 · host | 1 | 1 / 1 | 379.08 | 4.99% | 289 | 349 |
| Chrome 158 · host | 4 | 4 / 4 | 924.96 | 19.95% | 881 | 964 |
| Chrome 158 · host | 8 | 8 / 8 | 1620.81 | 38.89% | 1603 | 1752 |

- PSS covers browser trees at the end of sampling, excluding the driver and console. CPU uses 100% per core. Missing readings are `null`.
- At most eight samples per round make P95 the slowest observation. Different browser versions preclude a savings estimate. Real workloads need separate capacity tests.
- **Idle release** · Across three rounds the driver tree, including Python, released a median 131.41 MiB PSS after the last browser closed. Median relaunch to ready took 498 ms. The test used a 1 s timeout. The service defaults to 60 s.
- **Reuse** · All 25 tasks passed in five rounds. Four resident reuses, 21 launches and 21 closes.

## Reproduce

```sh
python -m tools.benchmark --counts 1 4 8 --seconds 5 --rounds 3
python -m tools.soak --count 4 --rounds 5 --seconds 3
python -m tools.idle_benchmark --rounds 3 --idle-seconds 1
python -m tools.controller_benchmark --count 1 --rounds 4
```

The controller test alternates default and compact mode. Each browser reads 200 rows 180 times and captures three JPEGs. Total PSS includes the driver and browser. Controller PSS is shared across instances.

Run as a non-root user with the sandbox enabled. Set `BB_CHROME` to compare builds on the same machine with identical flags and workloads.
