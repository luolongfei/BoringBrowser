# Linux benchmarks

**English** · [简体中文](benchmark.md) · [Run](https://github.com/luolongfei/BoringBrowser/actions/runs/52690683475) · [Source](https://github.com/luolongfei/BoringBrowser/tree/e677605)

Linux x64, 4 logical CPUs, Playwright 1.66.1. Each instance has a separate process tree and fixed viewport. An offline page updates 200 rows every 100 ms for 5 seconds. Docker results are medians of three rounds. Host Chrome ran once.

| Browser | Instances | Passed / attempted | Total PSS (MiB) | CPU | Launch P95 (ms) | Ready P95 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Headless Shell 161 · Docker | 1 | 3 / 3 | 206.45 | 4.20% | 91 | 127 |
| Headless Shell 161 · Docker | 4 | 12 / 12 | 438.48 | 15.78% | 247 | 306 |
| Headless Shell 161 · Docker | 8 | 24 / 24 | 734.81 | 33.75% | 485 | 614 |
| Chrome 158 · host | 1 | 1 / 1 | 388.41 | 5.59% | 339 | 404 |
| Chrome 158 · host | 4 | 4 / 4 | 934.90 | 23.72% | 1066 | 1185 |
| Chrome 158 · host | 8 | 8 / 8 | 1636.39 | 54.01% | 2142 | 2223 |

- PSS covers browser trees at the end of sampling, excluding the driver and console. CPU uses 100% per core. Missing readings are `null`.
- At most eight samples per round make P95 the slowest observation. Different browser versions preclude a savings estimate. Real workloads need separate capacity tests.
- **Idle release** · Across three rounds the driver tree, including Python, released a median 130.29 MiB PSS after the last browser closed. Median relaunch to ready took 348 ms. The test used a 1 s timeout. The service defaults to 60 s.
- **Reuse** · All 25 tasks passed in five rounds. Four resident reuses, 21 launches and 21 closes.

## Reproduce

```sh
python -m tools.benchmark --counts 1 4 8 --seconds 5 --rounds 3
python -m tools.soak --count 4 --rounds 5 --seconds 3
python -m tools.idle_benchmark --rounds 3 --idle-seconds 1
```

Run as a non-root user with the sandbox enabled. Set `BB_CHROME` to compare builds on the same machine with identical flags and workloads.
