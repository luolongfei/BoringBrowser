# 部署与恢复

[English](deployment.en.md) · **简体中文**

[本地 SDK](../README.zh-CN.md) 可直接启动浏览器。共享环境需要驱动和 API。后台仅支持 Docker。

| 服务 | 默认地址 | 职责 |
| --- | --- | --- |
| 驱动 | `ws://127.0.0.1:8830` | 浏览器进程、环境锁、CDP 连接 |
| API | `http://127.0.0.1:8831` | JSON POST 请求 |
| 后台 | [127.0.0.1:8832](http://127.0.0.1:8832/) | 单管理员 |

## Docker Compose

在仓库根目录运行。Compose 和 Engine 需支持 `start_interval`。初始化依赖硬链接，已有 `.env` 时跳过首行。

```sh
python3 tools/init_env.py
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
```

```sh
docker compose --profile admin up -d --build --wait admin
```

用 `BB_ADMIN_PASSWORD` 登录。会话 8 小时后失效，重新登录会结束旧会话。后台支持六种语言，默认跟随浏览器。右键或长按主题按钮可恢复跟随系统。

点环境名查看保存值和本次启动值。[环境编辑器](editor.md)、Cookie 与接管从右侧打开，手机可向右滑动关闭。

前台每 8 秒检查一次。列表未变时只返回版本号。编辑时只检查会话，切到后台暂停轮询。

| 快捷键 | 操作 |
| --- | --- |
| `Alt + 1 / 2 / 3` | 全部环境、运行中、分组管理 |
| `/`、`Esc` | 搜索、清空搜索或关闭弹窗与抽屉 |
| `Ctrl / ⌘ + Shift + M` | 隐藏环境名、分组名和代理 |
| `Ctrl / ⌘ + J` | 查看本页最近 100 次操作。刷新或退出后清空 |

`.env` 权限为 `0600`。[同名环境变量优先](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/)。改用 [Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/) 时，分别给驱动和后台设置 `BB_KEYS_FILE`、`BB_ADMIN_PASSWORD_FILE`，移除明文变量。

[自编译 Chromium](../core/README.md#run-a-verified-candidate) 使用便携包只读挂载到 Linux x64 驱动。请勿安装中间产物 `.deb`，其安装脚本会修改系统软件源。默认镜像使用 Headless Shell。

## 独立驱动与 API

使用 Linux 非 root 账户，任选一种安装方式。

**源码** · 编译 SOCKS5 原生模块需要 C++17 和 Python 头文件。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -c deploy/constraints.txt -e .
```

**Linux x64 预览包** · 从 [Runtime CI](https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml) 下载对应提交的 `boringbrowser-linux-x64-preview`，保留 7 天。解压后执行。Node.js 项目可直接运行 `npm install /path/to/boringbrowser-sdk-*.tgz`。

```sh
sha256sum -c SHA256SUMS
python3.12 -m venv .venv
.venv/bin/python -m pip install -c constraints.txt ./*.whl
```

安装 Chromium Headless Shell。独立服务不读取 Compose 的 `.env`。仅首次生成密钥文件。

```sh
.venv/bin/python -m playwright install --with-deps --only-shell chromium
.venv/bin/python - <<'PY'
import json, os, secrets
fd = os.open(".env.keys", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump({secrets.token_urlsafe(32): ["default"]}, f)
PY
```

同目录开两个终端，分别启动驱动和 API。

```sh
BB_KEYS_FILE="$PWD/.env.keys" .venv/bin/boringbrowser driver
```

```sh
.venv/bin/boringbrowser api
```

## 权限与恢复

- `BB_KEYS` 将至少 24 个 ASCII 字符的密钥映射到分组 ID 列表。初始密钥只管 `default`，全组权限用字符串 `"*"`。跨组关闭遵循[授权范围](bitbrowser-api-compatibility.md)，包括手动打开的窗口。
- 向 `/health` POST `{}`，带 `Content-Type: application/json` 和 `X-Api-Key`，预期 `success=true`。无密钥返回 401。
- `/v1/start` 的 `data.ws` 票据一次有效，60 秒内连接。重连先断开旧客户端，再调用 `/v1/connect`。禁止记录票据、密钥和 Cookie。
- 保持端口回环绑定，限制 `run` 卷访问。仅供 Compose 内网调用时用 `http://api:8831` 和 `BB_CDP_URL=ws://driver:8830`。
- 跨主机只开放内网 HTTPS/WSS，`BB_CDP_URL` 指向可达的 WSS 基址。HTTPS 后台启用 `BB_SECURE_COOKIE=1`。反向代理日志排除票据路径。
- SOCKS5 认证走驱动内 TCP 适配器，无需 Xray。[RFC 1929](https://www.rfc-editor.org/rfc/rfc1929) 明文传输密码，须保护代理链路。

| 场景 | 行为 |
| --- | --- |
| 实例总数 | `BB_MAX_INSTANCES` 含启动中、停止中和常驻实例。达到上限返回 429 和 `instance_limit` |
| 同时启动 | `BB_MAX_STARTING` 只限制启动过程。就绪或失败清理后释放名额。满载返回 429 和 `startup_limit`。两项默认不限，和环境占用共用 `wait_ms`。本地示例 `Driver(max_instances=8, max_starting=2)` |
| 控制进程 | `BB_COMPACT_CONTROLLER=1` 缩小共享驱动和本地 Node SDK 内部控制进程的新生代内存。默认关闭，建议实测内存与 CPU |
| 空闲 | 按需启动 Playwright，最后一个实例退出 `BB_IDLE_SECONDS` 秒后回收，默认 60 秒 |
| 重启 API | `docker compose restart api` 保留 CDP 连接。重试前核对实例状态 |
| 代理检测 | 默认关闭。驱动的 `BB_PROXY_CHECK_URL` 填自有 HTTP(S) 域名地址，无凭据、查询或片段。手动检测使用临时实例。启动检测在同一浏览器内用隔离上下文，先清缓存和历史，再检测，最后处理 Cookie 和导航。仅接受 12 秒内的 2xx HEAD 响应，不跟随重定向。限制代理出口。 |
| 人工接管 | 脚本在 `checkpoint()` 暂停。断线后 `BB_RECONNECT_SECONDS` 秒内重连，默认 300 秒。超时结束已暂停任务，释放该任务的远程上下文代理，仅常驻实例保留页面 |
| 更新密钥 | 结束任务后重建对应服务。重启驱动会关闭所有浏览器 |
| 恢复 | 停止写入，加密备份 `state` 或 `BB_DATA`（默认 `var/`）中的 `vault.key`、`settings.bin`、`profiles/`。一并还原到属主独占的空目录，启动单个驱动并验证测试环境 |
