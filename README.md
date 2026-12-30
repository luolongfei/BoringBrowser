<div align="center">
  <img src="frontend/src/mark.svg" width="96" height="96" alt="BoringBrowser" />
  <h1>BoringBrowser</h1>
  <p><strong>Automate isolated Chromium sessions with Python, TypeScript or HTTP. Take over a running page from the web console.</strong></p>

  <p>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-GPL--3.0-2563eb?style=flat-square" alt="GPL-3.0" /></a>
    <img src="https://img.shields.io/badge/Platform-Linux_x64-475569?style=flat-square" alt="Linux x64" />
    <a href="https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml"><img src="https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml/badge.svg" alt="Runtime CI" /></a>
    <a href="https://github.com/luolongfei/BoringBrowser/actions/workflows/docker.yml"><img src="https://github.com/luolongfei/BoringBrowser/actions/workflows/docker.yml/badge.svg" alt="Docker integration" /></a>
  </p>

  <p>
    <strong>English</strong> ·
    <a href="README.zh-CN.md">简体中文</a> ·
    <a href="README.zh-TW.md">繁體中文（台灣）</a> ·
    <a href="README.zh-HK.md">繁體中文（香港）</a> ·
    <a href="README.ja-JP.md">日本語</a> ·
    <a href="README.ko-KR.md">한국어</a>
  </p>
</div>

---

**Developer preview.** Linux x64 · Chromium Headless Shell · temporary, persistent and resident sessions · authenticated HTTP and SOCKS5 proxies.

## Local browser

Run from the repository root as a non-root user. No server required.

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

## Docker services

Run `init_env.py` once to create `.env`. The last command adds the optional console.

```sh
python3 tools/init_env.py
docker compose up -d --build --wait
docker compose --profile admin up -d --build --wait admin
```

| Service | Local port | Access |
| --- | ---: | --- |
| CDP | 8830 | Single-use WebSocket URL |
| HTTP API | 8831 | API key scoped to profile groups |
| [Web console](http://127.0.0.1:8832/) | 8832 | `BB_ADMIN_PASSWORD` |

[Desktop](docs/desktop.md) · [Deployment](docs/deployment.en.md) · [Python & HTTP](docs/api.en.md) · [TypeScript](sdk/node/README.md) · [BitBrowser compatibility](docs/bitbrowser-api-compatibility.md) · [Benchmarks](docs/benchmark.md) · [Chromium builds](core/README.md)
