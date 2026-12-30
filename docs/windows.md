# 有界面与无头模式

[English](windows.en.md) · **简体中文** · [其他基准](benchmark.md)

同一份完整 Chromium 161.0.8219.4，Playwright 1.66.1，Linux ARM64 容器，Xvfb 1600 × 1000。每个独立实例的网页视口均为 1280 × 720。空闲页为 `about:blank`，活动页每 100 毫秒更新 200 行，共 5 秒。

## 独立实例

4 轮交替运行，208 次启动全部成功。表中为各组浏览器进程树的合计中位数。内存单位为 MiB PSS，CPU 满一核为 100%。

| 实例 | 模式 | 空闲内存 | 活动内存 | 活动 CPU |
| ---: | --- | ---: | ---: | ---: |
| 1 | 有界面 | 390.67 | 411.18 | 10.79% |
| 1 | 无头 | 347.05 | 370.34 | 11.68% |
| 4 | 有界面 | 847.91 | 939.01 | 44.72% |
| 4 | 无头 | 733.68 | 835.67 | 50.55% |
| 8 | 有界面 | 1446.35 | 1608.17 | 78.97% |
| 8 | 无头 | 1260.30 | 1444.59 | 79.11% |

8 个活动窗口含驱动为 1789.85 MiB，共用的 Xvfb 另占 33.20 MiB。共享内存按进程比例分摊，单开内存不能乘以实例数。部署用的 Headless Shell 和自编译内核需分别测量。

## 同一窗口

每轮从 1 个标签增至 5 个、10 个。每页保留 200 行，仅前台页刷新。3 轮浏览器 PSS 中位数依次为 410.50、481.27、562.50 MiB。以 X11 窗口标题核对前台标签，[Playwright](https://playwright.dev/docs/pages#multiple-pages) 可能让多个页面同时自报可见。

## 复测

在装有完整 Chromium、Xvfb 和项目依赖的 Linux 测试环境中以非 root 账号运行。[CI](../.github/workflows/docker.yml) 使用隔离容器，产物为 `linux-x64-full-chromium-metrics`。

```sh
export BB_TEST_DESKTOP=1
xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' \
  python -m tools.headed_benchmark --mode both --counts 1 4 8 --rounds 4 --seconds 5 > windows.jsonl
xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' \
  python -m tools.tab_benchmark --counts 1 5 10 --rounds 3 --seconds 5 > tabs.jsonl
```
