// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { createRequire } from "node:module";
import { Client, Session } from "./dist/index.js";

// Exercise connect and Session.attach with in-memory driver and CDP responses.
const require = createRequire(import.meta.url);
const entry = require.resolve("playwright-core");
const saved = require.cache[entry];
const owner = { id: "env", instanceId: "e1".repeat(16) };
const pin = { instanceId: owner.instanceId };
const receipt = { ...owner, size: [960, 540], ws: "fixture" };
const calls = [];
const cleanup = new Error("disconnect");
const remote = Client.remote;
let attach, failClose;

function client() {
  const cli = remote("http://127.0.0.1:1", "fixture");
  cli.call = async (path, data) => {
    calls.push([path, data]);
    return receipt;
  };
  return cli;
}

const chromium = {
  async connectOverCDP(ws) {
    calls.push(ws);
    await attach?.();
    let connected = true;
    return {
      contexts: () => [{}],
      isConnected: () => connected,
      async close() {
        calls.push("disconnect");
        connected = false;
        if (failClose) throw cleanup;
      },
    };
  },
};
function checkBorrowed({ instanceId } = pin) {
  assert.deepEqual(calls.splice(0), [
    ["/v1/connect", { id: owner.id, instanceId }],
    "fixture",
    "disconnect",
  ]);
}

async function checkContextCleanup() {
  const original = chromium.connectOverCDP;
  const create = Client.remote;
  const api = client();
  const proxy = {
    server: "socks5://127.0.0.1:18082",
    username: "fixture",
    password: "fixture",
  };
  try {
    chromium.connectOverCDP = async () => ({
      contexts: () => [{}],
      isConnected: () => false,
      async close() {},
    });
    await assert.rejects(
      api.withConnection(owner.id, assert.fail, pin),
      /cdp_connect_failed/,
    );
    assert.deepEqual(calls.splice(0), [["/v1/connect", owner]]);
    for (const stage of [
      "early",
      "permission",
      "setup",
      "close",
      "silent",
      "failed",
      "client",
    ]) {
      let closed = false,
        connected = true,
        disconnects = 0,
        detached = 0,
        releases = 0;
      let settle;
      const context = Object.assign(new EventEmitter(), {
        isClosed: () => closed,
        async close() {
          if (closed) return;
          closed = true;
          this.emit("close");
        },
        async newPage() {
          return { async close() {} };
        },
        async newCDPSession() {
          return {
            async send() {
              return { targetInfo: { browserContextId: "page" } };
            },
          };
        },
        async setExtraHTTPHeaders() {
          throw new Error("setup");
        },
      });
      chromium.connectOverCDP = async () => ({
        contexts: () => [{}],
        isConnected: () => connected,
        async close() {
          disconnects++;
          await Promise.resolve();
          connected = false;
        },
        async newContext() {
          if (stage === "early") await context.close();
          return context;
        },
        async newBrowserCDPSession() {
          return {
            async send() {
              await context.close();
            },
            async detach() {
              detached++;
            },
          };
        },
      });
      api.call = async (path, body) => {
        if (path === "/v1/context-route") {
          assert.deepEqual(body, { ...owner, proxy });
          return { server: "socks5://127.0.0.1:1", routeId: "route" };
        }
        assert.equal(path, "/v1/context-route/release");
        assert.deepEqual(body, { ...owner, routeId: "route" });
        releases++;
        if (stage === "failed") throw new Error("cleanup failed");
        if (stage === "close")
          await new Promise((resolve) => (settle = resolve));
      };
      const session = await Session.attach(api, {
        ...receipt,
        browsing: {
          blockCamera: stage === "permission",
          doNotTrack: stage === "setup",
        },
      });
      session.info.instanceId = "other";
      if (["early", "permission", "setup"].includes(stage)) {
        await assert.rejects(
          session.newContext(proxy),
          stage === "setup" ? /invalid_browsing/ : /task_ended/,
        );
        assert(closed);
        assert.equal(releases, 1);
      } else {
        assert.equal(await session.newContext(proxy), context);
        if (stage !== "silent" && stage !== "client") await context.close();
      }
      let cleanupClients = 0;
      if (stage === "client") {
        await api.close();
        const call = api.call;
        api.call = async () => {
          throw new Error("driver_disconnected");
        };
        Client.remote = (_url, _key, { timeoutMs }) => {
          assert(timeoutMs <= 5000);
          return {
            call,
            async close() {
              cleanupClients++;
            },
          };
        };
      }
      let done = false;
      const disconnect = Promise.all([
        session.disconnect(),
        session.disconnect(),
      ]).then(() => (done = true));
      if (stage === "close") {
        await new Promise(setImmediate);
        assert(!done);
        settle();
      }
      await disconnect;
      assert.equal(releases, 1);
      assert.equal(detached, Number(stage === "permission"));
      assert.equal(context.listenerCount("close"), 0);
      await context.close();
      await session.disconnect();
      assert.equal(disconnects, 1);
      assert.equal(releases, 1);
      assert.equal(cleanupClients, Number(stage === "client"));
    }
  } finally {
    chromium.connectOverCDP = original;
    Client.remote = create;
    await api.close();
  }
}

require.cache[entry] = { loaded: true, exports: { chromium } };
const cli = client();
try {
  // Automatic rollback opens a separate client, also backed by this fixture.
  Client.remote = client;
  await checkContextCleanup();
  // Ending a listed instance requires no ticket or CDP connection.
  const selected = { id: "test_A-1", instanceId: "b2".repeat(16) };
  for (const value of [
    undefined,
    null,
    selected.id,
    {},
    Object.create(selected),
    ...[undefined, null, 1, [], "", " ", "bad/id", "x".repeat(65)].map(
      (id) => ({ ...selected, id }),
    ),
    ...[
      undefined,
      null,
      1,
      [],
      "",
      " ",
      "f".repeat(31),
      "a".repeat(33),
      "g".repeat(32),
      selected.instanceId.toUpperCase(),
      selected.instanceId + "\n",
    ].map((instanceId) => ({ ...selected, instanceId })),
  ]) {
    await assert.rejects(cli.stop(value), /invalid_request/);
    await assert.rejects(cli.finish(value), /invalid_request/);
  }
  assert.deepEqual(calls, []);
  const listing = client();
  const row = {
    ...selected,
    pid: 42,
    ws: "unused",
    ifStartId: "a".repeat(32),
    startId: "c".repeat(32),
  };
  listing.call = async (path, body) => {
    calls.push([path, body]);
    if (path === "/v1/instances") return [row];
    if (body.instanceId !== selected.instanceId)
      throw new Error("instance_changed");
    return {};
  };
  const [current] = await listing.instances();
  assert.deepEqual(await listing.finish(current), {});
  assert.deepEqual(await listing.stop(current), {});
  const stale = { ...selected, instanceId: "f".repeat(32) };
  await assert.rejects(listing.finish(stale), /instance_changed/);
  await assert.rejects(listing.stop(stale), /instance_changed/);
  assert.deepEqual(calls.splice(0), [
    ["/v1/instances", undefined],
    ["/v1/finish", selected],
    ["/v1/stop", selected],
    ["/v1/finish", stale],
    ["/v1/stop", stale],
  ]);
  await listing.close();
  await assert.rejects(cli.withConnection(owner.id, null), /invalid_callback/);
  await assert.rejects(
    cli.withConnection(owner.id, assert.fail, { instanceId: "" }),
    /invalid_request/,
  );
  assert.deepEqual(calls, []);
  await assert.rejects(
    cli.withConnection(owner.id, assert.fail, { instanceId: "old" }),
    /instance_changed/,
  );
  assert.deepEqual(calls.splice(0), [
    ["/v1/connect", { id: owner.id, instanceId: "old" }],
  ]);
  attach = () => {
    throw new Error("synthetic handshake");
  };
  await assert.rejects(
    cli.withConnection(owner.id, assert.fail, pin),
    /cdp_connect_failed/,
  );
  assert.deepEqual(calls.splice(0), [["/v1/connect", owner], "fixture"]);
  attach = undefined;

  const result = await cli.withConnection(
    owner.id,
    async (session) => {
      assert(session instanceof Session);
      assert.equal(session.info.ws, "");
      session.info.instanceId = "replacement";
      await Promise.resolve();
      assert.equal(calls.at(-1), "fixture");
      return 42;
    },
    pin,
  );
  assert.equal(result, 42);
  checkBorrowed();

  // A borrowed session owns only the CDP connection. Metadata edits cannot
  // retarget an explicit command, including one issued by a second client.
  for (const action of ["stop", "finish"]) {
    const peer = client();
    await cli.withConnection(
      owner.id,
      async ({ info }) => {
        Object.assign(info, selected);
        await peer.resources(info);
        await cli[action](info);
      },
      pin,
    );
    assert.deepEqual(calls.splice(0), [
      ["/v1/connect", owner],
      "fixture",
      ["/v1/instances/resources", owner],
      ["/v1/" + action, owner],
      "disconnect",
    ]);
    await peer.close();
  }

  failClose = true;
  const primary = new Error("callback");
  for (const [callback, failure] of [
    [
      () => {
        throw primary;
      },
      primary,
    ],
    [() => Promise.reject(null), null],
    [() => Promise.reject(0), 0],
  ]) {
    await assert.rejects(
      cli.withConnection(owner.id, callback, pin),
      (error) => error === failure,
    );
    checkBorrowed();
  }
  await assert.rejects(
    cli.withConnection(owner.id, () => "success", pin),
    (error) => error === cleanup,
  );
  checkBorrowed();
  failClose = false;

  for (const stage of ["handshake", "delivery", "callback"]) {
    const closing = client();
    attach = stage === "handshake" ? () => closing.close() : undefined;
    if (stage === "delivery") {
      const connect = closing.connect.bind(closing);
      closing.connect = async (...args) => {
        const session = await connect(...args);
        await closing.close();
        return session;
      };
    }
    if (stage === "callback") {
      const id = await closing.withConnection(owner.id, async (session) => {
        await closing.close();
        return session.info.instanceId;
      });
      assert.equal(id, owner.instanceId);
    } else {
      await assert.rejects(
        closing.withConnection(owner.id, assert.fail),
        /driver_disconnected/,
      );
    }
    checkBorrowed({});
    await assert.rejects(
      closing.withConnection(owner.id, assert.fail),
      /driver_disconnected/,
    );
    assert.deepEqual(calls, []);
  }

  const startId = "a1".repeat(16);
  const launch = ["/v1/start", { id: owner.id }];
  const start = ["/v1/start", { id: owner.id, requireAttachment: true }];
  const guard = { ...owner, ifStartId: startId };
  const stop = ["/v1/stop", guard];
  const finish = ["/v1/finish", guard];
  for (const value of [
    null,
    1,
    "",
    undefined,
    "f",
    "g".repeat(32),
    startId.toUpperCase(),
    startId + "a",
  ]) {
    receipt.startId = value;
    await assert.rejects(cli.launch(owner.id), /invalid_response/);
    assert.deepEqual(calls.splice(0), [launch]);
  }
  receipt.startId = startId;
  attach = () => {
    receipt.startId = "b".repeat(32);
    throw new Error("failed");
  };
  await assert.rejects(cli.launch(owner.id), /cdp_connect_failed/);
  assert.deepEqual(calls.splice(0), [launch, "fixture", stop]);

  receipt.startId = startId;
  attach = undefined;
  const startUrl = "https://example.test/read?a=b";
  const onePage = Object.freeze({ ignoreUrls: true, startUrl });
  for (const options of [
    { startUrl },
    { ...onePage, ignoreUrls: false },
    { ...onePage, ignoreUrls: 1 },
    { ...onePage, startUrl: null },
    { ...onePage, startUrl: undefined },
    { ...onePage, startUrl: [] },
    { ignoreUrls: true, start_url: startUrl },
    { ignore_urls: true, startUrl },
    { newPageUrl: startUrl, ignoreDefaultUrls: true },
  ]) {
    await assert.rejects(cli.launch(owner.id, options), /invalid_url_override/);
  }
  for (const options of [
    { ...pin, ...onePage },
    { ...pin, start_url: startUrl },
    { ...pin, ignore_urls: true },
    { ...pin, ignoreUrls: true },
    { ...pin, newPageUrl: startUrl },
    { ...pin, ignoreDefaultUrls: true },
  ]) {
    await assert.rejects(
      cli.connect(owner.id, options),
      /invalid_url_override/,
    );
    await assert.rejects(
      cli.withConnection(owner.id, assert.fail, options),
      /invalid_url_override/,
    );
  }
  assert.deepEqual(calls, []);
  await cli.withConnection(owner.id, () => {}, { ...owner, mode: "resident" });
  checkBorrowed();
  await cli.task(owner.id, () => {}, onePage);
  await cli.task(owner.id, () => {});
  assert.deepEqual(calls.splice(0), [
    ["/v1/start", { ...start[1], ignore_urls: true, start_url: startUrl }],
    "fixture",
    finish,
    "disconnect",
    start,
    "fixture",
    finish,
    "disconnect",
  ]);
  const pending = client();
  attach = () => pending.close();
  await assert.rejects(pending.launch(owner.id), /driver_disconnected/);
  assert.deepEqual(calls.splice(0), [launch, "fixture", stop, "disconnect"]);
  attach = undefined;
  const closing = client();
  const open = closing.launch.bind(closing);
  closing.launch = async (...args) => {
    const session = await open(...args);
    await closing.close();
    return session;
  };
  await assert.rejects(
    closing.task(owner.id, assert.fail),
    /driver_disconnected/,
  );
  assert.deepEqual(calls.splice(0), [start, "fixture", "disconnect", stop]);

  assert.equal(await cli.task(owner.id, () => 42), 42);
  assert.deepEqual(calls.splice(0), [start, "fixture", finish, "disconnect"]);

  // A successful explicit end can be followed by a restart before callback exit.
  for (const legacy of [false, true]) {
    for (const method of ["stop", "finish", "listed", "direct", "borrowed"]) {
      const active = client();
      const next = { ...owner, instanceId: "d2".repeat(16) };
      let running;
      const ends = [];
      active.call = async (path, ref) => {
        if (path === "/v1/start") {
          assert(!running);
          running = ends.length ? next : owner;
          return {
            ...running,
            size: [960, 540],
            ws: "fixture",
            ...(legacy ? {} : { startId }),
          };
        }
        if (path === "/v1/connect") {
          assert.deepEqual(ref, owner);
          return { ...running, size: [960, 540], ws: "fixture" };
        }
        ends.push([path, ref]);
        if (ref.instanceId !== running?.instanceId)
          throw new Error("instance_changed");
        running = undefined;
        return {};
      };
      const result = await active.task(owner.id, async (session) => {
        if (method === "borrowed") {
          await session.disconnect();
          await active.withConnection(owner.id, (s) => s.stop(), pin);
        } else if (method === "listed") {
          await active.stop(owner);
        } else if (method === "direct") {
          Object.assign(session.info, next);
          await active.finish(session.info);
        } else {
          await session[method]();
        }
        const replacement = await active.launch(owner.id);
        session.info.instanceId = replacement.info.instanceId;
        await replacement.disconnect();
        return 42;
      });
      assert.equal(result, 42);
      const finished = method === "finish" || method === "direct";
      assert.deepEqual(ends, [[finished ? "/v1/finish" : "/v1/stop", owner]]);
      assert.equal(running, next);
      assert.equal(
        calls.splice(0).filter((c) => c === "disconnect").length,
        method === "borrowed" ? 3 : 2,
      );
      await active.close();
    }
  }

  // A failed manual request must not suppress the task's guarded cleanup.
  const failed = client();
  const call = failed.call;
  failed.call = async (path, ref) => {
    const reply = await call(path, ref);
    if (path === "/v1/finish" && !ref.ifStartId)
      throw new Error("request_timeout");
    return reply;
  };
  await failed.task(owner.id, async () => {
    await assert.rejects(failed.finish(owner), /request_timeout/);
  });
  assert.deepEqual(calls.splice(0), [
    start,
    "fixture",
    ["/v1/finish", owner],
    finish,
    "disconnect",
  ]);
  await failed.close();

  for (const scenario of ["peer", "stale", "other", "failed", "missing"]) {
    const active = client();
    const peer = client();
    const rpc = active.call;
    active.call = async (path, ref) => {
      const reply = await rpc(path, ref);
      if (path === "/v1/stop" && scenario === "failed")
        throw new Error("request_timeout");
      if (path === "/v1/stop" && scenario === "missing")
        throw new Error("not_running");
      if (path === "/v1/finish") throw new Error("instance_changed");
      return reply;
    };
    await assert.rejects(
      active.task(owner.id, async (session) => {
        if (scenario === "peer") await peer.stop(owner);
        if (scenario === "stale")
          await active.stop({ ...owner, instanceId: "0".repeat(32) });
        if (scenario === "other") await active.stop({ ...owner, id: "other" });
        if (scenario === "failed")
          await assert.rejects(active.stop(owner), /request_timeout/);
        if (scenario === "missing") await session.stop();
      }),
      /instance_changed/,
    );
    assert.deepEqual(
      calls.splice(3),
      scenario === "missing" ? ["disconnect", finish] : [finish, "disconnect"],
    );
    assert.deepEqual(calls.splice(0, 2), [start, "fixture"]);
    assert.equal(calls.shift()[0], "/v1/stop");
    await active.close();
    await peer.close();
  }

  const cancelled = client();
  const abort = new DOMException("cancelled", "AbortError");
  // Losing a task to another caller must not look like a successful finish.
  for (const legacy of [false, true]) {
    const active = client();
    const peer = client();
    active.call = async (path, ref) => {
      calls.push([path, ref]);
      if (path !== "/v1/start") throw new Error("not_running");
      const info = { ...receipt };
      if (legacy) delete info.startId;
      return info;
    };
    for (const failure of [null, primary, abort]) {
      await assert.rejects(
        active.task(owner.id, async () => {
          await peer.stop(owner);
          if (failure) throw failure;
          return "unexpected success";
        }),
        (error) =>
          failure ? error === failure : error.message === "not_running",
      );
      assert.deepEqual(calls.splice(0), [
        start,
        "fixture",
        ["/v1/stop", owner],
        legacy ? ["/v1/finish", owner] : finish,
        "disconnect",
      ]);
    }
    // Explicit session cleanup stays idempotent even on older drivers.
    for (const action of ["stop", "finish"]) {
      const session = await active.launch(owner.id);
      await session[action]();
      assert.deepEqual(calls.splice(0), [
        launch,
        "fixture",
        ["/v1/" + action, owner],
        "disconnect",
      ]);
    }
    Client.remote = () => active;
    attach = () => {
      throw new Error("handshake failed");
    };
    try {
      await assert.rejects(
        active.task(owner.id, assert.fail),
        /cdp_connect_failed/,
      );
      assert.deepEqual(calls.splice(0), [
        start,
        "fixture",
        legacy ? ["/v1/stop", owner] : stop,
      ]);
    } finally {
      attach = undefined;
      Client.remote = client;
      await active.close();
      await peer.close();
    }
  }
  await assert.rejects(
    cancelled.task(owner.id, async (session) => {
      await session.stop();
      await cancelled.close();
      throw abort;
    }),
    (err) => err === abort,
  );
  assert.deepEqual(calls.splice(0), [
    start,
    "fixture",
    ["/v1/stop", owner],
    "disconnect",
  ]);

  for (const close of [false, true]) {
    const active = client();
    const error = new Error("callback failed");
    await assert.rejects(
      active.task(owner.id, async (session) => {
        assert(!("startId" in session.info));
        Object.assign(session.info, {
          startId: "c".repeat(32),
          instanceId: "new",
        });
        await session.checkpoint();
        await session.resources();
        if (close) await active.close();
        throw error;
      }),
      (failure) => failure === error,
    );
    assert.deepEqual(calls.splice(0), [
      start,
      "fixture",
      ["/v1/checkpoint", owner],
      ["/v1/instances/resources", owner],
      finish,
      "disconnect",
    ]);
    await active.close();
  }
  for (const action of ["stop", "finish"]) {
    const session = await cli.launch(owner.id);
    assert(!("startId" in session.info));
    await session[action]();
    assert.deepEqual(calls.splice(0), [
      launch,
      "fixture",
      ["/v1/" + action, owner],
      "disconnect",
    ]);
  }
  await cli.withConnection(
    owner.id,
    (session) => {
      assert(!("startId" in session.info));
    },
    pin,
  );
  checkBorrowed();
  delete receipt.startId;
  await cli.task(owner.id, () => {});
  assert.deepEqual(calls.splice(0), [
    start,
    "fixture",
    ["/v1/finish", owner],
    "disconnect",
  ]);
} finally {
  Client.remote = remote;
  await cli.close();
  if (saved) require.cache[entry] = saved;
  else delete require.cache[entry];
}
