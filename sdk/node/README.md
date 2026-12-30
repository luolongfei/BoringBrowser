# TypeScript SDK

For local use, [install the matching Python driver and Chromium](../../README.md). Build and test from the repository root.

```sh
npm --prefix sdk/node ci
npm --prefix sdk/node run build
PYTHON="$PWD/.venv/bin/python" node sdk/node/test.mjs
```

Run this module from `sdk/node` with the Python environment active.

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

- `Client.local({ maxInstances: 4 })` caps concurrent instances. The default is unlimited.
- `await client.clearCache([id])` clears web and graphics caches in stopped profiles. Cookies, site storage and extension settings remain intact.
- `launch(id)` inherits `startup.waitMs` (default 0, maximum 3,600,000). Pass `{ waitMs: 0 }` to fail immediately when busy. The local driver reserves capacity for `finish()` and `stop()` while launches wait.
- Remote access uses `Client.remote(process.env.BB_API_URL, process.env.BB_API_KEY)`.
- `create` and `edit` save `locale`, `timezoneId`, `colorScheme` and `reducedMotion`. Launch and context overrides apply only to that session or context.
- Launch-time `browsing` overrides individual profile flags. New contexts inherit the session’s browsing settings.
- `ignoreUrls: true` skips startup pages. Choose either `startup.restoreTabs` or `startup.clearHistory`.
- `startupCookies` queues authorized test cookies for one import before navigation on the next successful launch. Profiles expose only `pendingCookieCount`. Pass `[]` to cancel the import.
- `newContext(proxy)` and `newContext({ proxy, preferences })` both accept HTTP or SOCKS5 proxies.
- Call `checkpoint()` before handing control to the console. After `finish()`, reconnect to a resident session with `client.connect(id)`. Use `stop()` to end it. Closing a local client stops its driver.
