# Headed and headless Chromium

**English** · [简体中文](windows.md) · [Other benchmarks](benchmark.en.md)

Both modes use the same full Chromium 161.0.8219.4 binary with Playwright 1.66.1 in a Linux ARM64 container. Xvfb runs at 1600 × 1000. Each independent browser has a 1280 × 720 viewport. Idle pages show `about:blank`. Active pages update 200 rows every 100 ms for five seconds.

## Independent browsers

All 208 launches succeeded in four alternating rounds. Each row shows median totals across browser process trees. Memory is PSS in MiB. One busy core is 100%.

| Browsers | Mode | Idle memory | Active memory | Active CPU |
| ---: | --- | ---: | ---: | ---: |
| 1 | Headed | 390.67 | 411.18 | 10.79% |
| 1 | Headless | 347.05 | 370.34 | 11.68% |
| 4 | Headed | 847.91 | 939.01 | 44.72% |
| 4 | Headless | 733.68 | 835.67 | 50.55% |
| 8 | Headed | 1446.35 | 1608.17 | 78.97% |
| 8 | Headless | 1260.30 | 1444.59 | 79.11% |

Eight active windows used 1789.85 MiB including the driver. The shared Xvfb process used another 33.20 MiB. PSS apportions shared pages, so measure concurrency directly. Benchmark the shipping Headless Shell and custom builds separately.

## One window

Each run grows from 1 to 5 to 10 tabs. Each tab holds 200 rows. Only the foreground tab updates. Median browser PSS across three runs was 410.50, 481.27 and 562.50 MiB respectively. The X11 window title identifies the active tab. [Playwright](https://playwright.dev/docs/pages#multiple-pages) can make multiple pages report themselves visible.

## Reproduce

Run as a non-root user on Linux with full Chromium, Xvfb and project dependencies. [CI](../.github/workflows/docker.yml) runs in an isolated container and uploads `linux-x64-full-chromium-metrics`.

```sh
export BB_TEST_DESKTOP=1
xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' \
  python -m tools.headed_benchmark --mode both --counts 1 4 8 --rounds 4 --seconds 5 > windows.jsonl
xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' \
  python -m tools.tab_benchmark --counts 1 5 10 --rounds 3 --seconds 5 > tabs.jsonl
```
