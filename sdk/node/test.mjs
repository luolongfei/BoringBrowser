import { Client, Session } from "./dist/index.js";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import { mkdtemp, readdir, rm } from "node:fs/promises";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { inspect } from "node:util";

// Check public declarations as a strict consumer, without emitting test code.
execFileSync(
  process.execPath,
  [
    createRequire(import.meta.url).resolve("typescript/bin/tsc"),
    "--strict",
    "--noEmit",
    "--target",
    "ES2022",
    "--module",
    "NodeNext",
    "test-types.ts",
  ],
  { cwd: new URL(".", import.meta.url), stdio: "inherit" },
);

function readPreferences(page) {
  return page.evaluate(() => [
    navigator.language,
    Intl.DateTimeFormat().resolvedOptions().locale,
    Intl.DateTimeFormat().resolvedOptions().timeZone,
    matchMedia("(prefers-color-scheme: dark)").matches,
    matchMedia("(prefers-reduced-motion: reduce)").matches,
  ]);
}

async function checkTasks(client, data) {
  const { id } = await client.create({ name: "Scoped", mode: "persistent" });
  await assert.rejects(client.task(id, null), /invalid_callback/);
  const title = await client.task(
    id,
    async (session) => {
      assert.equal(session.info.mode, "temporary");
      await assert.rejects(client.delete(id), /environment_busy/);
      await session.page.setContent("<title>Scoped</title>");
      return session.page.title();
    },
    { mode: "temporary", waitMs: 0 },
  );
  assert.equal(title, "Scoped");
  assert.deepEqual(await client.instances(), []);
  assert(!(await readdir(data)).some((name) => name.startsWith("bb-")));

  const failure = new Error("synthetic");
  await assert.rejects(
    client.task(id, (session) => {
      assert.equal(session.info.mode, "persistent");
      throw failure;
    }),
    (error) => error === failure,
  );
  assert.deepEqual(await client.instances(), []);
  assert((await readdir(join(data, "profiles"))).includes(id));
  let generation;
  await assert.rejects(
    client.task(
      id,
      async (session) => {
        generation = session.info.instanceId;
        await session.page.setContent("<title>Still open</title>");
        throw failure;
      },
      { mode: "resident" },
    ),
    (error) => error === failure,
  );
  assert.equal((await client.detail(id)).instance.instanceId, generation);
  await assert.rejects(
    client.connect(id, { instanceId: "old" }),
    /instance_changed/,
  );
  const live = await client.connect(id, { instanceId: generation });
  assert.equal(await live.page.title(), "Still open");
  await live.stop();

  // A replacement can start during the callback. Mutating public metadata
  // must never redirect automatic cleanup to that new generation.
  let replacement;
  await assert.rejects(
    client.task(id, async (session) => {
      await session.stop();
      replacement = await client.launch(id);
      session.info.instanceId = replacement.info.instanceId;
      throw failure;
    }),
    (error) => error === failure,
  );
  assert.equal(
    (await client.detail(id)).instance.instanceId,
    replacement.info.instanceId,
  );
  await replacement.stop();
  assert.deepEqual(await client.delete(id), {});
  await assert.rejects(client.detail(id), /not_found/);
  assert(!(await readdir(join(data, "profiles"))).includes(id));
}

async function checkCleanupFailures() {
  const cli = Client.remote("http://127.0.0.1:1", "synthetic-credential");
  const primary = new Error("callback");
  const cleanup = new Error("finish");
  const calls = [];
  cli.launch = async (id, options) => {
    assert.equal(id, "env");
    assert.equal(options.requireAttachment, true);
    return {
      async finish() {
        calls.push("finish");
        throw cleanup;
      },
      async disconnect() {
        calls.push("disconnect");
        throw new Error("disconnect");
      },
    };
  };
  try {
    for (const failure of [primary, null, 0]) {
      await assert.rejects(
        cli.task("env", () => {
          throw failure;
        }),
        (error) => error === failure,
      );
      assert.deepEqual(calls.splice(0), ["finish", "disconnect"]);
    }
    await assert.rejects(
      cli.task("env", () => 123),
      (error) => error === cleanup,
    );
    assert.deepEqual(calls, ["finish", "disconnect"]);
  } finally {
    await cli.close();
  }
}

async function checkInheritedProxy(client, id) {
  const password = randomBytes(16).toString("hex");
  const expected =
    "Basic " + Buffer.from("local:" + password).toString("base64");
  const hits = new Set();
  const peer = createServer((request, response) => {
    const path = request.url;
    if (
      !["http://probe.test/parent", "http://probe.test/child"].includes(path)
    ) {
      response.writeHead(403).end();
    } else if (request.headers["proxy-authorization"] !== expected) {
      response
        .writeHead(407, { "Proxy-Authenticate": 'Basic realm="local"' })
        .end();
    } else {
      hits.add(path);
      response.writeHead(200, { "Cache-Control": "no-store" }).end("inherited");
    }
  });
  await new Promise((resolve) => peer.listen(0, "127.0.0.1", resolve));
  try {
    const session = await client.launch(id, {
      mode: "temporary",
      ignoreUrls: true,
      proxy: {
        server: "http://127.0.0.1:" + peer.address().port,
        username: "local",
        password,
      },
    });
    try {
      assert(!JSON.stringify(session.info).includes(password));
      const ctx = await session.newContext();
      const child = await ctx.newPage();
      const [res] = await Promise.all([
        child.goto("http://probe.test/child", { timeout: 10000 }),
        session.page.goto("http://probe.test/parent", { timeout: 10000 }),
      ]);
      assert.equal(await res.text(), "inherited");
      assert.equal(hits.size, 2);
      assert.deepEqual(session.context.pages(), [session.page]);
      await ctx.close();
    } finally {
      await session.stop();
    }
  } finally {
    peer.close();
    peer.closeAllConnections();
  }
}

async function checkContextProxies(session, expected) {
  const peer = createServer((request, response) => {
    if (request.url === "http://probe.test/echo") response.end("through-proxy");
    else response.writeHead(403).end();
  });
  await new Promise((resolve) => peer.listen(0, "127.0.0.1", resolve));
  const proxy = { server: "http://127.0.0.1:" + peer.address().port };
  try {
    for (const [options, values] of [
      [proxy, expected],
      [
        { proxy, preferences: { locale: "ja-JP" } },
        ["ja-JP", "ja-JP", "Asia/Tokyo", true, true],
      ],
    ]) {
      const ctx = await session.newContext(options);
      try {
        const page = await ctx.newPage();
        const response = await page.goto("http://probe.test/echo", {
          timeout: 10000,
        });
        assert.equal(await response.text(), "through-proxy");
        assert.deepEqual(await readPreferences(page), values);
      } finally {
        await ctx.close();
      }
    }
  } finally {
    peer.close();
    peer.closeAllConnections();
  }
}

async function checkBrowsing(session) {
  const original = structuredClone(session.info);
  // Mutating exposed metadata cannot change the next context's effective settings.
  session.info.size[0] += 100;
  session.info.preferences.locale = "ja-JP";
  session.info.browsing.doNotTrack = false;
  const received = [];
  const site = createServer((req, res) => {
    received.push([req.url, req.headers.dnt]);
    if (req.url === "/")
      res
        .writeHead(200, { "Content-Type": "text/html" })
        .end(
          '<link rel="icon" href="data:,"><audio src="/media" preload="auto"></audio>',
        );
    else if (req.url === "/small" || req.url === "/large") {
      const svg =
        '<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>';
      const body = svg.padEnd(req.url === "/small" ? 1023 : 1024);
      res
        .writeHead(200, {
          "Content-Type": "image/svg+xml",
          "Content-Length": String(body.length),
        })
        .end(body);
    } else res.writeHead(404).end();
  });
  await new Promise((resolve) => site.listen(0, "127.0.0.1", resolve));
  try {
    const ctx = await session.newContext();
    try {
      assert.equal(ctx.pages().length, 0);
      const page = await ctx.newPage();
      assert.deepEqual(page.viewportSize(), {
        width: original.size[0],
        height: original.size[1],
      });
      assert.equal(
        (await readPreferences(page))[0],
        original.preferences.locale,
      );
      await page.goto("http://127.0.0.1:" + site.address().port + "/");
      await page.waitForFunction(() => !!document.querySelector("audio").error);
      assert.deepEqual(received, [["/", "1"]]);
      const loaded = await page.evaluate(() =>
        Promise.all(
          ["/small", "/large"].map(
            (src) =>
              new Promise((resolve) => {
                const el = new Image();
                const timer = setTimeout(() => resolve("timeout"), 8000);
                el.onload = () => {
                  clearTimeout(timer);
                  resolve(el.naturalWidth);
                };
                el.onerror = () => {
                  clearTimeout(timer);
                  resolve(0);
                };
                el.src = src;
              }),
          ),
        ),
      );
      assert.deepEqual(loaded, [1, 0]);
      const [location, read, write] = await page.evaluate(() =>
        Promise.all(
          ["geolocation", "clipboard-read", "clipboard-write"].map(
            async (name) => (await navigator.permissions.query({ name })).state,
          ),
        ),
      );
      assert.equal(location, "denied");
      assert.equal(read, "denied");
      assert.notEqual(write, "denied");
    } finally {
      await ctx.close();
    }
  } finally {
    Object.assign(session.info, original);
    site.close();
    site.closeAllConnections();
  }
}

// A local test may inherit the developer's desktop configuration.
delete process.env.BB_DESKTOP;
const data = await mkdtemp(join(tmpdir(), "bb-ts-"));
assert.throws(() => Client.local({ maxInstances: 0 }), /invalid_max_instances/);
const client = Client.local({
  python: process.env.PYTHON,
  data,
  maxInstances: 1,
});
try {
  const browsing = {
    blockLocation: true,
    blockImages: true,
    imageLimitKiB: 1,
    blockMedia: true,
    blockClipboardRead: true,
    limitAutoplay: true,
    doNotTrack: true,
  };
  const startup = { waitMs: 35, showHome: true, windowSize: [1366, 768] };
  const server = "http://127.0.0.1:1";
  const created = await client.create({
    name: "Local test",
    mode: "resident",
    platform: "Testing",
    tags: ["local"],
    proxy: {
      server,
      username: "local",
      password: randomBytes(16).toString("hex"),
    },
    startup,
    browsing: { ...browsing, muteAudio: true },
    locale: "de-DE",
    timezoneId: "UTC",
    colorScheme: "dark",
  });
  const { id } = created;
  assert.deepEqual(await client.groups(), [
    { id: created.groupId, groupName: created.groupName },
  ]);
  assert.equal(created.groupId, "default");
  assert.equal(created.seq, 1);
  assert.equal(created.effectivePolicy, "fixed");
  assert.equal(created.instance, null);
  assert.deepEqual(created.proxy, { server, authenticated: true });
  assert.deepEqual(await client.detail(id), created);
  assert.deepEqual(await client.environments(), [created]);
  for (const filters of [
    { groupId: "other" },
    { name: "other" },
    { ids: ["other"] },
  ])
    assert.deepEqual(await client.environments(filters), []);
  assert.deepEqual(await client.edit(id, { proxy: { server } }), {
    ...created,
    proxy: { server, authenticated: false },
  });
  const edited = await client.edit(id, {
    reducedMotion: "reduce",
    proxy: null,
  });
  assert.deepEqual(edited, {
    ...created,
    reducedMotion: "reduce",
    proxy: null,
  });
  await assert.rejects(client.displays(), /desktop_disabled/);
  await assert.rejects(
    client.arrangeWindows({ type: "box", col: 2, width: 600, height: 360 }),
    /desktop_disabled/,
  );
  await assert.rejects(
    client.arrangeWindows({ flexible: true }),
    /desktop_disabled/,
  );
  await assert.rejects(client.launch(id, { headed: true }), /desktop_disabled/);
  await assert.rejects(client.launch(id, { headed: 1 }), /invalid_request/);
  await assert.rejects(
    client.arrangeWindows({ flexible: "false" }),
    /invalid_request/,
  );
  assert.deepEqual(await client.cacheUsage([id]), {
    profiles: 1,
    directories: 0,
    files: 0,
    bytes: 0,
    partial: false,
  });
  assert.deepEqual(await client.clearCache([id]), {
    profiles: 1,
    directories: 0,
  });
  const saved = await client.detail(id);
  assert.deepEqual(saved, edited);
  assert.equal(saved.platform, "Testing");
  assert.deepEqual(saved.tags, ["local"]);
  assert.deepEqual(saved.startup, startup);
  assert.deepEqual(saved.browsing, { ...browsing, muteAudio: true });
  await assert.rejects(client.edit(id, { account: {} }), /forbidden/);
  await assert.rejects(
    client.call("/v1/environments/account", { id }),
    /forbidden/,
  );
  await assert.rejects(client.launch(id, { waitMs: null }), /invalid_wait/);
  await assert.rejects(
    client.launch(id, { browsing: { muteAudio: 1 } }),
    /invalid_browsing/,
  );
  await assert.rejects(
    client.launch(id, { preferences: { args: ["--invalid"] } }),
    /invalid_preferences/,
  );
  const s = await client.launch(id, {
    headed: false,
    preferences: { locale: "en-gb", timezoneId: "Asia/Tokyo" },
    browsing: { muteAudio: false },
  });
  const [active] = await client.instances();
  assert.equal(active.state, "running");
  assert(!("ws" in active));
  assert.deepEqual({ ...active, ws: "" }, s.info);
  assert.deepEqual((await client.detail(id)).instance, active);
  assert.deepEqual(await client.environments({ ids: [id] }), [
    { ...saved, instance: active },
  ]);
  if (process.platform === "linux") {
    const sample = await s.resources();
    assert.equal(sample.id, id);
    assert.equal(sample.instanceId, active.instanceId);
    assert(Number.isInteger(sample.processes) && sample.processes > 0);
    assert(Number.isFinite(sample.sampleMs) && sample.sampleMs > 0);
    for (const value of [sample.pssMiB, sample.cpuPercent])
      assert(value === null || (Number.isFinite(value) && value >= 0));
  } else {
    await assert.rejects(s.resources(), /resources_unavailable/);
  }
  assert.equal(await s.page.title(), "BoringBrowser");
  assert.deepEqual(s.info.browsing, browsing);
  await checkBrowsing(s);
  await assert.rejects(client.launch(id), /wait_timeout/);
  await assert.rejects(client.launch(id, { waitMs: 0 }), /environment_busy/);
  await assert.rejects(client.clearCache([id]), /environment_busy/);
  await assert.rejects(client.cacheUsage([id]), /environment_busy/);
  const alternative = await client.create({
    name: "Queued",
    mode: "temporary",
    startupCookies: [{ cookie: "lang=demo", hostname: "example.test" }],
  });
  assert.equal(alternative.pendingCookieCount, 1);
  assert(!("startupCookies" in alternative));
  const cleared = await client.edit(alternative.id, { startupCookies: [] });
  assert.equal(cleared.pendingCookieCount, 0);
  await assert.rejects(client.launch(alternative.id), /instance_limit/);
  const expected = ["en-GB", "en-GB", "Asia/Tokyo", true, true];
  assert.deepEqual(s.info.preferences, {
    locale: "en-GB",
    timezoneId: "Asia/Tokyo",
    colorScheme: "dark",
    reducedMotion: "reduce",
  });
  const site = createServer((req, res) => {
    res
      .writeHead(200, {
        "Content-Type": "text/html",
        "Cache-Control": "no-store",
        "X-Test-Language": req.headers["accept-language"]?.split(",")[0] ?? "",
      })
      .end("<!doctype html><link rel=icon href=data:,>");
  });
  await new Promise((resolve) => site.listen(0, "127.0.0.1", resolve));
  try {
    async function verify(page, values) {
      const blank = await readPreferences(page);
      const response = await page.goto(
        "http://127.0.0.1:" + site.address().port + "/",
      );
      assert.deepEqual(blank, values);
      assert.deepEqual(await readPreferences(page), values);
      assert.equal(await response.headerValue("x-test-language"), values[0]);
    }
    const main = s.page;
    await verify(main, expected);
    const alternate = {
      locale: "fr-FR",
      timezoneId: "Europe/Paris",
      colorScheme: "light",
      reducedMotion: "no-preference",
    };
    for (const [preferences, values] of [
      [alternate, ["fr-FR", "fr-FR", "Europe/Paris", false, false]],
      [undefined, expected],
    ]) {
      const context = await s.newContext({ preferences });
      try {
        await verify(await context.newPage(), values);
        assert.deepEqual(s.context.pages(), [main]);
      } finally {
        await context.close();
      }
    }
  } finally {
    site.close();
    site.closeAllConnections();
  }
  await checkContextProxies(s, expected);
  for (const [preferences, error] of [
    [{ args: ["--invalid"] }, /invalid_preferences/],
    [{ locale: "en_US" }, /invalid_locale/],
    [{ timezoneId: "../UTC" }, /invalid_timezone/],
    [{ timezoneId: "Unknown/Zone" }, /invalid_timezone/],
    [{ colorScheme: "invalid" }, /invalid_color_scheme/],
    [{ reducedMotion: false }, /invalid_reduced_motion/],
  ]) {
    await assert.rejects(s.newContext({ preferences }), error);
  }
  assert.deepEqual(await readPreferences(s.page), expected);
  assert.equal(s.info.policy, "fixed");
  assert.equal(s.info.ws, "");
  await s.page.setContent('<input id="check"/>');
  await s.page.fill("input", "original");
  await s.finish();
  const again = await client.connect(id);
  assert.equal(again.info.instanceId, s.info.instanceId);
  assert.deepEqual(again.info.preferences, s.info.preferences);
  assert.deepEqual(again.info.browsing, browsing);
  assert.deepEqual(await readPreferences(again.page), expected);
  assert.equal(await again.page.inputValue("input"), "original");
  await again.stop();
  await again.stop();
  await assert.rejects(s.resources(), /not_running/);
  const temp = await client.launch(id, { mode: "temporary", ignoreUrls: true });
  assert.equal(temp.info.policy, "random");
  assert.notEqual(await temp.page.title(), "BoringBrowser");
  assert.deepEqual(temp.info.browsing, saved.browsing);
  assert.deepEqual(await readPreferences(temp.page), [
    "de-DE",
    "de-DE",
    "UTC",
    true,
    true,
  ]);
  await assert.rejects(again.stop(), /instance_changed/);
  await assert.rejects(client.resources(active), /instance_changed/);
  await temp.finish();
  const fixed = await client.launch(id, { mode: "temporary", policy: "fixed" });
  assert.equal(fixed.info.policy, "fixed");
  await assert.rejects(client.launch(id, { waitMs: 30 }), /wait_timeout/);
  const [next] = await Promise.all([
    client.launch(id, { mode: "temporary", waitMs: 3000 }),
    (async () => {
      const [active] = await client.instances();
      assert.equal(active.instanceId, fixed.info.instanceId);
      await fixed.finish();
    })(),
  ]);
  assert.notEqual(next.info.instanceId, fixed.info.instanceId);
  await next.stop();
  const raw = await client.call("/browser/open", { id: alternative.id });
  const token = new URL(raw.ws).pathname.split("/").at(-1);
  const original = JSON.stringify(raw);
  const attached = await Session.attach(client, raw);
  try {
    assert.equal(attached.info.ws, "");
    assert(!("http" in attached.info || "httpUrl" in attached.info));
    assert(!inspect(attached).includes(token));
    attached.info.size[0] += 100;
    attached.info.browsing.doNotTrack = true;
    assert(JSON.stringify(raw) === original);
    assert(
      [raw.ws, raw.http, raw.httpUrl].every((value) => value.includes(token)),
    );
  } finally {
    await attached.stop();
  }
  await checkInheritedProxy(client, id);
  await checkTasks(client, data);
  await checkCleanupFailures();
  assert.deepEqual(await client.instances(), []);
  assert.deepEqual(await client.detail(id), saved);
  await client.launch(id, { mode: "temporary" });
  const interrupted = assert.rejects(
    client.launch(id, { waitMs: 60_000 }),
    /driver_disconnected/,
  );
  assert.deepEqual(await client.call("/v1/health"), { ok: true });
  await Promise.all([client.close(), client.close(), interrupted]);
  assert(!(await readdir(data)).some((name) => name.startsWith("bb-")));
  console.log(
    "TypeScript preferences, context isolation, resident reconnect, concurrent waits and shutdown passed",
  );
} finally {
  await Promise.all([client.close(), client.close()]);
  await rm(data, { recursive: true, force: true });
}
const failed = Client.local({ python: join(data, "missing-python") });
await assert.rejects(failed.call("/v1/groups"), /driver_disconnected/);
await failed.close();

async function checkRemoteWaits() {
  const paths = [
    "/v1/start",
    "/browser/open",
    "/v1/checkpoint",
    "/v1/ack-pause",
  ];
  const held = [...paths, "/v1/health"];
  const received = [];
  let closed = 0,
    redirects = 0;
  const peer = createServer((req, res) => {
    req.resume();
    const key = req.headers["x-api-key"];
    if (key === "closing-test") {
      received.push(req.url);
      res.once("close", () => {
        if (++closed === held.length) peer.emit("released");
      });
      // Cover cancellation both before headers and partway through JSON.
      if (req.url !== "/v1/start") res.write('{"success":true,');
      if (received.length === held.length) peer.emit("pending");
      return;
    }
    if (key === "redirect-test") {
      redirects++;
      return res.writeHead(307, { location: "/untrusted" }).end();
    }
    const timer = setTimeout(() => {
      res.end(JSON.stringify({ success: true, data: req.url }));
    }, 160);
    res.once("close", () => clearTimeout(timer));
  });
  await new Promise((resolve) => peer.listen(0, "127.0.0.1", resolve));
  const url = "http://127.0.0.1:" + peer.address().port;
  const closing = Client.remote(url, "closing-test");
  const other = Client.remote(url + "/prefix/", "waiting-test", {
    timeoutMs: 60,
  });
  const redirect = Client.remote(url, "redirect-test");
  try {
    // The driver may apply a saved wait to both launch endpoints.
    const delayed = Promise.all(
      paths.map((path) => other.call(path, { id: "测试" })),
    );
    const pending = once(peer, "pending", {
      signal: AbortSignal.timeout(3000),
    });
    const cancelled = held.map((path) =>
      assert.rejects(closing.call(path), /driver_disconnected/),
    );
    await pending;
    const released = once(peer, "released", {
      signal: AbortSignal.timeout(3000),
    });
    await Promise.all([
      closing.close(),
      closing.close(),
      released,
      ...cancelled,
    ]);
    assert.deepEqual(received.sort(), held.sort());
    assert.deepEqual(
      await delayed,
      paths.map((path) => "/prefix" + path),
    );
    await assert.rejects(
      other.call("/v1/start", { wait_ms: 0 }),
      /request_timeout/,
    );
    await assert.rejects(
      other.call("/v1/start", { wait_ms: null }),
      /invalid_wait/,
    );
    await assert.rejects(
      redirect.call("/v1/checkpoint"),
      /driver_disconnected/,
    );
    assert.equal(redirects, 1);
    await assert.rejects(closing.call("/v1/health"), /driver_disconnected/);
  } finally {
    await Promise.all([closing.close(), other.close(), redirect.close()]);
    peer.close();
    peer.closeAllConnections();
  }
}

await checkRemoteWaits();
const layoutRequests = [];
const resourceRequests = [];
const lifecycleRequests = [];
const ref = { id: "environment", instanceId: "current" };
const sample = {
  ...ref,
  processes: 3,
  pssMiB: null,
  cpuPercent: 0,
  sampleMs: 502,
};
const server = createServer(async (req, res) => {
  if (req.url === "/slow") return;
  if (req.url === "/bad") return res.end("bad response");
  if (req.headers["x-api-key"] !== "synthetic-credential")
    return res
      .writeHead(401)
      .end(JSON.stringify({ success: false, code: "unauthorized" }));
  res.setHeader("Content-Type", "application/json");
  if (
    [
      "/v1/connect",
      "/v1/start",
      "/v1/stop",
      "/v1/environments/delete",
    ].includes(req.url)
  ) {
    let body = "";
    for await (const chunk of req) body += chunk;
    const args = JSON.parse(body);
    lifecycleRequests.push([req.url, args]);
    const instance = {
      id: args.id,
      instanceId: "current",
      ws: "ws://127.0.0.1:1/connect/synthetic-ticket",
    };
    if (args.id === "malformed") delete instance.instanceId;
    if (args.id === "mismatched") instance.id = "other";
    return res.end(
      JSON.stringify({
        success: true,
        data:
          req.url === "/v1/connect" || req.url === "/v1/start" ? instance : {},
      }),
    );
  }
  if (req.url === "/v1/instances/resources") {
    let body = "";
    for await (const chunk of req) body += chunk;
    resourceRequests.push(JSON.parse(body));
    return res.end(JSON.stringify({ success: true, data: sample }));
  }
  if (req.url === "/alldisplays" || req.url.startsWith("/windowbounds")) {
    let body = "";
    for await (const chunk of req) body += chunk;
    layoutRequests.push([req.url, JSON.parse(body)]);
  }
  res.end(JSON.stringify({ success: true, data: { ok: true } }));
});
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const base = "http://127.0.0.1:" + server.address().port;
for (const suffix of ["?", "#", "?token=test", "#fragment"])
  assert.throws(() => Client.remote(base + suffix, "test"), /invalid_api_url/);
for (const missing of [undefined, "", " "])
  assert.throws(() => Client.remote(base, missing), /invalid_api_key/);
const remote = Client.remote(base, "synthetic-credential");
try {
  assert(!inspect(remote).includes("synthetic-credential"));
  for (const path of ["//other", "/../v1/start", "/v1/start?", "/v1/%20"])
    await assert.rejects(remote.call(path), /invalid_api_path/);
  assert.deepEqual(await remote.call("/v1/health"), { ok: true });
  assert.deepEqual(
    await remote.resources({
      ...ref,
      state: "running",
      ws: "synthetic-ticket",
    }),
    sample,
  );
  assert.deepEqual(resourceRequests, [ref]);
  const diagonal = {
    type: "diagonal",
    width: 600,
    height: 360,
    offsetX: -20,
    offsetY: 20,
    startX: 60,
    ids: ["first", "second"],
  };
  await remote.displays();
  await remote.arrangeWindows(diagonal);
  await remote.arrangeWindows({ flexible: true, screenId: 1, seqlist: [] });
  assert.deepEqual(layoutRequests, [
    ["/alldisplays", {}],
    ["/windowbounds", diagonal],
    ["/windowbounds/flexable", { screenId: 1, seqlist: [] }],
  ]);
  await assert.rejects(remote.call("/bad"), /invalid_response/);
  await assert.rejects(
    Client.remote(base, "invalid").call("/v1/groups"),
    /unauthorized/,
  );
  await assert.rejects(
    Client.remote(base, "synthetic-credential", { timeoutMs: 50 }).call(
      "/slow",
    ),
    /request_timeout/,
  );
  await assert.rejects(
    remote.connect("test"),
    (err) =>
      err.message === "cdp_connect_failed" &&
      !err.stack.includes("synthetic-ticket"),
  );
  await assert.rejects(
    remote.connect("test", { instanceId: "" }),
    /invalid_request/,
  );
  await assert.rejects(
    remote.connect("test", { instanceId: "old" }),
    /instance_changed/,
  );
  await assert.rejects(
    remote.task("test", () => assert.fail()),
    /cdp_connect_failed/,
  );
  await assert.rejects(remote.launch("malformed"), /invalid_response/);
  await assert.rejects(remote.launch("mismatched"), /invalid_response/);
  await remote.delete("test");
  assert.deepEqual(lifecycleRequests, [
    ["/v1/connect", { id: "test" }],
    ["/v1/connect", { id: "test", instanceId: "old" }],
    ["/v1/start", { id: "test", requireAttachment: true }],
    ["/v1/stop", { id: "test", instanceId: "current" }],
    ["/v1/start", { id: "malformed" }],
    ["/v1/start", { id: "mismatched" }],
    ["/v1/environments/delete", { id: "test" }],
  ]);
  console.log("TypeScript HTTP error handling, timeout and redaction passed");
} finally {
  await remote.close();
  server.close();
  server.closeAllConnections();
}
