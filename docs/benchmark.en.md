# Linux benchmarks

**English** · [简体中文](benchmark.md) · [Run](https://github.com/luolongfei/BoringBrowser/actions/runs/52700892043) · [Source](https://github.com/luolongfei/BoringBrowser/tree/04a130b)

Linux x64, 4 logical CPUs, Playwright 1.66.1. Each instance has a separate process tree and fixed viewport. An offline page updates 200 rows every 100 ms for 5 seconds. Docker results are medians of three rounds. Host Chrome ran once.

| Browser | Instances | Passed / attempted | Total PSS (MiB) | CPU | Launch P95 (ms) | Ready P95 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Headless Shell 161 · Docker | 1 | 3 / 3 | 206.94 | 5.00% | 105 | 154 |
| Headless Shell 161 · Docker | 4 | 12 / 12 | 437.89 | 21.97% | 331 | 407 |
| Headless Shell 161 · Docker | 8 | 24 / 24 | 735.14 | 41.54% | 609 | 800 |
| Chrome 158 · host | 1 | 1 / 1 | 378.13 | 3.39% | 270 | 315 |
| Chrome 158 · host | 4 | 4 / 4 | 914.32 | 17.96% | 760 | 882 |
| Chrome 158 · host | 8 | 8 / 8 | 1625.69 | 38.53% | 1507 | 1655 |

- PSS covers browser trees at the end of sampling, excluding the driver and console. CPU uses 100% per core. Missing readings are `null`.
- At most eight samples per round make P95 the slowest observation. Different browser versions preclude a savings estimate. Real workloads need separate capacity tests.
- **Idle release** · Across three rounds the driver tree, including Python, released a median 132.25 MiB PSS after the last browser closed. Median relaunch to ready took 447 ms. The test used a 1 s timeout. The service defaults to 60 s.
- **Reuse** · All 25 tasks passed in five rounds. Four resident reuses, 21 launches and 21 closes.

## Reproduce

```sh
python -m tools.benchmark --counts 1 4 8 --seconds 5 --rounds 3
python -m tools.soak --count 4 --rounds 5 --seconds 3
python -m tools.idle_benchmark --rounds 3 --idle-seconds 1
```

Run as a non-root user with the sandbox enabled. Set `BB_CHROME` to compare builds on the same machine with identical flags and workloads.
