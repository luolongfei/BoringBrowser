# Linux benchmarks

**English** · [简体中文](benchmark.md) · [Run](https://github.com/luolongfei/BoringBrowser/actions/runs/52706384734) · [Source](https://github.com/luolongfei/BoringBrowser/tree/267a3cf)

Linux x64, 4 logical CPUs, Playwright 1.66.1. Each instance has a separate process tree and fixed viewport. An offline page updates 200 rows every 100 ms for 5 seconds. Docker results are medians of three rounds. Host Chrome ran once.

| Browser | Instances | Passed / attempted | Total PSS (MiB) | CPU | Launch P95 (ms) | Ready P95 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Headless Shell 161 · Docker | 1 | 3 / 3 | 207.07 | 3.80% | 102 | 143 |
| Headless Shell 161 · Docker | 4 | 12 / 12 | 437.25 | 14.99% | 302 | 366 |
| Headless Shell 161 · Docker | 8 | 24 / 24 | 735.23 | 31.95% | 604 | 731 |
| Chrome 158 · host | 1 | 1 / 1 | 379.49 | 5.98% | 353 | 421 |
| Chrome 158 · host | 4 | 4 / 4 | 915.94 | 22.74% | 883 | 1058 |
| Chrome 158 · host | 8 | 8 / 8 | 1616.96 | 48.68% | 1886 | 2012 |

- PSS covers browser trees at the end of sampling, excluding the driver and console. CPU uses 100% per core. Missing readings are `null`.
- At most eight samples per round make P95 the slowest observation. Different browser versions preclude a savings estimate. Real workloads need separate capacity tests.
- **Idle release** · Across three rounds the driver tree, including Python, released a median 130.60 MiB PSS after the last browser closed. Median relaunch to ready took 379 ms. The test used a 1 s timeout. The service defaults to 60 s.
- **Reuse** · All 25 tasks passed in five rounds. Four resident reuses, 21 launches and 21 closes.

## Reproduce

```sh
python -m tools.benchmark --counts 1 4 8 --seconds 5 --rounds 3
python -m tools.soak --count 4 --rounds 5 --seconds 3
python -m tools.idle_benchmark --rounds 3 --idle-seconds 1
```

Run as a non-root user with the sandbox enabled. Set `BB_CHROME` to compare builds on the same machine with identical flags and workloads.
