# TypeScript SDK

Use Node.js 20 or later. Build from the repository root.

```sh
npm --prefix sdk/node ci
npm --prefix sdk/node run build
```

Run either driver example as a `.mjs` file from `sdk/node`. If you installed the SDK tarball in another project, import from `@boringbrowser/sdk` there.

## Shared driver

Start the [Docker services](https://github.com/luolongfei/BoringBrowser/blob/main/README.md#docker-services). Set `BB_API_KEY` to one key from the `BB_KEYS` JSON object in `.env`. The generated key can access the `default` group. Set `BB_API_URL` if the API runs elsewhere.

```js
import { Client } from "./dist/index.js";

const key = process.env.BB_API_KEY;
if (!key) throw new Error("Set BB_API_KEY");
const client = Client.remote(
  process.env.BB_API_URL ?? "http://127.0.0.1:8831",
  key,
);
try {
  const profiles = await client.environments();
  console.log(profiles.length);
} finally {
  await client.close();
}
```

## Local driver

[Install the matching Python driver and Chromium](https://github.com/luolongfei/BoringBrowser/blob/main/README.md#local-browser) and activate the virtual environment. No Web console or HTTP API is required.

Headless launches default to Headless Shell. For full Chromium in headless mode, set `BB_CHROME` to its absolute executable path before calling `Client.local()` or starting the shared driver. Visible windows require full Chromium and [Linux X11 desktop mode](https://github.com/luolongfei/BoringBrowser/blob/main/docs/desktop.md).

```js
import { Client } from "./dist/index.js";

const client = Client.local({ python: process.env.PYTHON, data: "./var/test" });
try {
  const { id } = await client.create({
    name: "Demo",
    mode: "temporary",
    locale: "en-US",
    platform: "Test",
    startup: { waitMs: 5000 },
    browsing: { blockMedia: true },
  });
  const title = await client.task(
    id,
    async (session) => {
      const context = await session.newContext({
        preferences: { colorScheme: "dark" },
      });
      try {
        const page = await context.newPage();
        await page.setContent("<h1>Ready</h1>");
        return await page.innerText("h1");
      } finally {
        await context.close();
      }
    },
    { preferences: { timezoneId: "UTC" } },
  );
  console.log(title);
  await client.delete(id);
} finally {
  await client.close();
}
```

## Groups and tags

HTTP management calls leave Playwright unloaded. The client sends each command once and maps unknown error codes to `request_failed`. Group writes and tag management require a full-scope key.

```ts
const group = await client.createGroup("Review", { sortNum: -1 });
const tag = await client.createTag("Ready", "#3366EF");
await client.edit(id, { groupId: group.id });
await client.updateTags(id, { add: [tag.id] });
```

List with `groups()` and `tags()`. Update with `editGroup()` and `editTag()`. Move profiles or remove tag assignments before `deleteGroup()` or `deleteTag()`.

## Finish a task or stop one instance

Select a running instance and keep its `instanceId` through confirmation. Neither command needs a CDP connection.

```ts
const selected = (await client.instances()).find((row) => row.id === id);
if (selected) await client.finish(selected);
```

`client.finish(selected)` stops temporary and persistent browsers. A resident browser keeps its pages and profile open. Use `client.stop(selected)` to close it. Both methods send only `id` and `instanceId`. On `instance_changed`, list instances again and confirm the replacement.

Passing `session.info` to `client.finish`, `client.stop` or `client.resources` always targets that session’s original instance. A new object uses the IDs you supply.

## Usage

- Close the client in the outermost `finally`, after `task()` or `withConnection()` returns.
- `groups()`, `environments({ groupId, name, ids })` and `instances()` list authorized groups, profiles and active instances. Omit `ids` for all matches. Pass `[]` for none. Explicit `ids: undefined` is invalid.
- `create`, `detail` and `edit` return one profile. Its `proxy` is `null` or `{ server, authenticated }`. Instance summaries omit CDP tickets.
- `await client.withConnection(id, session => session.page.title(), { instanceId })` borrows a running browser and disconnects when the callback ends, including on failure. Omit `instanceId` to use the current instance. With manual `connect()`, call `disconnect()` in `finally`.
- `task(id, callback, options)` returns the callback result and finishes on success or failure. A callback error takes priority over cleanup errors. Temporary and persistent browsers stop. Resident browsers stay open. The driver reclaims a task after 60 seconds if neither CDP nor a human operator took control.
- After a successful `session.stop()`, `session.finish()`, `client.stop(instance)` or `client.finish(instance)` by the same client for the same instance, task exit only disconnects.
- If another client stops the instance, automatic finish reports `not_running` or `instance_changed` after a restart. Explicit `session.stop()` and `session.finish()` still accept `not_running`.
- With SDK and driver 0.3.6+, a failed attachment leaves the browser open if another client connected or an operator confirmed a handoff. After a normal handoff returns, task exit follows the selected lifecycle.
- `delete(id)` permanently removes a stopped profile and its data directory. Active profiles return `environment_busy`.
- `await session.resources()` or `await client.resources(instance)` samples the Linux process tree for about 0.5 s. Missing `pssMiB` or `cpuPercent` values are `null`. Other driver platforms return `resources_unavailable`.
- `Client.local({ maxInstances: 8, maxStarting: 2 })` allows eight instances and two simultaneous starts. Both limits default to unlimited. Set `waitMs` to wait for capacity or receive `instance_limit` or `startup_limit` immediately. The local driver starts Playwright on the first launch and releases it after `BB_IDLE_SECONDS` of inactivity (default 60).
- `await client.cacheUsage([id])` estimates logical bytes of stopped profiles. Check `partial` for incomplete scans. Pass `true` as the second argument to include extension packages in either cache operation.
- `await client.clearCache([id])` clears web and graphics caches in stopped profiles. Cookies, site storage and extension settings remain intact.
- `launch(id)` inherits `startup.waitMs` (default 0, maximum 3,600,000). Pass `{ waitMs: 0 }` to fail immediately when busy. The local driver reserves capacity for `finish()` and `stop()` while launches wait.
- `create` and `edit` save `locale`, `timezoneId`, `colorScheme` and `reducedMotion`. Launch and context overrides apply only to that session or context.
- Launch-time `browsing` overrides individual profile flags. New contexts inherit the session’s browsing settings.
- Set `startup: { restoreTabs: true, cache: "resources" }` in `create()` or `edit()` for a `persistent` or `resident` profile. Temporary sessions skip tab restoration and persistent cache cleanup.
- `restoreTabs` saves HTTP(S) origins and paths when the browser stops. Enable either `restoreTabs` or `clearHistory`, never both.
- Before launch, `cache: "resources"` clears web and graphics caches. `"all"` also clears extension package caches. `"keep"` (default) skips cache cleanup.
- `ignoreUrls: true` skips startup pages and leaves saved tabs untouched. Startup cleanup and pending cookie imports still run.
- Pass `{ ignoreUrls: true, startUrl: "https://example.test/" }` to `launch` or `task` for a one-time startup page. Reconnecting cannot override URLs.
- `startupCookies` queues authorized test cookies for one import before navigation on the next successful launch. Profiles expose only `pendingCookieCount`. Pass `[]` to cancel the import.
- `newContext(proxy)` and `newContext({ proxy, preferences })` override the launch proxy for one context. Use an HTTP, HTTPS or SOCKS5 `server` URL with a port. For authentication, supply both `username` and `password` separately.
- Call `checkpoint()` before handing control to the console. After `finish()`, reconnect with `client.connect(id)` or pin the resident instance with `client.connect(id, { instanceId })`. A replacement returns `instance_changed`. Use `stop()` to end the instance. Closing a local client stops its driver. Closing a remote client cancels its pending requests and leaves the shared driver running.

Run the local and HTTP tests from the repository root with `PYTHON="$PWD/.venv/bin/python" node sdk/node/test.mjs`.
