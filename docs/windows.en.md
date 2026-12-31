# Headed and headless Chromium

**English** · [简体中文](windows.md) · [Other benchmarks](benchmark.en.md)

Linux, full Chromium 161.0.8219.4, Playwright 1.66.1. Both modes use the same binary on each architecture. Xvfb runs at 1600 × 1000. The benchmark fixes the viewport at 1280 × 720, resizing the outer window as needed in headed mode. Idle pages use `about:blank`. Active pages refresh 200 rows every 100 ms for five seconds.

All 208 launches per architecture succeeded over four alternating rounds. Tables show median totals for browser trees in MiB PSS. One busy core is 100%. Ready P95 is the median of the slowest active instance in each round.

## [Linux x64](https://github.com/luolongfei/BoringBrowser/actions/runs/52764431623)

| Instances | Mode | Idle PSS | Active PSS | Active CPU | Ready P95 (ms) |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | Headed | 388.34 | 409.94 | 5.10% | 450 |
| 1 | Headless | 345.62 | 366.13 | 4.80% | 398 |
| 4 | Headed | 854.83 | 941.99 | 24.48% | 1406 |
| 4 | Headless | 742.09 | 829.97 | 22.58% | 1192 |
| 8 | Headed | 1444.41 | 1612.99 | 55.31% | 2855 |
| 8 | Headless | 1251.49 | 1427.26 | 49.12% | 2461 |

## Linux ARM64

| Instances | Mode | Idle PSS | Active PSS | Active CPU | Ready P95 (ms) |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | Headed | 390.67 | 411.18 | 10.79% | 364 |
| 1 | Headless | 347.05 | 370.34 | 11.68% | 272 |
| 4 | Headed | 847.91 | 939.01 | 44.72% | 905 |
| 4 | Headless | 733.68 | 835.67 | 50.55% | 757 |
| 8 | Headed | 1446.35 | 1608.17 | 78.97% | 1473 |
| 8 | Headless | 1260.30 | 1444.59 | 79.11% | 1365 |

Eight active windows including the driver and one Xvfb used about 1,850 MiB on x64 and 1,823 MiB on ARM64. These paired medians exclude the console and container file cache. Measure the shipping Headless Shell and custom kernels separately.

## One window

At 1, 5 and 10 tabs, median browser PSS across three rounds was 411.37, 476.29 and 550.50 MiB on x64 and 410.50, 481.27 and 562.50 MiB on ARM64. Each tab holds 200 rows. Only the foreground tab updates. The X11 window title identifies it because [Playwright](https://playwright.dev/docs/pages#multiple-pages) can make several pages report themselves visible.

## Reproduce

Run as a non-root user on Linux with full Chromium, Xvfb and project dependencies. [CI](../.github/workflows/docker.yml) with `measure` enabled runs in an isolated container and uploads `linux-x64-full-chromium-metrics`.

```sh
export BB_TEST_DESKTOP=1
xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' \
  python -m tools.headed_benchmark --mode both --counts 1 4 8 --rounds 4 --seconds 5 > windows.jsonl
xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' \
  python -m tools.tab_benchmark --counts 1 5 10 --rounds 3 --seconds 5 > tabs.jsonl
```
