# TypeScript SDK

Use Node.js 20 or later. Build from the repository root.

```sh
npm --prefix sdk/node ci
npm --prefix sdk/node run build
```

Run the examples from `sdk/node`.

## Shared driver

Start the [Docker services](../../README.md#docker-services). Set `BB_API_KEY` to one key from the `BB_KEYS` JSON object in `.env`. The generated key can access the `default` group. Set `BB_API_URL` if the API runs elsewhere.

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

[Install the matching Python driver and Chromium](../../README.md#local-browser) and activate the virtual environment. No Web console or HTTP API is required.

```js
import { Client } from "./dist/index.js";

const client = Client.local({ python: process.env.PYTHON, data: "./var/test" });
try {
  const { id } = await client.create({
    name: "Demo",
    mode: "temporary",
    locale: "en-US",
    platform: "Test",
    tags: ["smoke"],
    startup: { waitMs: 5000 },
    browsing: { blockMedia: true },
  });
  const session = await client.launch(id, {
    preferences: { timezoneId: "UTC" },
  });
  try {
    const context = await session.newContext({
      preferences: { colorScheme: "dark" },
    });
    const page = await context.newPage();
    await page.setContent("<h1>Ready</h1>");
    console.log(await page.innerText("h1"));
  } finally {
    await session.finish();
  }
} finally {
  await client.close();
}
```

## Usage

- `groups()`, `environments({ groupId, name, ids })` and `instances()` list authorized groups, profiles and active instances. All filters are optional.
- `create`, `detail` and `edit` return one profile. Its `proxy` is `null` or `{ server, authenticated }`. Instance summaries omit CDP tickets.
- `await session.resources()` or `await client.resources(instance)` samples the Linux process tree for about 0.5 s. Missing `pssMiB` or `cpuPercent` values are `null`. Other driver platforms return `resources_unavailable`.
- `Client.local({ maxInstances: 4 })` caps concurrent instances. The default is unlimited.
- `await client.clearCache([id])` clears web and graphics caches in stopped profiles. Cookies, site storage and extension settings remain intact.
- `launch(id)` inherits `startup.waitMs` (default 0, maximum 3,600,000). Pass `{ waitMs: 0 }` to fail immediately when busy. The local driver reserves capacity for `finish()` and `stop()` while launches wait.
- `create` and `edit` save `locale`, `timezoneId`, `colorScheme` and `reducedMotion`. Launch and context overrides apply only to that session or context.
- Launch-time `browsing` overrides individual profile flags. New contexts inherit the session’s browsing settings.
- `ignoreUrls: true` skips startup pages. Choose either `startup.restoreTabs` or `startup.clearHistory`.
- `startupCookies` queues authorized test cookies for one import before navigation on the next successful launch. Profiles expose only `pendingCookieCount`. Pass `[]` to cancel the import.
- `newContext(proxy)` and `newContext({ proxy, preferences })` both accept HTTP or SOCKS5 proxies.
- Call `checkpoint()` before handing control to the console. After `finish()`, reconnect to a resident session with `client.connect(id)`. Use `stop()` to end it. Closing a local client stops its driver.

Run the local and HTTP tests from the repository root with `PYTHON="$PWD/.venv/bin/python" node sdk/node/test.mjs`.
