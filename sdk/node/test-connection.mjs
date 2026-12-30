// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { Client, Session } from "./dist/index.js";

// Exercise connect and Session.attach with in-memory driver and CDP responses.
const require = createRequire(import.meta.url);
const entry = require.resolve("playwright-core");
const saved = require.cache[entry];
const owner = { id: "env", instanceId: "running" };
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

require.cache[entry] = { loaded: true, exports: { chromium } };
const cli = client();
try {
  // Automatic rollback opens a separate client, also backed by this fixture.
  Client.remote = client;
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
