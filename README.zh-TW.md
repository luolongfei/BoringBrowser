<div align="center">
  <img src="frontend/src/mark.svg" width="96" height="96" alt="BoringBrowser" />
  <h1>BoringBrowser</h1>
  <p><strong>無聊瀏覽器讓你透過 Python、TypeScript 或 HTTP 控制獨立的 Chromium 執行個體，也能從網頁後台接手操作。</strong></p>

  <p>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-GPL--3.0-2563eb?style=flat-square" alt="GPL-3.0" /></a>
    <img src="https://img.shields.io/badge/Platform-Linux_x64-475569?style=flat-square" alt="Linux x64" />
    <a href="https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml"><img src="https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml/badge.svg" alt="Runtime CI" /></a>
    <a href="https://github.com/luolongfei/BoringBrowser/actions/workflows/docker.yml"><img src="https://github.com/luolongfei/BoringBrowser/actions/workflows/docker.yml/badge.svg" alt="Docker integration" /></a>
  </p>

  <p>
    <a href="README.md">English</a> ·
    <a href="README.zh-CN.md">简体中文</a> ·
    <strong>繁體中文（台灣）</strong> ·
    <a href="README.zh-HK.md">繁體中文（香港）</a> ·
    <a href="README.ja-JP.md">日本語</a> ·
    <a href="README.ko-KR.md">한국어</a>
  </p>
</div>

---

**開發預覽版** · Linux x64 · Chromium Headless Shell · 臨時、持久化、常駐三種模式 · HTTP 與 SOCKS5 代理伺服器驗證

## 在本機啟動

以非 root 帳號在儲存庫根目錄執行，無須啟動服務。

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

首次執行 `init_env.py` 會建立 `.env`。需要管理後台時，再執行最後一道指令。

```sh
python3 tools/init_env.py
docker compose up -d --build --wait
docker compose --profile admin up -d --build --wait admin
```

| 服務 | 本機連接埠 | 存取方式 |
| --- | ---: | --- |
| CDP | 8830 | 一次性 WebSocket 網址 |
| HTTP API | 8831 | 依環境群組授權的 API 金鑰 |
| [管理後台](http://127.0.0.1:8832/) | 8832 | `BB_ADMIN_PASSWORD` |

[桌面瀏覽](docs/desktop.md) · [部署](docs/deployment.md) · [Python 與 HTTP](docs/api.md) · [TypeScript](sdk/node/README.md) · [比特瀏覽器 API 相容性](docs/bitbrowser-api-compatibility.md) · [資源用量實測](docs/benchmark.md) · [核心編譯](core/README.md)
