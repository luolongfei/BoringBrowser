# Desktop · 桌面浏览

Requires a graphical session and [BoringBrowser](../README.md).

需图形桌面并已安装 [BoringBrowser](../README.zh-CN.md)。

```sh
python -m playwright install --no-shell chromium
boringbrowser open
boringbrowser open --profile work https://example.org
boringbrowser open --temporary
boringbrowser open --extension /absolute/path/to/extension
```

| Option | English | 简体中文 |
| --- | --- | --- |
| `--profile NAME` | Reuse a profile. Default is `default`. | 同名复用，默认 `default` |
| `--temporary` | Discard on exit. Excludes `--profile`. | 退出清理，和 `--profile` 互斥 |
| `--data DIR` | Private directory (0700). Ignores `BB_DATA`. | 独立数据目录（0700），忽略 `BB_DATA` |
| `--extension DIR` | Trusted, unpacked MV3 only. Repeat per extension. | 仅限可信的本地 MV3 扩展，多个目录分别指定 |

Default storage · 默认目录 `~/.local/share/boringbrowser/desktop`
