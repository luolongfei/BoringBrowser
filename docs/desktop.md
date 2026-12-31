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

`POST /alldisplays` takes `{}`. A group key requires a running window it can access. A full-scope key or a local driver can also query the local X11 display before opening a window. This needs `xrandr`, `xprop` and `xdpyinfo` in `/usr/bin` (Debian packages `x11-xserver-utils` and `x11-utils`).

`POST /alldisplays` 传 `{}`。分组密钥须有本组正在运行的桌面窗口。全范围密钥和本地驱动可在开窗前查询本机 X11，需安装上述工具。只读取当前显示器配置，不启动浏览器。

| Source · 来源 | Coordinates · 坐标 | Limits · 限制 |
| --- | --- | --- |
| `x11` | X11 root pixels · 根窗口像素 | `scaleFactor=1`. Work area from EWMH when available. 无窗口管理器时使用整屏。 |
| `cdp` | Chromium logical pixels · 浏览器逻辑像素 | Reads the live screen without invoking X11 utilities. 直接读取窗口所在浏览器的显示器信息。 |

Refresh IDs after a display or scaling change. Unknown refresh rate or component depth returns `0`. Unavailable color space and sensors return `unknown`.

显示器编号仅在本次驱动运行期间有效。切换来源时，只有坐标系和布局能唯一对应才沿用新绑定的编号。屏幕或缩放变化后重新查询。未知刷新率和分量色深返回 `0`，未知色域及传感器能力返回 `unknown`。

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

Use `startX` and `startY` relative to the work area. With `screenId`, an origin that cannot fit locally can use absolute desktop coordinates. Minimum size is 500 × 200. The driver verifies every window and attempts rollback on failure. Inspect windows manually after `layout_restore_failed`.

坐标优先相对工作区左上角。指定 `screenId` 且起点按相对坐标放不下时，按桌面绝对坐标解释。最小尺寸为 500 × 200。每个运行环境只移动默认上下文第一页所属的普通窗口。移动后逐一核对，失败时尝试还原。遇到 `layout_restore_failed` 应人工核对位置。
