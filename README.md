# BoringBrowser · 无聊浏览器

[![运行时测试](https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml/badge.svg)](https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml)
[![Docker 集成测试](https://github.com/luolongfei/BoringBrowser/actions/workflows/docker.yml/badge.svg)](https://github.com/luolongfei/BoringBrowser/actions/workflows/docker.yml)

BoringBrowser 让程序直接启动相互隔离的 Chromium 实例，也可以让多台机器通过 HTTP 申请实例，再用 CDP 操作页面。仅在需要查看或接管任务时启用 Web 后台。

**开发预览版** · Linux x64 优先。默认运行 Playwright 提供的 Chromium Headless Shell。完整 Chromium 源码构建单独验证，日常桌面浏览和扩展仍在验收范围内。当前随机设置只选择标准测试视口，保留浏览器的自动化标识。请仅用于自有或获准测试的页面。

[部署与恢复](docs/deployment.md) · [Python 和 HTTP 接口](docs/api.md) · [TypeScript](sdk/node/README.md) · [比特浏览器兼容清单](docs/bitbrowser-api-compatibility.md) · [功能裁剪](docs/feature-matrix.md) · [资源基准](docs/benchmark.md)

## 用 Python 启动第一个实例

在仓库根目录用非 root 账户执行。推荐 Python 3.12 和 C++17 编译器。Linux 首次安装浏览器可能需要管理员权限安装系统库。此例不依赖 HTTP 服务、Web 后台或外部网站。

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -c deploy/constraints.txt -e '.[test]'
python -m playwright install --with-deps --only-shell chromium
```

```python
import asyncio
from boringbrowser import Driver

async def main():
    async with Driver() as driver:
        async with await driver.launch() as session:
            await session.page.set_content("<h1>Ready</h1>")
            print(await session.page.inner_text("h1"))

asyncio.run(main())
```

| 模式 | 任务结束时 | 下次启动 |
| --- | --- | --- |
| `temporary` 临时 | 关闭进程，清理临时目录 | 使用新目录，默认重新抽取视口 |
| `persistent` 按需持久化 | 关闭进程，保留用户目录 | 恢复环境，默认固定视口 |
| `resident` 常驻 | 保留进程和页面，客户端可断开 | 通过 `connect` 接回，默认固定视口 |

独立实例各有浏览器进程树。一个环境同时只允许一个实例，忙时立即报错或按调用方指定的时间等待。结束驱动会结束它管理的所有浏览器。SDK 参数只覆盖本次启动，环境配置保持原值。

## 多程序访问与人工操作

按[部署指南](docs/deployment.md)先生成独立的 API 密钥与管理员密码，再按需启动服务。

```sh
docker compose up -d --build --wait
docker compose --profile admin up -d --build --wait admin
```

- 驱动持有进程、锁和 CDP 连接，默认通过 8830 提供一次性连接票据对应的 WebSocket。独立 HTTP API 监听 8831。重启 HTTP 服务时，已经建立的 CDP 连接可继续执行页面操作。
- 可选[管理后台](http://127.0.0.1:8832/)只支持 Docker 部署，使用单管理员登录。可按分组管理环境、配置代理和启动网址、导入导出 Cookie、查看页面和请求人工接管。接管需要脚本在安全位置调用 `checkpoint()`。
- 实例和上下文可分别配置 HTTP、SOCKS5 代理及用户名密码。SOCKS5 认证使用[进程内适配器和自研 C++17 组件](core/native/README.md)，无需 Xray。该组件尚未合入 Chromium 网络栈。
- 三个端口默认只绑定本机。API 密钥按组授权，禁止将调试地址、认证头和 Cookie 写入日志或暴露在公网。

## 构建与验证

```sh
python -m pytest -q
npm --prefix sdk/node ci && npm --prefix sdk/node run build
PYTHON="$PWD/.venv/bin/python" node sdk/node/test.mjs
npm --prefix frontend ci && npm --prefix frontend run build
python tools/docker_smoke.py
```

最后一项需要 Docker Compose v2 和空闲的 8830 至 8832 端口。它建立单独的临时项目，验证管理认证、比特接口打开窗口、API 停机期间的 CDP 操作以及恢复后的页面状态，随后清理测试资源。CI 与镜像的 Python 依赖约束由 `uv export --frozen --extra test --no-emit-project --no-hashes --no-annotate --no-header > deploy/constraints.txt` 生成。

[内核流水线](.github/workflows/chromium.yml)使用固定的[源码版本](core/revisions.env)试编 Linux 完整 `chrome` 目标。参见[构建说明](core/README.md)和[候选 C++ 实验](core/experiments/README.md)。未测出收益的补丁默认禁用。自研代码采用 [GPL-3.0-only](LICENSE)，Chromium 及第三方依赖各自保留许可，详见[第三方声明](deploy/NOTICE.md)。
