<div align="center">
  <img src="frontend/src/mark.svg" width="96" height="96" alt="BoringBrowser" />
  <h1>BoringBrowser</h1>
  <p><strong>Python、TypeScript、HTTP で独立した Chromium セッションを自動操作。必要なときは Web コンソールからページの操作を引き継げます。</strong></p>

  <p>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-GPL--3.0-2563eb?style=flat-square" alt="GPL-3.0" /></a>
    <img src="https://img.shields.io/badge/Platform-Linux_x64-475569?style=flat-square" alt="Linux x64" />
    <a href="https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml"><img src="https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml/badge.svg" alt="Runtime CI" /></a>
    <a href="https://github.com/luolongfei/BoringBrowser/actions/workflows/docker.yml"><img src="https://github.com/luolongfei/BoringBrowser/actions/workflows/docker.yml/badge.svg" alt="Docker integration" /></a>
  </p>

  <p>
    <a href="README.md">English</a> ·
    <a href="README.zh-CN.md">简体中文</a> ·
    <a href="README.zh-TW.md">繁體中文（台灣）</a> ·
    <a href="README.zh-HK.md">繁體中文（香港）</a> ·
    <strong>日本語</strong> ·
    <a href="README.ko-KR.md">한국어</a>
  </p>
</div>

---

**開発者向けプレビュー版** · Linux x64 · Chromium Headless Shell · 一時・永続・常駐セッション · 認証付き HTTP / SOCKS5 プロキシ

## ローカルでブラウザを起動

一般ユーザーでリポジトリのルートディレクトリから実行します。サーバーは不要です。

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

## Docker でサービスを起動

初回のみ `init_env.py` を実行して `.env` を作成します。Web コンソールも使う場合は、最後のコマンドまで実行してください。

```sh
python3 tools/init_env.py
docker compose up -d --build --wait
docker compose --profile admin up -d --build --wait admin
```

| サービス | ローカルポート | 接続方法 |
| --- | ---: | --- |
| CDP | 8830 | 1 回限り有効な WebSocket URL |
| HTTP API | 8831 | プロファイルグループ単位で権限を設定した API キー |
| [Web コンソール](http://127.0.0.1:8832/) | 8832 | `BB_ADMIN_PASSWORD` |

[デスクトップ](docs/desktop.md) · [デプロイ](docs/deployment.en.md) · [Python と HTTP](docs/api.en.md) · [TypeScript](sdk/node/README.md) · [BitBrowser との互換性](docs/bitbrowser-api-compatibility.md) · [ベンチマーク](docs/benchmark.md) · [Chromium のビルド](core/README.md)
