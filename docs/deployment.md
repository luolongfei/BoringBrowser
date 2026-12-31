# 部署与恢复

[English](deployment.en.md) · **简体中文**

[本地 SDK](../README.zh-CN.md) 可直接启动浏览器。共享环境需要驱动和 API。后台仅支持 Docker。

| 服务 | 默认地址 | 职责 |
| --- | --- | --- |
| 驱动 | `ws://127.0.0.1:8830` | 浏览器进程、环境锁、CDP 连接 |
| API | `http://127.0.0.1:8831` | JSON POST 请求 |
| 后台 | [127.0.0.1:8832](http://127.0.0.1:8832/) | 单管理员 |

## Docker Compose

在仓库根目录运行。Compose 和 Engine 需支持 `start_interval`。初始化需要硬链接。默认项目名为 `boringbrowser`。若同机有多套部署，请为每套设置不同的 `COMPOSE_PROJECT_NAME`，后续保持一致，避免复用容器和数据卷。

```sh
[ -f .env ] || python3 tools/init_env.py
docker compose config --quiet
docker compose up -d --build --wait driver api
docker compose ps
```

驱动就绪后，单独启动可选后台。

```sh
docker compose --profile admin up -d --build --no-deps --wait admin
```

用 `BB_ADMIN_PASSWORD` 登录。会话 8 小时后失效，重新登录会结束旧会话。后台支持六种语言，默认跟随浏览器。右键或长按主题按钮可恢复跟随系统。

点环境名查看保存值和本次启动值。[环境编辑器](editor.md)、Cookie 与接管从右侧打开，手机可向右滑动关闭。

前台每次检查完成 8 秒后再查。无变化时仅返回版本号。仅运行状态变化时返回当前实例列表。保存的数据变更或驱动重启后拉取完整列表。编辑时只检查会话，切到后台暂停轮询。

| 快捷键 | 操作 |
| --- | --- |
| `Alt + 1 / 2 / 3` | 全部环境、运行中、分组管理 |
| `/`、`Esc` | 搜索、清空搜索或关闭弹窗与抽屉 |
| `Ctrl / ⌘ + Shift + M` | 隐藏环境名、分组名和代理 |
| `Ctrl / ⌘ + J` | 查看本页最近 100 次操作。刷新或退出后清空 |

`.env` 权限为 `0600`。[同名环境变量优先](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/)。改用 [Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/) 时，在 Compose 配置中挂载密钥，分别给驱动和后台设置 `BB_KEYS_FILE`、`BB_ADMIN_PASSWORD_FILE`，移除明文变量。

默认驱动镜像使用 Headless Shell。Linux x64 上可[只读挂载完整 Chromium](../core/README.md#run-a-verified-candidate)。候选镜像名为 `<项目名>-candidate-driver:local`。每次操作候选版时保留 `BB_ENGINE_ROOT`，依次加载 `compose.yaml` 和 `compose.candidate.yaml`。请勿安装会修改系统软件源的中间产物 `.deb`。

从同一次成功复验获取两个制品。解压后用[离线检查](../tools/verify_engine.py)核对文件、许可和权限。`--report` 指向测试制品的 `candidate.txt`，`--manifest` 指向便携包外层的 `SHA256SUMS`。重新打包后用 `candidate-report/engine.json` 的 `chrome_sha256` 对比内核。

## 独立驱动与 API

使用 Linux 非 root 账户，任选一种安装方式。

**源码** · 编译 SOCKS5 原生模块需要 C++17 和 Python 头文件。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -c deploy/constraints.txt -e .
```

**[正式发布与预览版下载](releases.md)** · 从同一个 GitHub Release 安装自编 Chromium、驱动和 SDK。

**临时 CI 包** · 从 [Runtime CI](https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml) 下载对应提交的 `boringbrowser-linux-x64-preview`，保留 7 天。解压后执行。Node.js 项目可直接运行 `npm install /path/to/boringbrowser-sdk-*.tgz`。

```sh
sha256sum -c SHA256SUMS
python3.12 -m venv .venv
.venv/bin/python -m pip install -c constraints.txt ./*.whl
```

默认安装 Headless Shell。若已有完整 Chromium 和系统依赖，在驱动终端执行 `export BB_CHROME=/实际路径/chrome`，跳过第一行。独立服务不读取 Compose 的 `.env`。仅首次生成密钥文件。

```sh
.venv/bin/python -m playwright install --with-deps --only-shell chromium
.venv/bin/python - <<'PY'
import json, os, secrets
fd = os.open(".env.keys", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump({secrets.token_urlsafe(32): ["default"]}, f)
PY
```

在同一主机上用同一用户从同一目录启动两个进程。驱动与 API 共用 `BB_SOCKET`（默认 `var/run/driver.sock`，权限 `0600`，父目录 `0700`）。自定义 `BB_DATA` 时两端保持一致，或指定相同的绝对套接字路径。仅驱动需要 API 密钥。

```sh
BB_KEYS_FILE="$PWD/.env.keys" .venv/bin/boringbrowser driver
```

```sh
.venv/bin/boringbrowser api
```

## 内网访问

- Compose 默认只向本机发布端口。`BB_BIND` 同时改变 8830 和 8831 的宿主机绑定，8832 固定回环。容器网络仅加入可信服务。仅容器间调用时使用 `http://api:8831`，驱动设置 `BB_CDP_URL=ws://driver:8830`。
- 跨机器可保留回环绑定，在宿主机反向代理终止 TLS。内网 HTTPS 的程序请求转发到 8831。将驱动的 `BB_CDP_URL` 设为客户端可达的 `wss://cdp.example.test`，它只决定返回地址。反代把 `/connect/<ticket>` 和其下的 `/json/version[/]` 转到 8830，支持 WebSocket 升级，保留 Origin 校验，关闭票据路径日志。若基址带前缀，转发前去掉前缀。
- 后台通过私有套接字访问驱动。仅需后台时，只代理 8832 到独立 HTTPS 站点根路径，设置 `BB_SECURE_COOKIE=1`，无需向内网开放程序接口。
- 独立服务可直接启用 TLS。两个进程各自设置 `BB_HOST` 为内网地址，`BB_TLS_CERT` 和 `BB_TLS_KEY` 须成对指向证书链和私钥文件。客户端须信任证书且主机名匹配。端口由 `BB_CDP_PORT` 和 `BB_API_PORT` 指定。启用 TLS 后本机 CDP 默认用 `wss://`。驱动监听地址非 `127.0.0.1` 时必须设置 `BB_CDP_URL`，例如 `wss://driver.example.test:8830`。默认 Compose 不传入证书配置。

## 权限与恢复

**降级提醒**　0.3.8 不识别 0.3.9 持久保存的非零 `diskCacheMiB`。降级前请在 0.3.9 停止受影响的环境，将磁盘缓存恢复默认并保存。启动时传 `0` 只影响当次。

- `BB_KEYS` 将至少 24 个 ASCII 字符的密钥映射到分组 ID 列表。初始密钥只管 `default`，全组权限用字符串 `"*"`。跨组关闭遵循[授权范围](bitbrowser-api-compatibility.md)，包括手动打开的窗口。
- 向 `/health` POST `{}`，带 `Content-Type: application/json` 和 `X-Api-Key`，预期 `success=true`。无密钥返回 401。
- `/v1/start` 的 `data.ws` 票据一次有效，60 秒内连接。重连先断开旧客户端，再调用 `/v1/connect`。禁止记录票据、密钥和 Cookie。
- `run` 卷包含可信控制套接字，仅供驱动、API 和后台使用。
- `BB_DATA` 由驱动独占。其他进程勿直接写入。若回滚遇到同名文件替换，停机核对保留的 `bb-*` 隔离目录后再恢复。
- SOCKS5 认证走驱动内 TCP 适配器，无需 Xray。[RFC 1929](https://www.rfc-editor.org/rfc/rfc1929) 明文传输密码，须保护代理链路。

| 场景 | 行为 |
| --- | --- |
| 实例总数 | `BB_MAX_INSTANCES` 含启动中、停止中和常驻实例。达到上限返回 429 和 `instance_limit` |
| 同时启动 | `BB_MAX_STARTING` 只限制启动过程。就绪或失败清理后释放名额。满载返回 429 和 `startup_limit`。两项默认不限，和环境占用共用 `wait_ms`。本地示例 `Driver(max_instances=8, max_starting=2)` |
| 控制进程 | `BB_COMPACT_CONTROLLER=1` 缩小共享驱动和本地 Node SDK 内部控制进程的新生代内存。默认关闭，建议实测内存与 CPU |
| 空闲 | 按需启动 Playwright，最后一个实例退出 `BB_IDLE_SECONDS` 秒后回收，默认 60 秒 |
| 重启 API | `docker compose restart api` 保留浏览器、已建立的 CDP 连接和后台。等待启动或暂停的 HTTP 请求可能中断。恢复后按 `id` 和 `instanceId` 核对实例，避免重复执行 |
| 本地任务 | 在驱动端设置 [`BB_RPA_TASKS`](bit-rpa.md#中文)，修改后重启驱动。默认关闭。 |
| 代理检测 | 默认关闭。驱动的 `BB_PROXY_CHECK_URL` 填自有 HTTP(S) 域名地址，无凭据、查询或片段。手动检测使用临时实例。启动检测在同一浏览器内用隔离上下文，先清缓存和历史，再检测，最后处理 Cookie 和导航。仅接受 12 秒内的 2xx HEAD 响应，不跟随重定向。限制代理出口。 |
| 人工接管 | 断线后 `BB_RECONNECT_SECONDS` 秒内可重连，默认 300 秒。超时后，后台独立启动的窗口保留并恢复只读。脚本在 `checkpoint()` 确认暂停后超时，任务结束并释放远程上下文代理，仅常驻实例保留页面。见[接管规则](api.md#人工接管) |
| 更新密钥 | 结束任务后重建对应服务。重启驱动会关闭所有浏览器 |
| 恢复 | 停止写入，加密备份 `state` 或 `BB_DATA`（默认 `var/`）中的 `vault.key`、`settings.bin`、`profiles/`。一并还原到属主独占的空目录，启动单个驱动并验证测试环境 |
