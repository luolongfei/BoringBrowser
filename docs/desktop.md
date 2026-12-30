# Desktop · 桌面浏览

Requires a graphical session and [BoringBrowser](../README.md).

需图形桌面并已安装 [BoringBrowser](../README.zh-CN.md)。

```sh
python -m playwright install --no-shell chromium
boringbrowser open
boringbrowser open --profile work https://example.org
boringbrowser open --profile work --disk-cache-mib 64
boringbrowser open --temporary
boringbrowser open --extension /absolute/path/to/extension
```

| Option | English | 简体中文 |
| --- | --- | --- |
| `--profile NAME` | Reuse a profile. Default is `default`. | 同名复用，默认 `default` |
| `--temporary` | Discard on exit. Excludes `--profile`. | 退出清理，和 `--profile` 互斥 |
| `--data DIR` | Private directory (0700). Ignores `BB_DATA`. | 独立数据目录（0700），忽略 `BB_DATA` |
| `--disk-cache-mib N` | Suggest 1–2047 MiB to Chromium for this launch only. Actual disk use may exceed it. | 仅本次启动向 Chromium 建议 1–2047 MiB 的磁盘缓存大小。实际占用可能更高 |
| `--extension DIR` | Trusted, unpacked MV3 only. Repeat per extension. | 仅限可信的本地 MV3 扩展，多个目录分别指定 |

Default storage · 默认目录 `~/.local/share/boringbrowser/desktop`


## Window layout · 窗口排列

Linux X11 only. Start the [driver and API](deployment.en.md#standalone-driver-and-api) on `127.0.0.1` with `BB_DESKTOP=1` in both terminals. Leave `BB_CDP_URL` unset. Local Node clients inherit `BB_DESKTOP`. Send `headed: false` or Bit `args: ["--headless"]` for a headless instance.

仅支持 Linux X11。启动[驱动和 API](deployment.md) 前，两个终端均设置 `BB_DESKTOP=1`。保留本机默认地址，不设 `BB_CDP_URL`。独立 `open` 窗口及 Docker 管理后台不参与排列。

```python
# driver.launch(..., headed=True)
screens = await driver.displays()
layout = await driver.arrange_windows(flexible=True, screenId=screens[0]["id"])
```

| Method · 方法 | Options · 选项 |
| --- | --- |
| Python `arrange_windows` · Node `arrangeWindows` | `ids` or `seqlist`, `screenId`, `orderBy` |
| Grid · 宫格 | `type="box"`, `width`, `height`, `col`, optional `spaceX`, `spaceY` |
| Cascade · 斜排 | `type="diagonal"`, `width`, `height`, `offsetX`, `offsetY` |
| Fit · 适应工作区 | `flexible=True` |

Use `startX` and `startY` relative to the work area. Minimum window size is 500 × 200. One normal window per running profile. The driver checks the resulting bounds and attempts to restore them on failure.

坐标从工作区左上角算起，最小 500 × 200。每个运行环境只移动默认上下文中第一页所属的普通窗口。移动后核对尺寸，失败时尝试还原。
