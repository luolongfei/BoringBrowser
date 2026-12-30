# 部署与恢复

本版使用 Playwright 提供的 Chromium headless shell。Linux x64 是目标平台，完整内核编译与容量验收单独记录。只使用本地 SDK 时可以跳过以下服务。

| 服务 | 默认宿主机地址 | 职责 |
| --- | --- | --- |
| `driver` | `127.0.0.1:8830` | 持有浏览器进程、环境锁和 CDP 控制连接 |
| `api` | `127.0.0.1:8831` | 接受自研 API 和比特兼容接口的 JSON POST 请求 |
| `admin` | `127.0.0.1:8832` | 可选的单管理员 Web 后台，仅用 Docker 部署 |

`api` 与 `admin` 分别通过私有 Unix 套接字访问驱动。只读挂载也能发起控制请求，切勿将 `run` 卷挂到其他服务。三个端口均不得暴露到公网。

## 用 Docker Compose 启动

在仓库根目录使用支持健康检查 `start_interval` 的 Docker Compose 与 Docker Engine。先确认 8830、8831 空闲，启用后台还需 8832。下面的首次配置生成两个不同的随机凭据，只允许程序管理未分组环境。已有 `.env` 时脚本拒绝覆盖。

```sh
python3 - <<'PY'
import json, os, secrets

keys = json.dumps({secrets.token_urlsafe(32): ["default"]})
fd = os.open(".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    f.write(f"BB_KEYS='{keys}'\n")
    f.write("BB_ADMIN_PASSWORD=" + secrets.token_urlsafe(32) + "\n")
PY
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
```

默认启动 `driver` 和 `api`。驱动先就绪，API 健康检查确认无密钥请求能得到预期的 401，后台检查首页是否可访问。需要人工操作时再运行下列命令。使用 `.env` 中的 `BB_ADMIN_PASSWORD` 登录 [管理后台](http://127.0.0.1:8832/)。通过本地受信任编辑器读取凭据，避免把文件内容或展开变量后的 Compose 配置贴进日志。

```sh
docker compose --profile admin up -d --build --wait admin
```

后台密码至少 16 个字符。重新登录会使旧登录失效，登录会话最长 8 小时。程序和后台分别认证。

示例的 [Compose 环境变量](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/) 会进入对应容器的运行配置。需要隔离密钥时，可在 Compose 覆盖文件中为驱动设置 `BB_KEYS_FILE`、为后台设置 `BB_ADMIN_PASSWORD_FILE`，分别挂载可读的 [Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/)，同时移除对应的明文环境变量。文件优先，密钥文件只放 JSON 对象，密码文件只放密码。

## API 权限与网络

- `BB_KEYS` 是从 API Key 到分组 ID 列表的 JSON 对象。每个 Key 至少 24 个 ASCII 字符。使用分组 ID，默认组为 `default`。仅当确实需要管理全部环境和分组时才把值设为字符串 `"*"`。空配置拒绝程序访问。
- 请求头使用 `X-Api-Key` 和 `Content-Type: application/json`。向 `/health` POST 空对象 `{}`，应得到 `success=true`。再检查 `/v1/groups` 与 `/v1/environments`，确保只看见授权范围。兼容接口还需检查响应中的 `success`，参见[接口清单](bitbrowser-api-compatibility.md)。
- `/browser/close/all` 会关闭当前 Key 获准管理的活动窗口，包括同组人工打开的窗口。日常浏览与自动化任务应分组授权。
- `/v1/start` 返回的 `data.ws` 含一次性连接票据，须在 60 秒内使用。重新接入原实例时，先断开原 CDP 客户端，再调用 `/v1/connect` 领取新票据。不要记录连接地址、请求头或 Cookie。
- 如调用方只在同一受信任 Compose 网络内，可将 API 地址设为 `http://api:8831`，把驱动的 `BB_CDP_URL` 设为 `ws://driver:8830`。该地址对所有调用方生效，务必从调用方所在网络验证可达性。
- 跨机器时通过受限内网的 HTTPS/WSS 入口转发 8831 和 8830，并保留 WebSocket 升级和票据路径。把 `BB_CDP_URL` 指向可达的 `wss://` 基址，禁用代理对票据路径的日志记录。保留默认回环绑定，限制访问来源。若后台置于可信 HTTPS 反向代理后，设置 `BB_SECURE_COOKIE=1`。

## 独立本机驱动和 API

适用于支持 Unix 套接字和文件锁的主机。使用 Python 3.11 以上版本和非 root 账户。在两个终端使用同一仓库、同一用户。Compose 已占用默认端口时，先选择不同的 `BB_API_PORT`、`BB_CDP_PORT` 和对应的 CDP 基址。

第一个终端安装并启动驱动。这里单独创建受限密钥文件，本机命令不会自动读取 Compose 的 `.env`。已有密钥文件时跳过生成步骤。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python -m playwright install --only-shell chromium
python3 - <<'PY'
import json, os, secrets
fd = os.open(".env.keys", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump({secrets.token_urlsafe(32): ["default"]}, f)
PY
BB_KEYS_FILE="$PWD/.env.keys" .venv/bin/boringbrowser driver
```

第二个终端启动可独立重启的 HTTP 服务。

```sh
.venv/bin/boringbrowser api
```

默认使用 `var/` 和 `var/run/driver.sock`。可指定 `BB_DATA` 和 `BB_SOCKET`，两个终端的套接字路径必须一致。数据目录和套接字父目录只允许所属用户访问。每个数据目录只允许一个驱动写入，多个客户端应连接同一服务。

## 运行和恢复

| 情况 | 操作及边界 |
| --- | --- |
| 仅重启 HTTP 服务 | `docker compose restart api`。已建立的 CDP 连接由驱动维持。重启中的管理请求可能失败，先核实实例状态，再决定是否重试。 |
| 仅重启后台 | `docker compose --profile admin restart admin`。重新登录。普通脚本继续执行。人工输入须等待脚本通过 `checkpoint()` 确认暂停。 |
| 人工接管断线 | 从最后一次心跳起等待 `BB_RECONNECT_SECONDS`，默认 300 秒。超时后已暂停的任务结束，临时和按需实例退出，常驻实例保留页面供新任务接入。 |
| 修改密钥或更新驱动 | 先让任务结束并保存工作，再重建对应容器。仅执行 `restart` 不会重新加载 Compose 的环境变量。驱动退出会结束浏览器和控制连接，常驻模式也不能跨驱动重启保留现场。 |
| `401` 或 `403` | 检查请求头、分组范围、票据过期或已用，以及后台登录状态。 |
| `driver_unavailable` 或 `data_directory_busy` | 检查驱动健康状态、共享套接字路径、目录权限及其他驱动占用。不要删除正在使用的锁。 |
| Chromium 启动失败 | 检查系统依赖、共享内存、非 root 运行用户以及 [Playwright 沙箱要求](https://playwright.dev/python/docs/docker)。保留仓库中的 seccomp 配置，切勿加 `--no-sandbox` 或改成特权容器。 |

**Cookie 与代理。** Cookie 管理针对运行中的指定上下文。导入 JSON 数组时，每条记录需有 `name`、`value` 及 `url` 或 `domain` 和 `path`，最多 5000 条，网关请求体上限 1 MiB。导出文件可能含登录凭据。清理前核对目标，临时目录随实例正常退出清理。

代理地址和用户名、密码分别提供。带认证的 SOCKS5 使用驱动进程内的回环适配器，只支持 TCP CONNECT，无需外部 Xray。它尚未直接集成到 Chromium 网络栈。[RFC 1929](https://www.rfc-editor.org/rfc/rfc1929) 认证本身不加密密码，须保护到代理服务器的网络链路。

**备份与还原。** 先结束任务并停止写入，备份 Compose 的 `state` 卷或本机 `BB_DATA`。保留同一时间点的 `settings.bin`、`vault.key` 和 `profiles/`，另行保护部署凭据。密钥与配置同卷，备份必须加密并限制访问。不要复用 `run` 卷中的旧套接字。恢复到空数据目录后核对属主和权限，启动单个驱动，验证环境列表与测试环境后再恢复业务。不要用 `docker compose down -v` 做日常重启。

## 从 GitHub Actions 获取预览包

[运行时工作流](https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml)成功后，在对应提交的制品列表选择 `boringbrowser-linux-x64-preview`。预览包保留 7 天，包含 Linux x64 CPython 3.12 wheel、TypeScript SDK 压缩包、对应版本的源码、开源许可、Python 依赖约束和校验文件。它不含浏览器可执行文件。其他平台请使用源码安装。

解压后在该目录使用空的 Python 3.12 虚拟环境。确认运行记录属于本仓库的目标提交。

```sh
sha256sum -c SHA256SUMS
python -m pip install -c constraints.txt ./*.whl
python -c 'import boringbrowser._socks5'
python -m playwright install --with-deps --only-shell chromium
```

在 Node.js 项目目录使用 `npm install /path/to/boringbrowser-sdk-0.1.0.tgz` 后可从 `@boringbrowser/sdk` 导入 `Client`。使用本机模式时将 `PYTHON` 指向装有 BoringBrowser 的解释器。远程模式直接连接独立的 HTTP 服务。
