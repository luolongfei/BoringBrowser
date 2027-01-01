# Linux benchmarks

The [Chromium 159 candidate report](linux-performance.md) (Chinese) compares the release, optimized build, matching Chrome for Testing, and two other browsers on a single runner. It includes tab latency and rollback guidance.

**English** · [简体中文](benchmark.md) · [Headed and headless](windows.en.md) · [Run](https://github.com/luolongfei/BoringBrowser/actions/runs/52764431623) · [Source](https://github.com/luolongfei/BoringBrowser/tree/9ecf2fd)

Linux x64, 4 logical CPUs, Playwright 1.66.1. Each instance has a separate process tree and fixed viewport. An offline page updates 200 rows every 100 ms for 5 seconds. Docker results are medians of three rounds. Host Chrome ran once.

| Browser | Instances | Passed / attempted | Total PSS (MiB) | CPU | Launch P95 (ms) | Ready P95 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Headless Shell 161 · Docker | 1 | 3 / 3 | 216.68 | 3.60% | 124 | 173 |
| Headless Shell 161 · Docker | 4 | 12 / 12 | 444.93 | 17.78% | 359 | 462 |
| Headless Shell 161 · Docker | 8 | 24 / 24 | 743.14 | 38.54% | 686 | 876 |
| Chromium 159 · full headless | 1 | 3 / 3 | 514.87 | 11.59% | 344 | 403 |
| Chromium 159 · full headless | 4 | 12 / 12 | 1083.01 | 53.33% | 1493 | 1625 |
| Chromium 159 · full headless | 8 | 24 / 24 | 1963.86 | 121.17% | 3015 | 3338 |
| Chrome 158 · host | 1 | 1 / 1 | 379.58 | 4.59% | 231 | 272 |
| Chrome 158 · host | 4 | 4 / 4 | 925.77 | 19.16% | 739 | 792 |
| Chrome 158 · host | 8 | 8 / 8 | 1622.63 | 36.91% | 1269 | 1402 |

- [Custom Chromium 159.0.8154.112](https://github.com/luolongfei/BoringBrowser/actions/runs/52743869739) ran the full browser headless with the native image limit disabled. All 39 starts across three rounds returned complete readings.
- PSS covers browser trees at the end of sampling, excluding the driver and console. CPU uses 100% per core. Missing readings are `null`.
- At most eight samples per round make P95 the slowest observation. Different browser versions preclude a savings estimate. Real workloads need separate capacity tests.
- **Idle release** · Across three rounds the driver tree, including Python, released a median 132.27 MiB PSS after the last browser closed. Median relaunch to ready took 483 ms. The test used a 1 s timeout. The service defaults to 60 s.
- **Reuse** · All 25 tasks passed in five rounds. Four resident reuses, 21 launches and 21 closes.

## Shared controller

One instance per run. Four runs per mode in alternating order. Each run reads 200 rows 180 times and captures three JPEGs. Values are medians.

| BB_COMPACT_CONTROLLER | Controller PSS (MiB) | Total PSS with browser (MiB) | Total CPU time (ms) | Ready (ms) |
| --- | ---: | ---: | ---: | ---: |
| 0 (default) | 150.90 | 429.92 | 1040 | 470 |
| 1 | 129.34 | 406.52 | 1010 | 464 |

Instances share one controller. The memory difference applies once per driver.

## Reproduce

Run [Runtime CI](../.github/workflows/ci.yml) manually with `measure` enabled. Regular `pytest` runs skip live benchmarks marked `measure`. The `linux-x64-client-metrics` artifact covers the Python client and its children, excluding the driver and browsers.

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
