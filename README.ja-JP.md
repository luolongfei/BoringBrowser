<div align="center">
  <img src="frontend/src/mark.svg" width="96" height="96" alt="マウスポインターを抱えて退屈そうに上を向くマーモット" />
  <h1>BoringBrowser</h1>
  <p><strong>Python、TypeScript、HTTP で独立した Chromium セッションを自動操作。必要なときは Web コンソールからページの操作を引き継げます。</strong></p>

  <p>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-GPL--3.0-2563eb?style=flat-square" alt="GPL-3.0" /></a>
    <img src="https://img.shields.io/badge/Platform-Linux_x64-475569?style=flat-square" alt="Linux x64" />
    <a href="https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml"><img src="https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml/badge.svg" alt="Runtime CI" /></a>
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

[Chromium とドライバーをダウンロード](https://github.com/luolongfei/BoringBrowser/releases) · [インストール](docs/releases.md)

## ローカルでブラウザを起動

一般ユーザーでリポジトリのルートディレクトリから実行します。サーバーは不要です。この例は独立した `Driver` で動作するヘッドレス構成のため、[ウィンドウを開く](docs/desktop.md)には Chromium 本体を追加でインストールしてください。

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

リポジトリのルートでドライバーと API を起動します。既存の `.env` はそのまま使います。

```sh
[ -f .env ] || python3 tools/init_env.py
docker compose config --quiet
docker compose up -d --build --wait driver api
docker compose ps
```

ドライバーの準備が整ったら、必要に応じて Web コンソールを起動します。

```sh
docker compose --profile admin up -d --build --no-deps --wait admin
```

| サービス | ローカルポート | 接続方法 |
| --- | ---: | --- |
| CDP | 8830 | 1 回限り有効な WebSocket URL |
| HTTP API | 8831 | プロファイルグループ単位で権限を設定した API キー |
| [Web コンソール](http://127.0.0.1:8832/) | 8832 | `BB_ADMIN_PASSWORD` |

[デスクトップ](docs/desktop.md) · [プロファイルエディター](docs/editor.en.md) · [デプロイ](docs/deployment.en.md) · [Python と HTTP](docs/api.en.md) · [TypeScript](sdk/node/README.md) · [BitBrowser との互換性](docs/bitbrowser-api-compatibility.md) · [ベンチマーク](docs/benchmark.en.md) · [Chromium のビルド](core/README.md) · [設計の参考資料](docs/engineering-references.en.md)
