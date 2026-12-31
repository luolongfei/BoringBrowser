<div align="center">
  <img src="frontend/src/mark.svg" width="96" height="96" alt="마우스 포인터를 끌어안고 지루한 듯 눈을 위로 굴리는 마멋" />
  <h1>BoringBrowser</h1>
  <p><strong>Python, TypeScript 또는 HTTP로 서로 격리된 Chromium 세션을 자동화하세요. 필요할 때는 웹 콘솔에서 페이지 제어권을 넘겨받을 수 있습니다.</strong></p>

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
    <a href="README.ja-JP.md">日本語</a> ·
    <strong>한국어</strong>
  </p>
</div>

---

**개발자 프리뷰** · Linux x64 · Chromium Headless Shell · 임시·프로필 유지·상주 세션 · 인증을 지원하는 HTTP 및 SOCKS5 프록시

[Chromium 및 드라이버 다운로드](https://github.com/luolongfei/BoringBrowser/releases) · [설치 방법](docs/releases.md)

## 로컬에서 브라우저 실행

일반 사용자 계정으로 저장소 최상위 디렉터리에서 실행하세요. 별도의 서버는 필요하지 않습니다. 이 예제는 독립형 `Driver`로 창 없이 실행되며, [데스크톱 창을 열려면](docs/desktop.md) Chromium 전체 버전을 설치해야 합니다.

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

## Docker로 서비스 실행

저장소 루트에서 드라이버와 API를 시작합니다. 기존 `.env` 설정은 유지됩니다.

```sh
[ -f .env ] || python3 tools/init_env.py
docker compose config --quiet
docker compose up -d --build --wait driver api
docker compose ps
```

드라이버가 준비되면 필요에 따라 웹 콘솔을 시작하세요.

```sh
docker compose --profile admin up -d --build --no-deps --wait admin
```

| 서비스 | 로컬 포트 | 접속 방식 |
| --- | ---: | --- |
| CDP | 8830 | 일회용 WebSocket URL |
| HTTP API | 8831 | 프로필 그룹별로 권한을 지정한 API 키 |
| [웹 콘솔](http://127.0.0.1:8832/) | 8832 | `BB_ADMIN_PASSWORD` |

[데스크톱](docs/desktop.md) · [프로필 편집기](docs/editor.en.md) · [배포](docs/deployment.en.md) · [Python 및 HTTP](docs/api.en.md) · [TypeScript](sdk/node/README.md) · [BitBrowser 호환성](docs/bitbrowser-api-compatibility.md) · [벤치마크](docs/benchmark.en.md) · [Chromium 빌드](core/README.md) · [설계 참고 자료](docs/engineering-references.en.md)
