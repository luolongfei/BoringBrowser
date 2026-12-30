// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { setImmediate } from "node:timers/promises";
import { Script } from "node:vm";
import ts from "typescript";
import * as vue from "vue";
import { compileScript, parse } from "vue/compiler-sfc";
import * as tickets from "./src/controlTickets.ts";
import * as polling from "./src/viewerPoll.ts";

// Run the actual SFC setup with Vue reactivity and a synthetic transport.
// No DOM, browser process or external connection is needed.
const source = readFileSync(new URL("src/Viewer.vue", import.meta.url), "utf8");
const { content } = compileScript(parse(source).descriptor, { id: "viewer" });
const script = new Script(
  ts.transpileModule(content, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
    },
  }).outputText,
);

class ApiError extends Error {
  constructor(code) {
    super("fixture-" + code);
    this.code = code;
  }
}

function mount(t, read) {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const window = Object.assign(new EventTarget(), { setTimeout });
  const document = Object.assign(new EventTarget(), { hidden: false });
  let start, stop;
  const modules = {
    vue: {
      ...vue,
      onMounted: (fn) => (start = fn),
      onBeforeUnmount: (fn) => (stop = fn),
    },
    "./controlTickets": tickets,
    "./viewerPoll": polling,
    "./api": {
      ApiError,
      api: (url, _, signal) => read(url.split("/").at(-1), signal),
    },
    "./i18n": { t: (value) => value },
    "ant-design-vue": {},
    "@phosphor-icons/vue": {},
  };
  const exports = {};
  script.runInNewContext({
    exports,
    require: (name) => modules[name],
    window,
    document,
    clearTimeout,
    AbortController,
    performance,
  });
  const scope = vue.effectScope();
  const env = { id: "profile", instance: { instanceId: "instance" } };
  const state = scope.run(() =>
    exports.default.setup({ env }, { expose() {} }),
  );
  start();
  function close() {
    if (!scope.active) return;
    stop();
    scope.stop();
  }
  t.after(() => {
    close();
    tickets.clearControlTickets();
  });
  return {
    state,
    close,
    async tick(ms = 0) {
      await setImmediate();
      t.mock.timers.tick(ms);
      await setImmediate();
    },
    online() {
      window.dispatchEvent(new Event("online"));
    },
    hide(hidden) {
      document.hidden = hidden;
      document.dispatchEvent(new Event("visibilitychange"));
    },
  };
}

const frame = { image: "fixture", state: "running" };
const claim = () =>
  tickets.useControlTicket("instance").request(async () => ({
    ticket: "synthetic",
    reconnectSeconds: 3,
  }));

test("failed frames back off up to 15s and resume immediately when online", async (t) => {
  let count = 0,
    down = true;
  const viewer = mount(t, async (op) => {
    assert.equal(op, "snapshot");
    count++;
    if (down) throw new Error("offline");
    return frame;
  });
  for (const delay of [1500, 3000, 6000, 12000, 15000, 15000]) {
    const before = count;
    await viewer.tick(delay - 1);
    assert.equal(count, before);
    await viewer.tick(1);
    assert.equal(count, before + 1);
  }
  assert.ok(viewer.state.warning.value);
  down = false;
  viewer.online();
  viewer.online();
  await viewer.tick();
  assert.equal(count, 8);
  assert.equal(viewer.state.warning.value, "");
  await viewer.tick(1500);
  assert.equal(count, 9);
});

test("frame retries do not delay a short lease or wake a suspended viewer", async (t) => {
  await claim();
  let beats = 0,
    frames = 0;
  const viewer = mount(t, async (op) => {
    if (op === "heartbeat") {
      beats++;
      return { state: "paused", reconnectSeconds: 3 };
    }
    frames++;
    throw new Error("offline");
  });
  for (let i = 0; i < 7; i++) await viewer.tick(1000);
  assert.equal(beats, 8);
  assert.equal(frames, 3);
  viewer.hide(true);
  viewer.online();
  await viewer.tick(30000);
  assert.equal(beats, 8);
  assert.equal(frames, 3);
  viewer.hide(false);
  await viewer.tick();
  assert.equal(beats, 9);
  assert.equal(frames, 4);
  viewer.close();
  viewer.online();
  await viewer.tick(30000);
  assert.equal(beats, 9);
  assert.equal(frames, 4);
});

test("a frame or reconnect cannot erase or replay a failed input", async (t) => {
  await claim();
  let sends = 0,
    down = false;
  const viewer = mount(t, async (op) => {
    if (op === "key" && ++sends === 1) throw new ApiError("operation_failed");
    if (down) throw new Error("offline");
    return { image: "fixture", state: "paused", reconnectSeconds: 3 };
  });
  const { state } = viewer;
  await viewer.tick();
  await state.send("key", { key: "PageDown" });
  await viewer.tick(100);
  assert.equal(state.warning.value, "fixture-operation_failed");
  down = true;
  await viewer.tick(1000);
  assert.equal(state.interactive.value, false);
  assert.equal(state.warning.value, "fixture-operation_failed");
  down = false;
  viewer.online();
  state.refresh();
  await viewer.tick();
  assert.equal(state.interactive.value, true);
  assert.equal(state.warning.value, "fixture-operation_failed");
  assert.equal(sends, 1);
  await state.send("key", { key: "PageUp" });
  assert.equal(sends, 2);
  assert.equal(state.warning.value, "");
});

test("a hidden viewer ignores delayed data and a replaced instance stops retrying", async (t) => {
  const stale = Promise.withResolvers();
  let count = 0,
    first;
  const viewer = mount(t, async (_, signal) => {
    if (++count === 1) {
      first = signal;
      return stale.promise;
    }
    throw new ApiError("instance_changed");
  });
  viewer.hide(true);
  assert.equal(first.aborted, true);
  viewer.hide(false);
  await viewer.tick();
  stale.resolve(frame);
  viewer.online();
  await viewer.tick(60000);
  assert.equal(count, 2);
  assert.equal(viewer.state.image.value, "");
  assert.equal(viewer.state.warning.value, "fixture-instance_changed");
});

test("a healthy snapshot cannot verify a failed heartbeat", async (t) => {
  await claim();
  let beats = 0;
  const viewer = mount(t, async (op) => {
    if (op === "heartbeat" && ++beats === 1)
      throw new ApiError("driver_unavailable");
    return { image: "fixture", state: "paused", reconnectSeconds: 3 };
  });
  await viewer.tick(800);
  assert.equal(viewer.state.warning.value, "fixture-driver_unavailable");
  assert.equal(viewer.state.interactive.value, false);
  viewer.state.refresh();
  await viewer.tick();
  assert.equal(beats, 2);
  assert.equal(viewer.state.interactive.value, true);
  assert.equal(viewer.state.warning.value, "");
});

test("closing retains an in-flight grant for reconnection without starting reads", async (t) => {
  const claim = Promise.withResolvers();
  const calls = [];
  const viewer = mount(t, async (op) => {
    calls.push(op);
    return op === "request" ? claim.promise : frame;
  });
  await viewer.tick();
  const pending = viewer.state.send("request");
  viewer.close();
  claim.resolve({ ticket: "synthetic" });
  await pending;
  viewer.online();
  await viewer.tick(30000);
  assert.equal(tickets.useControlTicket("instance").token.value, "synthetic");
  assert.deepEqual(calls, ["snapshot", "request"]);
});
