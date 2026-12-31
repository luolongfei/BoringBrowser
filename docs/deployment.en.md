# Deployment

**English** · [简体中文](deployment.md)

[Local SDKs](../README.md) run without services. For shared profiles, start the driver and API. The console requires Docker.

| Service | Default address | Role |
| --- | --- | --- |
| Driver | `ws://127.0.0.1:8830` | Browser processes, profile locks and CDP connections |
| API | `http://127.0.0.1:8831` | JSON POST requests |
| Console | [127.0.0.1:8832](http://127.0.0.1:8832/) | Single administrator |

## Docker Compose

Run from the repository root. Compose and Engine must support `start_interval`. Setup requires hard links. The project name defaults to `boringbrowser`. Give each deployment on the same host a distinct, stable `COMPOSE_PROJECT_NAME` to keep containers and volumes separate.

```sh
[ -f .env ] || python3 tools/init_env.py
docker compose config --quiet
docker compose up -d --build --wait driver api
docker compose ps
```

Once the driver is healthy, start the optional console separately.

```sh
docker compose --profile admin up -d --build --no-deps --wait admin
```

Sign in with `BB_ADMIN_PASSWORD`. Sessions expire after eight hours or on the next login. The console follows the browser language and supports six locales. Right-click or hold the theme button to follow the system.

Select a profile name to compare saved and live settings. The [profile editor](editor.en.md), cookies and live view open on the right. Swipe right to close on mobile.

The visible console waits eight seconds after each completed poll. An unchanged list returns only a revision. Session changes return the current instances. Saved changes or a driver restart trigger a full refresh. An open drawer checks the session only. Hidden tabs stop polling.

| Shortcut | Action |
| --- | --- |
| `Alt + 1 / 2 / 3` | All profiles, running profiles, groups |
| `/`, `Esc` | Search, clear the search or close a dialog or drawer |
| `Ctrl / ⌘ + Shift + M` | Hide profile names, group names and proxies |
| `Ctrl / ⌘ + J` | Show the last 100 actions. Reload or sign out to clear the log |

Keep `.env` private (`0600`). [Shell variables override the file](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/). For [Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/), mount the files in the Compose configuration, set `BB_KEYS_FILE` on the driver and `BB_ADMIN_PASSWORD_FILE` on the console, then remove the plaintext variables.

The default driver image uses Headless Shell. On Linux x64, [mount full Chromium read-only](../core/README.md#run-a-verified-candidate). The candidate image is `<project>-candidate-driver:local`. For every candidate command, keep `BB_ENGINE_ROOT` set and load `compose.yaml` followed by `compose.candidate.yaml`. Avoid the intermediate `.deb`. Its scripts modify system repositories.

Use both artifacts from the same successful verification run. After extraction, [check files, licenses and permissions](../tools/verify_engine.py). Pass the test artifact’s `candidate.txt` to `--report` and the portable package’s outer `SHA256SUMS` to `--manifest`. Compare `chrome_sha256` in `candidate-report/engine.json` across repacks.

## Standalone driver and API

Use a non-root Linux account. Choose one installation method.

**From source** · C++17 and Python headers enable native SOCKS5 authentication.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -c deploy/constraints.txt -e .
```

**[Release downloads](releases.md)** · Install Chromium, the driver and the SDK from one GitHub Release.

**Temporary CI package** · Download `boringbrowser-linux-x64-preview` from a trusted [Runtime CI run](https://github.com/luolongfei/BoringBrowser/actions/workflows/ci.yml) within seven days. Run in the extracted directory. For Node.js, install the included SDK tarball with `npm install /path/to/boringbrowser-sdk-*.tgz`.

```sh
sha256sum -c SHA256SUMS
python3.12 -m venv .venv
.venv/bin/python -m pip install -c constraints.txt ./*.whl
```

Install Headless Shell by default. If full Chromium and its system dependencies are ready, run `export BB_CHROME=/absolute/path/to/chrome` in the driver terminal and skip the first line. Standalone commands ignore Compose’s `.env`. Create the private key file once.

```sh
.venv/bin/python -m playwright install --with-deps --only-shell chromium
.venv/bin/python - <<'PY'
import json, os, secrets
fd = os.open(".env.keys", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump({secrets.token_urlsafe(32): ["default"]}, f)
PY
```

Use two terminals as the same user on one host in the same directory. The driver and API share `BB_SOCKET` (default `var/run/driver.sock`, mode `0600`, parent `0700`). Set the same `BB_DATA` on both processes or specify the same absolute socket path. Only the driver needs the API keys.

```sh
BB_KEYS_FILE="$PWD/.env.keys" .venv/bin/boringbrowser driver
```

```sh
.venv/bin/boringbrowser api
```

## Private network access

- Compose publishes ports on loopback by default. `BB_BIND` changes both 8830 and 8831 on the host. Port 8832 stays on loopback. Limit the container network to trusted services. For container-only clients, use `http://api:8831` and set `BB_CDP_URL=ws://driver:8830` on the driver.
- Across hosts, keep loopback bindings and terminate TLS at a host reverse proxy. Forward private HTTPS API requests to 8831. Set the driver's `BB_CDP_URL` to a reachable base such as `wss://cdp.example.test`. This only sets the advertised address. Proxy `/connect/<ticket>` and its `/json/version[/]` endpoints to 8830. Strip any base prefix, support WebSocket upgrades, preserve Origin checks and suppress ticket paths in logs.
- The console uses the private driver socket. For console-only access, proxy just 8832 at the root of a separate HTTPS site and set `BB_SECURE_COOKIE=1`.
- For direct TLS on standalone services, set `BB_HOST` to a private address. Set both `BB_TLS_CERT` (certificate chain) and `BB_TLS_KEY` (key file) in each process. Clients must trust the certificate and match its hostname. Override ports with `BB_CDP_PORT` and `BB_API_PORT`. With TLS, local CDP defaults to `wss://`. For any bind address other than `127.0.0.1`, the driver requires `BB_CDP_URL`, for example `wss://driver.example.test:8830`. The default Compose file does not pass certificate settings.

## Access and recovery

**Downgrades** · 0.3.8 rejects a nonzero `diskCacheMiB` saved in 0.3.9. Before downgrading, stop affected profiles in 0.3.9, restore the default disk cache setting and save. Passing `0` at launch affects only that run.

- `BB_KEYS` maps API keys of at least 24 ASCII characters to lists of group IDs. The initial key covers `default` only. Use `"*"` for all groups. `/browser/close/all` affects all authorized windows, including those opened manually.
- POST `{}` to `/health` with `Content-Type: application/json` and `X-Api-Key`. Expect `success=true`. Without a key, expect HTTP 401.
- Connect to `data.ws` from `/v1/start` within 60 seconds. For a new single-use ticket, disconnect and call `/v1/connect`. Never log tickets, credentials or cookies.
- Restrict the `run` volume to the driver, API and console. It contains the trusted control socket.
- Only the driver may write to `BB_DATA`. If rollback detects a replacement, stop the driver and review the preserved `bb-*` directory before restoring.
- Protect the proxy link because [SOCKS5 password authentication](https://www.rfc-editor.org/rfc/rfc1929) sends credentials in cleartext.

| Operation | Behavior |
| --- | --- |
| Instance limit | `BB_MAX_INSTANCES` counts starting, stopping and resident instances. Full capacity returns HTTP 429 with `instance_limit`. |
| Concurrent starts | `BB_MAX_STARTING` releases a slot at readiness or after rollback. Full capacity returns HTTP 429 with `startup_limit`. Both limits default to unlimited and share one `wait_ms` deadline with the profile lock. Local example `Driver(max_instances=8, max_starting=2)`. |
| Controller | `BB_COMPACT_CONTROLLER=1` uses a smaller Node young generation in the shared driver and local Node SDK. Off by default. Check memory and CPU with your workload. |
| Idle driver | Start Playwright on demand. Release it `BB_IDLE_SECONDS` (default 60) after the last browser exits. |
| Restart API | `docker compose restart api` preserves browsers, established CDP connections and the console. Pending HTTP starts or checkpoints may disconnect. Check `id` and `instanceId` after recovery before retrying. |
| Local tasks | Configure [`BB_RPA_TASKS`](bit-rpa.md) on the driver. Restart the driver after changes. Off by default. |
| Proxy check | Off by default. Set the driver's `BB_PROXY_CHECK_URL` to your own HTTP(S) DNS endpoint without credentials, query or fragment. Manual checks use a temporary instance. Launch checks use an isolated context after cache and history cleanup, before cookies or navigation. HEAD must return 2xx within 12 seconds. Redirects fail. Restrict proxy egress. |
| Human takeover | Reconnect within `BB_RECONNECT_SECONDS` (default 300). On timeout a console-only window stays open in read-only mode. A task paused at `checkpoint()` ends and releases its context proxies. Only resident tasks keep their pages. See [Handoff](api.en.md#handoff). |
| Rotate keys | Finish tasks, then recreate the affected service. Restarting the driver closes every browser. |
| Restore | Stop writes. Encrypt a backup of `state` or `BB_DATA` (default `var/`) including `vault.key`, `settings.bin` and `profiles/` together. Restore into an empty owner-only directory, start one driver and verify a test profile. |
