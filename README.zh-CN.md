<div align="center">
  <img src="frontend/src/mark.svg" width="96" height="96" alt="BoringBrowser" />
  <h1>BoringBrowser</h1>
  <p><strong>无聊浏览器支持用 Python、TypeScript 或 HTTP 控制独立的 Chromium 实例，也可以从 Web 后台接管页面。</strong></p>

  <p>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-GPL--3.0-2563eb?style=flat-square" alt="GPL-3.0" /></a>
    <img src="https://img.shields.io/badge/Platform-Linux_x64-475569?style=flat-square" alt="Linux x64" />
    <a href="https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml"><img src="https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml/badge.svg" alt="Runtime CI" /></a>
    <a href="https://github.com/luolongfei/BoringBrowser/actions/workflows/docker.yml"><img src="https://github.com/luolongfei/BoringBrowser/actions/workflows/docker.yml/badge.svg" alt="Docker integration" /></a>
  </p>

  <p>
    <a href="README.md">English</a> ·
    <strong>简体中文</strong> ·
    <a href="README.zh-TW.md">繁體中文（台灣）</a> ·
    <a href="README.zh-HK.md">繁體中文（香港）</a> ·
    <a href="README.ja-JP.md">日本語</a> ·
    <a href="README.ko-KR.md">한국어</a>
  </p>
</div>

---

**开发预览版** · Linux x64 · Chromium Headless Shell · 临时、持久化、常驻三种模式 · HTTP 和 SOCKS5 代理认证

## 本地启动

在仓库根目录用非 root 账户执行，无需启动服务。

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -c deploy/constraints.txt -e .
python -m playwright install --with-deps --only-shell chromium

python - <<'PY'
import asyncio
from boringbrowser import Driver

async def main():
    async with Driver() as driver:
        async with await driver.launch() as session:
            await session.page.set_content("<h1>Ready</h1>")
            print(await session.page.inner_text("h1"))

asyncio.run(main())
PY
```

## Docker 部署

首次运行 `init_env.py` 生成 `.env`。需要管理后台时再执行最后一条命令。

```sh
python3 tools/init_env.py
docker compose up -d --build --wait
docker compose --profile admin up -d --build --wait admin
```

| 服务 | 本机端口 | 访问方式 |
| --- | ---: | --- |
| CDP | 8830 | 一次性 WebSocket 地址 |
| HTTP API | 8831 | 按环境分组授权的 API 密钥 |
| [管理后台](http://127.0.0.1:8832/) | 8832 | `BB_ADMIN_PASSWORD` |

[桌面浏览](docs/desktop.md) · [部署](docs/deployment.md) · [Python 和 HTTP](docs/api.md) · [TypeScript](sdk/node/README.md) · [比特接口兼容性](docs/bitbrowser-api-compatibility.md) · [资源实测](docs/benchmark.md) · [内核构建](core/README.md)
