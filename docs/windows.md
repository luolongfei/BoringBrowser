# 有界面与无头模式

[English](windows.en.md) · **简体中文** · [其他基准](benchmark.md)

Linux 完整 Chromium 161.0.8219.4，Playwright 1.66.1。每种架构用同一份程序对比两种模式。Xvfb 为 1600 × 1000。测试将网页视口固定为 1280 × 720，有界面模式按需调整窗口外框。空闲页为 `about:blank`，活动页每 100 毫秒更新 200 行，持续 5 秒。

每种架构交替测 4 轮，各 208 次启动全部成功。表中为浏览器进程树合计中位数，PSS 单位 MiB，单核满载为 100%。就绪 P95 取每轮最慢活动页的中位数。

## [Linux x64](https://github.com/luolongfei/BoringBrowser/actions/runs/52764431623)

| 实例 | 模式 | 空闲 PSS | 活动 PSS | 活动 CPU | 就绪 P95 (ms) |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | 有界面 | 388.34 | 409.94 | 5.10% | 450 |
| 1 | 无头 | 345.62 | 366.13 | 4.80% | 398 |
| 4 | 有界面 | 854.83 | 941.99 | 24.48% | 1406 |
| 4 | 无头 | 742.09 | 829.97 | 22.58% | 1192 |
| 8 | 有界面 | 1444.41 | 1612.99 | 55.31% | 2855 |
| 8 | 无头 | 1251.49 | 1427.26 | 49.12% | 2461 |

## Linux ARM64

| 实例 | 模式 | 空闲 PSS | 活动 PSS | 活动 CPU | 就绪 P95 (ms) |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | 有界面 | 390.67 | 411.18 | 10.79% | 364 |
| 1 | 无头 | 347.05 | 370.34 | 11.68% | 272 |
| 4 | 有界面 | 847.91 | 939.01 | 44.72% | 905 |
| 4 | 无头 | 733.68 | 835.67 | 50.55% | 757 |
| 8 | 有界面 | 1446.35 | 1608.17 | 78.97% | 1473 |
| 8 | 无头 | 1260.30 | 1444.59 | 79.11% | 1365 |

8 个活动窗口加驱动和共享 Xvfb，每轮相加后取中位数，x64 约 1850 MiB，ARM64 约 1823 MiB。未计入后台与容器文件缓存。部署用的 Headless Shell 和自编译内核需分别测量。

## 同一窗口

每轮从 1 个标签增至 5 个、10 个。每页保留 200 行，仅前台页刷新。3 轮浏览器 PSS 中位数，x64 依次为 411.37、476.29、550.50 MiB，ARM64 为 410.50、481.27、562.50 MiB。以 X11 窗口标题核对前台标签，[Playwright](https://playwright.dev/docs/pages#multiple-pages) 可能让多页自报可见。

## 复测

在装有完整 Chromium、Xvfb 和项目依赖的 Linux 测试环境中以非 root 账号运行。[CI](../.github/workflows/docker.yml) 手动勾选 `measure` 后使用隔离容器，产物为 `linux-x64-full-chromium-metrics`。

```sh
export BB_TEST_DESKTOP=1
xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' \
  python -m tools.headed_benchmark --mode both --counts 1 4 8 --rounds 4 --seconds 5 > windows.jsonl
xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' \
  python -m tools.tab_benchmark --counts 1 5 10 --rounds 3 --seconds 5 > tabs.jsonl
```
