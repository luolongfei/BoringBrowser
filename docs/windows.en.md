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

### Memory including the driver

Same x64 samples, in MiB. Each round includes the browser trees, Python and Playwright. Headed runs also include one shared Xvfb. Values are medians of four per-round totals, excluding the console and container file cache.

| Instances | Headed idle | Headed active | Headless idle | Headless active |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 620.94 | 646.19 | 523.46 | 547.40 |
| 4 | 1078.27 | 1168.44 | 922.09 | 1015.32 |
| 8 | 1674.73 | 1850.02 | 1434.60 | 1621.31 |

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

## [Chromium 159.0.8154.112 after closing tabs](https://github.com/luolongfei/BoringBrowser/actions/runs/52877243499)

BoringBrowser 0.3.14 on Linux x64, one headed window under Xvfb. The [offline test](../tools/page_lifetime.py) opened and closed 12 tabs in sequence, each with 200 rows. Every sample had only the original tab open, with the form input intact.

| Tabs closed | Processes | PSS (MiB) | CPU during sample (%) | Sample (ms) |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 10 | 545.98 | 17.93 | 502 |
| 1 | 10 | 550.19 | 11.97 | 501 |
| 4 | 10 | 554.66 | 17.95 | 502 |
| 8 | 10 | 556.92 | 11.97 | 501 |
| 12 | 10 | 557.75 | 9.97 | 501 |

Final PSS was 11.77 MiB above the first sample. Opening, loading, checking and closing a tab took 100.99 ms at the median and 106.07 ms at P95, the slowest of 12 cycles.

Only the browser process tree is included. CPU was sampled with just the original tab open. One busy logical core is 100%. One run cannot establish a long-term trend. The Chromium 161 figures above use a different workload.

[Candidate checks](../core/ci/check_candidate.sh#L29-L30) generate `page-lifetime.json` automatically.

## Reproduce the mode and tab benchmarks

Run as a non-root user on Linux with full Chromium, Xvfb and project dependencies. [CI](../.github/workflows/docker.yml) with `measure` enabled runs in an isolated container and uploads `linux-x64-full-chromium-metrics`.

```sh
export BB_TEST_DESKTOP=1
xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' \
  python -m tools.headed_benchmark --mode both --counts 1 4 8 --rounds 4 --seconds 5 > windows.jsonl
xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' \
  python -m tools.tab_benchmark --counts 1 5 10 --rounds 3 --seconds 5 > tabs.jsonl
```
