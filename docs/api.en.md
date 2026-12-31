# Python and HTTP API

**English** · [简体中文](api.md) · [Connect to a running instance](sdk.en.md)

Use [`Driver`](../README.md) locally. For a [shared service](deployment.en.md), set `BB_API_KEY` to one key from `BB_KEYS`.

```python
import asyncio
import os
from boringbrowser import Client

async def main():
    url = os.getenv("BB_API_URL", "http://127.0.0.1:8831")
    async with Client(url, os.environ["BB_API_KEY"]) as api:
        env = await api.create(name="Demo", mode="temporary")
        async with api.task(env["id"], wait_ms=5000) as task:
            await task.checkpoint()
            await task.page.set_content("<button>Save</button>")
            await task.checkpoint()
            await task.page.get_by_role("button", name="Save").click()
        await api.delete(env["id"])

asyncio.run(main())
```

Estimate cache with `await api.cache_usage(env_id)`. Clear it with `await api.clear_cache(env_id)`. Both accept one or more stopped profile IDs.

On Linux, `await task.resources()` or `await api.resources(instance)` samples for about 0.5 s. Read `processes`, `pssMiB`, `cpuPercent` (100% per core) and `sampleMs`. Missing measurements are `null`. Other platforms return `resources_unavailable`.

When `stop` or `finish` succeeds through the same Python client inside a task, the scope sends no second finish request. Close the client after leaving the task.

## Direct CDP

Use `cdp_task` for commands without a client-side Playwright process. Use `task` for locators, events, automatic waits and new contexts with proxies.

```python
async with api.cdp_task(env_id, wait_ms=5000) as link:
    await link.checkpoint()
    targets = await link.send("Target.getTargets")
    pages = [p["targetId"] for p in targets["targetInfos"] if p["type"] == "page"]
```

Reconnect with `async with api.attach_cdp(await api.connect(env_id, instance_id=instance_id)) as link`. Exit disconnects only this client. For page commands, send `Target.attachToTarget` with `targetId` and `flatten=True`, then pass the returned session ID as `session_id` to `send`.

Commands run serially. Events are discarded. The default `timeout=30` seconds includes queue time. Cancellation or timeout after sending closes that connection. The outcome is unknown. Obtain a new ticket and check page state before repeating the command.

## Groups and tags

HTTP management calls leave Playwright unloaded. Group writes and tag management require a full-scope key.

```python
group = await api.create_group("Review", sort_num=-1)
tag = await api.create_tag("Ready", "#3366EF")
await api.edit(env_id, groupId=group["id"])
await api.update_tags(env_id, add=[tag["id"]])
```

List with `groups()` and `tags()`. Update with `edit_group()` and `edit_tag()`. Move profiles or remove tag assignments before `delete_group()` or `delete_tag()`.

## HTTP

The API defaults to `http://127.0.0.1:8831`. Send JSON POST requests with `Content-Type: application/json` and `X-Api-Key`. Send `{}` for empty requests. Check HTTP status and `success`. Read `data` on success, `code` and `msg` on failure.

| Path | Request or result |
| --- | --- |
| `/v1/health`, `/v1/groups` | Check service health or list authorized groups |
| `/v1/environments` | Combine `groupId`, `name` and `ids` filters. Omit `ids` for no ID filter. Pass `[]` for no results. Supply valid ID strings in an array. Each authorized match appears once in storage order. |
| `/v1/environments/create` | Save settings and return a profile `id` |
| `/v1/environments/detail`, `/v1/environments/edit` | Pass `id` and any changes. Stop before editing. |
| `/v1/environments/delete` | Permanently delete a stopped profile and its files |
| `/v1/environments/cache-usage` | Same inputs as cleanup. Returns `profiles`, `directories`, `files` and logical `bytes`. Check `partial` for an incomplete scan. |
| `/v1/environments/clear-cache` | Pass `ids` (1–100 stopped profiles). Set `includeExtensionCache` to also clear downloaded extension packages. Keeps cookies, site storage and extension settings. |
| `/v1/instances` | List visible processes and their `instanceId` values |
| `/v1/instances/resources` | Pass `id` and `instanceId` for a single Linux browser tree sample |
| `/v1/start` | Pass `id`, optional `mode`, `policy`, `proxy`, `preferences`, `browsing`, `wait_ms`, `ignore_urls`, `start_url`, `requireAttachment`, [desktop](desktop.md) `headed` |
| `/v1/connect` | Obtain a fresh CDP ticket for a running instance |
| `/v1/checkpoint` | Pause at a safe boundary if an operator requested control |
| `/v1/finish`, `/v1/stop` | Finish keeps resident browsers open. Stop closes any selected instance. |
| `/v1/stop-all` | Send `{}` to close every active instance in scope, including manually opened ones. Filters are rejected. |
| `/v1/cookies/get`, `/v1/cookies/set`, `/v1/cookies/clear` | Read, set or clear cookies. Use `cookies` for the array and `context` for the target. |
| `/v1/preview` | Sample a viewport without changing the profile |

For a blank page, send `ignore_urls: true` to `/v1/start`. With driver 0.3.10 or later, add `start_url` to open one HTTP(S) URL without credentials. This skips configured URLs and leaves the tab restore list untouched. Cleanup and pending cookies still apply. Reconnect accepts neither field.

`/v1/instances/resources` returns `processes`, `pssMiB`, `cpuPercent` and `sampleMs`. One busy core is 100%. Missing readings are `null`. Refresh the instance ID after a restart. Batch readings and volume space require an admin console session.

For Cookie operations use a `context` from `/v1/instances`. For CDP-created contexts, call the SDK’s `context.cookies()` directly.

Pass `id` and `instanceId` together to target a running instance. Use the full `data.ws` from `/v1/start` or `/v1/connect` within 60 seconds. Each ticket allows one WebSocket handshake. Disconnect before reconnecting.

CDP defaults to port 8830. For optional discovery, change `ws` to `http` or `wss` to `https`, keep the ticket path and append `/json/version`. A native HTTP client can GET `webSocketDebuggerUrl` there without consuming the ticket. Never send `X-Api-Key` to CDP or log URLs or credentials.

`/v1/start` allows standalone use by default. Both SDKs’ `client.task` and Python’s `client.cdp_task` set `requireAttachment: true`. The driver closes the new instance after 60 seconds unless CDP connects or a human handoff is acknowledged. Closing a remote client withdraws its pending waits. Requests are never replayed automatically. The SDKs map unknown error codes to `request_failed`.

With SDK and driver 0.3.6 or later, automatic cleanup sends the launch response’s `startId` as `ifStartId` alongside `id` and `instanceId`. A failed attachment cannot stop a session after another connection takes over or an operator confirms a handoff. Explicit stops remain available.

## Profiles

- `mode` accepts `temporary`, `persistent` (saved default) or `resident`. Anonymous local launches are temporary.
- `policy` controls the test viewport. `fixed` uses the saved `size` (`[width,height]`, 320–4096 pixels per side). `random` samples on every launch. `auto` samples for temporary instances and uses the saved size otherwise. Samples can repeat. Reconnecting keeps the same viewport. **Random size** in the editor samples once and sets the draft to `fixed`.
- `proxy.server` takes an HTTP, HTTPS or SOCKS5 URL with a port. Supply `username` and `password` together as separate fields. Editing a profile with `proxy: null` clears it. A launch inherits the saved proxy unless you supply another one for that run.
- Contexts inherit the launch proxy. `await task.new_context(proxy=...)` overrides it for one context without fallback on authentication failure. Reconnecting cannot change the route. The management API omits stored credentials. CDP grants full browser control. Allow only trusted clients.
- Set `locale`, `timezoneId`, `colorScheme` and `reducedMotion` directly on a profile. Use `preferences` for per-launch or per-context overrides.
- `wait_ms` (0–3,600,000) inherits `startup.waitMs` or defaults to zero. The profile lock and [both capacity limits](deployment.en.md) share one deadline. Zero returns 409 for a busy profile or 429 with `instance_limit` or `startup_limit` at capacity. An expired wait returns 408 with `wait_timeout`.
- Set `platform` to a label and `tags` to an array of tag IDs. Account data requires the admin console.
- `startup` accepts `waitMs`, `showHome`, `requireNetwork`, `restoreTabs`, `clearCookies`, `clearHistory`, and `cache` (`keep`, `resources`, `all`). Tab restoration and history clearing are mutually exclusive.
- `requireNetwork` checks [BB_PROXY_CHECK_URL](deployment.en.md) over the launch route. An invalid endpoint returns `proxy_check_unavailable`. A failed probe returns `network_check_failed` and keeps staged cookies. A 407 on a start URL returns `proxy_check_failed` and retains pending cookies.
- Set `startupCookies` to a cookie array consumed on successful launch. Reads return only `pendingCookieCount`.
- `browsing` holds booleans, an integer image threshold and an integer disk cache target. Profile edits replace the object. Launch options override individual keys. See the [editor](editor.en.md).

| Scope | Keys |
| --- | --- |
| Loading and audio | `blockImages`, `imageLimitKiB`, `blockMedia`, `limitAutoplay`, `muteAudio` |
| Permissions and privacy | `blockNotifications`, `blockClipboard`, `blockClipboardRead`, `blockCamera`, `blockLocation`, `blockMicrophone`, `doNotTrack` |
| Browser | `disableGpu`, `memorySaver`, `diskCacheMiB`, `blockTranslation`, `blockPasswordPrompt` |

`browsing.diskCacheMiB` requests a [disk cache target](https://raw.githubusercontent.com/chromium/chromium/320e043c27115e490236803d38a3bac84239eff5/components/policy/resources/templates/policy_definitions/Miscellaneous/DiskCacheSize.yaml) of 1–2047 MiB in full Chromium. Actual usage can exceed it. Pass `0` at launch to use the browser default once. The instance then omits this key. The setting never switches engines. Headless Shell may ignore it.

`startup.windowSize` sets the initial outer dimensions of a desktop window, e.g. `[1280, 720]`. Width 500–8192, height 200–8192. Omit to let the OS decide. The main page follows the desktop window. In headless mode it uses the test viewport selected at launch. In both modes, SDK contexts created with `new_context()` or `newContext()` use that same test viewport.

`blockImages=true` blocks all images. Set `imageLimitKiB` above zero to block only declared sizes at or above this threshold. `limitAutoplay` restricts autoplay with sound. `blockMedia` blocks media requests. `blockClipboardRead` denies reads. `blockClipboard` denies reads and writes.

```python
prefs = {"locale": "en-GB", "timezoneId": "Europe/London", "colorScheme": "dark"}
async with api.task(env_id, preferences=prefs) as task:
    context = await task.new_context(preferences={"reducedMotion": "reduce"})
    await context.close()
```

## CDP ownership

The API driver and local Node client use a [private Playwright dispatcher](../boringbrowser/controller_source.py). It ignores targets owned by other CDP clients. A checksum mismatch stops initialization. Embedded Python uses stock Playwright unless `Driver(external_cdp=True)` is selected for external attachments.

## Handoff

The admin-only `/v1/console/start` takes `id` and issues no CDP ticket. One-off launches also require `revision` and `ignore_urls: true`, with optional `start_url`. Control begins on the first confirmed heartbeat. Release or timeout keeps the window open in read-only mode.

Program launches and instances that have accepted CDP or a `checkpoint()` call require a script to confirm the pause. The first heartbeat requests it. Unconfirmed reservations expire within 10 seconds without interrupting the script.

Call `checkpoint()` before each operation that can safely pause. After control returns, read the page again. Hiding the viewer tab pauses screenshots and heartbeats. Without a heartbeat for `BB_RECONNECT_SECONDS` (default 300), a confirmed automation handoff expires. Temporary and persistent browsers stop. Resident browsers keep their pages under a new `instanceId`. Check `/v1/instances` before reconnecting.

During handoff, scroll with a mouse, trackpad or one-finger swipe. Focus the preview to use Page Up, Page Down or the arrow keys.
