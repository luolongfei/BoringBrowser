# Linux x64 downloads · 下载与发布

[GitHub Releases](https://github.com/luolongfei/BoringBrowser/releases) · [Release workflow](../.github/workflows/release.yml) · [Chromium builds](../core/README.md)

Choose one version. The Linux x86_64 preview includes a full Chromium build, the CPython 3.12 driver and a TypeScript SDK. No server is required for local use. Use a regular user with a working Chromium sandbox. Windows, macOS and ARM64 binaries are unavailable.

请在同一个版本页面下载文件。Linux x64 预览版包含自编的完整 Chromium、CPython 3.12 驱动和 TypeScript SDK。本地运行无需后台。使用支持 Chromium 沙箱的普通用户环境。目前没有 Windows、macOS 或 ARM64 二进制包。

## v0.3.15

Chromium stays at 159.0.8154.112. This build enables PGO, ThinLTO and CFI. To save memory at the cost of slower tab creation, set `BB_ON_DEMAND_RENDERER=1` before starting the driver. The default still prewarms renderers.

本版沿用 Chromium 159.0.8154.112，启用 PGO、ThinLTO 和 CFI。默认保留渲染进程预热。内存优先时，可在启动驱动前设置 `BB_ON_DEMAND_RENDERER=1`，代价是新标签页可能打开得更慢。[离线对照测试](linux-performance.md)使用候选构建，实际业务表现需按使用场景复测。

## Assets · 附件

| Asset · 附件 | Use · 用途 |
| --- | --- |
| `chromium-linux-amd64-*.tar.xz` | Full browser, resources and notices · 完整浏览器、资源和许可 |
| `boringbrowser-*.whl` + `constraints.txt` | Python driver, CLI and pinned dependencies · Python 驱动、命令行工具与依赖版本 |
| `boringbrowser-sdk-*.tgz` | Optional Node.js 20+ SDK · 可选 TypeScript 客户端 |
| `BoringBrowser-source.zip` + `LICENSE` | Matching application source, Compose and GPL license · 对应应用源码、部署配置与许可 |
| `chromium-source.zip` | Engine build revision, patch, project source, upstream pins, notices and test reports · 内核构建记录、补丁、项目源码、上游源码版本、许可及测试报告 |
| `SHA256SUMS` | Digests of the seven files above · 以上七个文件的摘要 |

## Install · 安装

Use a fresh directory for each version. Download all eight attachments in the browser or run the first command with GitHub CLI. Replace the example tag with the selected version. Run the rest in Bash. Stop if verification fails. Installing system libraries can require sudo.

每个版本使用新目录。用浏览器下载上表八个附件，或用第一行 GitHub CLI 命令下载，将示例标签换成所选版本。接着在 Bash 里执行其余命令。校验失败请停止。安装系统依赖可能需要 sudo。

```bash
gh release download v0.3.15 -R luolongfei/BoringBrowser
set -euo pipefail
sha256sum -c SHA256SUMS
umask 022
mkdir engine
tar -xJf chromium-linux-amd64-*.tar.xz -C engine
(cd engine && sha256sum -c SHA256SUMS)
python3.12 -m venv .venv
.venv/bin/python -m pip install -c constraints.txt ./*.whl
.venv/bin/python -m playwright install-deps chromium
export BB_CHROME="$PWD/engine/opt/chromium.org/chromium/chrome"
```

Keep `BB_CHROME` set in the driver process, including new terminals. On a Linux desktop run `.venv/bin/boringbrowser open --temporary` and check `chrome://version`. For headless automation, run the example below. The default installation in the README uses Playwright Headless Shell.

驱动进程需保留 `BB_CHROME`，换终端后重新执行最后一行。在 Linux 图形桌面运行 `.venv/bin/boringbrowser open --temporary`，通过 `chrome://version` 核对版本和路径。无界面自动化可执行下例。README 的默认安装使用 Playwright Headless Shell。

```bash
.venv/bin/python - <<'PY'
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

For Node.js, install the SDK with `npm install /absolute/path/to/boringbrowser-sdk-*.tgz` and follow the [SDK examples](../sdk/node/README.md). For Docker, extract the application source ZIP, set `BB_ENGINE_ROOT` to the absolute path of the extracted `engine` directory and run both Compose files from the source directory.

使用 Node.js 时在项目目录执行 `npm install /绝对路径/boringbrowser-sdk-*.tgz`。使用 Docker 时，完成内核解压和校验后可跳过本机安装驱动的步骤。以下命令从下载目录启动，需已安装 Docker Compose 和 Python 3.11+。在同一主机上为不同部署设置不同的 `COMPOSE_PROJECT_NAME`。

```bash
export BB_ENGINE_ROOT="$PWD/engine"
unzip -q BoringBrowser-source.zip
unzip -q chromium-source.zip -d chromium-build
cd BoringBrowser
python3 tools/verify_engine.py "$BB_ENGINE_ROOT" --report ../chromium-build/candidate.txt --manifest ../chromium-build/SHA256SUMS
[ -f .env ] || python3 tools/init_env.py
docker compose -f compose.yaml -f compose.candidate.yaml up -d --build --wait driver api
```

[Web console and credentials](deployment.en.md) · [管理后台与访问配置](deployment.md) · [Desktop / 桌面](desktop.md)

## Maintainers · 维护者

Push a new `vX.Y.Z` tag at a commit already on `main`. The workflow creates a prerelease for `v0.*` and a regular release starting at `v1.0.0`. Manual runs on `main` build and test without publishing. No package registry credentials are required.

1. 同步更新 `pyproject.toml`、`uv.lock`、前端与 Node SDK 的 `package.json` 和 `package-lock.json`。测试通过后将提交合入并推送到 `main`。
2. 在准备发布的提交上执行以下命令。版本从 Python 项目读取。推送新标签会直接触发公开发布。只演练时在 Actions 选择 **Release Linux x64 → Run workflow → main**，不会创建标签或 Release。
3. 在 [Actions](https://github.com/luolongfei/BoringBrowser/actions/workflows/release.yml) 查看测试、编译与附件校验。0.x 标为预发布，1.0.0 起为正式版。每次重建驱动和 SDK 并运行前端、Docker 和内核测试。只向 GitHub Releases 发布附件。

```bash
set -euo pipefail
tag=$(python3.12 -c 'import tomllib; print("v" + tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')
git tag "$tag" HEAD
git push origin "refs/tags/$tag"
```

工作流优先复用本仓库最近 100 条发布中构建输入匹配的内核，其次检查主分支最近一次成功的手动复验。核对原始构建提交、Chromium 和 depot_tools 版本、GN 参数、构建脚本、补丁、许可和归档摘要。找不到匹配产物时，在 GitHub 标准托管机上自动分片编译，原生图片限制补丁随包提供，默认关闭。完整构建仍受 GitHub 缓存余量和任务时限约束。

只有最后一个任务有发布写权限。上传草稿后比对附件清单、每个 SHA-256 和远端标签指向。测试、校验或上传失败时停止公开。网络中断可重跑失败任务。若已留有草稿，先检查其附件并仅处理本次未发布草稿。已发布版本不要移签或覆盖，回退时重新使用上一个版本的整套附件和独立解压目录。

### Design references · 流程参考

- [Camoucat](https://github.com/daijro/camoucat/blob/3181600ce1b7e279ca02c80d505f67f94406eca0/.github/workflows/release.yml) separates browser builds from package releases and matches them by source. 参考按源码变化复用内核和区分预览版的做法。
- [ungoogled-chromium-portablelinux](https://github.com/ungoogled-software/ungoogled-chromium-portablelinux/blob/ce17c04d895ea10bec896f9bad096842bae99fce/.github/workflows/build.yml) collects outputs after the build jobs finish. 参考标签触发、分段编译和统一上传附件。
- [CloakBrowser](https://github.com/CloakHQ/CloakBrowser/blob/07f4ba2ec5b97cb926ba9328652edf7dfb52e542/.github/workflows/publish.yml) checks SDK versions against the tag. 参考发布前跨语言版本校验。该文件仅说明客户端与镜像发布流程。
