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

function mount(t, read, autoLoad = true) {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const window = Object.assign(new EventTarget(), {
    setTimeout,
    visualViewport: Object.assign(new EventTarget(), { scale: 1 }),
  });
  const document = Object.assign(new EventTarget(), { hidden: false });
  const calls = [];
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
      api(url, data, signal) {
        const op = url.split("/").at(-1);
        const body = JSON.parse(JSON.stringify(data));
        calls.push({ op, body });
        return read(op, signal, body);
      },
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
    WheelEvent: { DOM_DELTA_LINE: 1, DOM_DELTA_PAGE: 2 },
    performance,
  });
  const scope = vue.effectScope();
  const env = vue.reactive({
    id: "profile",
    instance: { instanceId: "instance" },
  });
  const state = scope.run(() =>
    exports.default.setup({ env }, { expose() {} }),
  );
  // Mirror the native load event without a DOM or an image decoder.
  if (autoLoad)
    scope.run(() =>
      vue.watch(state.image, (src) => {
        const node = src
          ? { src, complete: true, naturalWidth: 800 }
          : undefined;
        state.frameImage.value = node;
        if (node) state.imageResult({ type: "load", currentTarget: node });
      }),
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
    document,
    window,
    close,
    bodies(op) {
      return calls.filter((call) => call.op === op).map((call) => call.body);
    },
    replace(instanceId) {
      env.instance = { instanceId };
    },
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
  // Older drivers return no tab metadata. Keep their input contract.
  assert.equal(state.tab.value, undefined);
  assert(
    viewer.bodies("snapshot").every((body) => body.tabs && !("tabId" in body)),
  );
  assert(viewer.bodies("key").every((body) => !("tabId" in body)));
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

const first = {
  id: "first-tab",
  position: 1,
  count: 2,
  previous: null,
  next: "other-tab",
};
const second = {
  id: first.next,
  position: 2,
  count: 2,
  previous: first.id,
  next: null,
};
const paused = { state: "paused", reconnectSeconds: 3 };
const snapshot = (tabId, state = "paused") => {
  const tab = tabId === second.id ? second : first;
  return { image: tab.id, state, tab };
};
const manualStatus = "只读查看 · 申请接管后可操作";
const scriptStatus = "只读查看 · 自动化继续运行";
const confirming = "正在确认接管，确认前只能查看。";

const staticPreview = (id = first.id) => ({
  ...snapshot(id, "running"),
  image: "unchanged",
  operatorOnly: true,
});

for (const firstReply of ["heartbeat", "snapshot"]) {
  test(`expired control reports the same warning with ${firstReply} first`, async (t) => {
    await claim();
    const beat = Promise.withResolvers();
    const preview = Promise.withResolvers();
    let expired = false;
    const view = mount(t, async (op) => {
      if (op === "heartbeat") return expired ? beat.promise : paused;
      if (expired && op === "snapshot") return preview.promise;
      return { ...staticPreview(), state: "paused" };
    });
    await view.tick();
    assert(view.state.interactive.value);
    view.hide(true);
    await view.tick(3001);
    expired = true;
    view.hide(false);
    const end = () => beat.reject(new ApiError("control_expired"));
    const resume = () => preview.resolve(staticPreview());
    if (firstReply === "heartbeat") end();
    else resume();
    await view.tick();
    if (firstReply === "heartbeat") resume();
    else end();
    await view.tick();
    assert.equal(view.state.warning.value, "fixture-control_expired");
    assert.equal(view.state.token.value, "");
    assert.equal(view.state.status.value, manualStatus);
    assert(view.state.canRequest.value);
    await view.state.send("key", { key: "ArrowDown" });
    assert.equal(view.bodies("key").length, 0);
  });
}

test("a cancelled reservation cannot report an expired pause", async (t) => {
  await claim();
  const heartbeat = Promise.withResolvers();
  let pending = true;
  const view = mount(t, async (op) =>
    op === "heartbeat"
      ? heartbeat.promise
      : { ...staticPreview(), pendingControl: pending },
  );
  await view.tick();
  assert.equal(view.state.status.value, confirming);
  pending = false;
  await view.tick(800);
  heartbeat.reject(new ApiError("control_expired"));
  await view.tick();
  assert.equal(view.state.warning.value, "");
  assert.equal(view.state.token.value, "");
  assert(view.state.canRequest.value);
});

test("an expired reservation is not a lost pause when the heartbeat replies first", async (t) => {
  await claim();
  let waiting = true;
  const view = mount(t, async (op) => {
    if (op === "heartbeat") {
      if (!waiting) throw new ApiError("control_expired");
      return { state: "pause_requested", reconnectSeconds: 3 };
    }
    return snapshot(first.id, waiting ? "pause_requested" : "running");
  });
  await view.tick();
  assert(!view.state.interactive.value);
  view.hide(true);
  waiting = false;
  view.hide(false);
  await view.tick();
  assert.equal(view.state.warning.value, "");
  assert.equal(view.state.token.value, "");
  assert(view.state.canRequest.value);
});

test("an old heartbeat and frame cannot expire a replacement instance", async (t) => {
  await claim();
  const beat = Promise.withResolvers();
  const preview = Promise.withResolvers();
  let resumed = false;
  const view = mount(t, async (op, _, body) => {
    if (body.instanceId !== "instance") return frame;
    if (resumed) return op === "heartbeat" ? beat.promise : preview.promise;
    return op === "heartbeat" ? paused : snapshot(first.id);
  });
  await view.tick();
  assert(view.state.interactive.value);
  view.hide(true);
  resumed = true;
  view.hide(false);
  view.replace("other-instance");
  beat.reject(new ApiError("control_expired"));
  preview.resolve(staticPreview());
  await view.tick();
  assert.equal(view.state.warning.value, "");
  assert.equal(view.state.status.value, scriptStatus);
  assert(view.state.canRequest.value);
});

test("a release in progress ignores an expired heartbeat and closes once", async (t) => {
  await claim();
  const release = Promise.withResolvers();
  let returning = false;
  const view = mount(t, async (op) => {
    if (op === "release") {
      returning = true;
      return release.promise;
    }
    if (op === "heartbeat" && returning) throw new ApiError("control_expired");
    return returning
      ? staticPreview()
      : { ...staticPreview(), state: "paused" };
  });
  await view.tick();
  assert(view.state.interactive.value);
  const done = view.state.send("release");
  await view.tick(1000);
  assert.equal(view.state.warning.value, "");
  release.reject(new ApiError("control_expired"));
  await done;
  await view.tick(100);
  assert.equal(view.bodies("release").length, 1);
  assert.equal(view.state.warning.value, "");
  assert(view.state.canRequest.value);
});

async function nextFrame(view, ms) {
  const before = view.bodies("snapshot").length;
  await view.tick(ms - 1);
  assert.equal(view.bodies("snapshot").length, before);
  await view.tick(1);
  assert.equal(view.bodies("snapshot").length, before + 1);
}

test("three identical manual previews slow down without keeping an image history", async (t) => {
  let pixels = "first-pixels";
  const view = mount(t, async () => ({ ...staticPreview(), image: pixels }));
  const { state } = view;
  await view.tick();
  const firstFrame = state.currentFrame.value;
  const firstImage = state.frameImage.value;
  await nextFrame(view, 1500);
  await nextFrame(view, 1500);
  await nextFrame(view, 3000);
  assert.equal(state.currentFrame.value, firstFrame);
  assert.equal(state.frameImage.value, firstImage);
  pixels = "changed";
  await nextFrame(view, 3000);
  assert.notEqual(state.currentFrame.value, firstFrame);
  assert.notEqual(state.frameImage.value, firstImage);
  assert.deepEqual(
    { ...state.currentFrame.value },
    {
      src: "data:image/jpeg;base64,changed",
      ready: true,
      operatorOnly: true,
    },
  );
  assert.equal(state.frameImage.value.src, state.image.value);
  await nextFrame(view, 1500);
  await nextFrame(view, 1500);
  await nextFrame(view, 3000);
  view.hide(true);
  assert.equal(state.currentFrame.value, undefined);
  await view.tick();
  assert.equal(state.frameImage.value, undefined);
  assert.equal(state.image.value, "");
});

test("changing the tab strip or attaching a script restores regular polling of the same pixels", async (t) => {
  let data = staticPreview();
  const view = mount(t, async () => data);
  await view.tick();
  await nextFrame(view, 1500);
  await nextFrame(view, 1500);
  data = { ...data, tab: { ...first, count: 3 } };
  await nextFrame(view, 3000);
  await nextFrame(view, 1500);
  await nextFrame(view, 1500);
  data = { ...data, operatorOnly: undefined };
  await nextFrame(view, 3000);
  assert.equal(view.state.status.value, scriptStatus);
  for (let i = 0; i < 4; i++) await nextFrame(view, 1500);
});

test("legacy, script, unconfirmed and missing-tab snapshots never slow down", async (t) => {
  let overrides;
  const view = mount(t, async () => ({ ...staticPreview(), ...overrides }));
  await view.tick();
  for (const flags of [
    { operatorOnly: undefined },
    { operatorOnly: "true" },
    { state: "pause_requested" },
    { pendingControl: true },
    { state: "paused" },
    { state: "ended" },
  ]) {
    overrides = flags;
    for (let i = 0; i < 4; i++) await nextFrame(view, 1500);
  }
  overrides = { tab: undefined };
  view.replace("legacy");
  await view.tick();
  for (let i = 0; i < 4; i++) await nextFrame(view, 1500);
});

test("refresh, interaction, switching, visibility, offline and retry reset the preview cadence", async (t) => {
  let down = false;
  const view = mount(t, async (op, _, body) => {
    assert.equal(op, "snapshot");
    if (down) throw new Error("offline");
    return staticPreview(body.tabId);
  });
  const { state } = view;
  await view.tick();
  for (const wake of [
    () => state.refresh(),
    () => state.resumePreview(),
    () => state.switchTab(second.id),
    () => {
      view.hide(true);
      view.hide(false);
    },
    () => view.replace("other"),
  ]) {
    await nextFrame(view, 1500);
    await nextFrame(view, 1500);
    await nextFrame(view, 3000);
    const before = view.bodies("snapshot").length;
    wake();
    await view.tick();
    assert.equal(view.bodies("snapshot").length, before + 1);
  }
  await nextFrame(view, 1500);
  await nextFrame(view, 1500);
  view.window.dispatchEvent(new Event("offline"));
  for (let i = 0; i < 4; i++) await nextFrame(view, 1500);
  view.online();
  for (let i = 0; i < 3; i++) await nextFrame(view, 1500);
  down = true;
  await nextFrame(view, 3000);
  assert.equal(state.currentFrame.value, undefined);
  down = false;
  await nextFrame(view, 1500);
  await nextFrame(view, 1500);
  assert(state.canRequest.value);
});

test("requesting control interrupts idle preview without delaying frames or heartbeats", async (t) => {
  let controlled = false;
  const view = mount(t, async (op) => {
    if (op === "request") {
      controlled = true;
      return { ticket: "manual", reconnectSeconds: 3 };
    }
    if (op === "heartbeat") return paused;
    return { ...staticPreview(), state: controlled ? "paused" : "running" };
  });
  await view.tick();
  await nextFrame(view, 1500);
  await nextFrame(view, 1500);
  await view.state.send("request");
  await view.tick(100);
  assert(view.state.interactive.value);
  assert.equal(view.bodies("heartbeat").length, 1);
  await nextFrame(view, 800);
  await view.tick(99);
  assert.equal(view.bodies("heartbeat").length, 1);
  await view.tick(1);
  assert.equal(view.bodies("heartbeat").length, 2);
  await nextFrame(view, 700);
  for (let i = 0; i < 3; i++) await nextFrame(view, 800);
  assert(view.bodies("heartbeat").length >= 3);
  assert.equal(view.bodies("request").length, 1);
});

test("a console window still requires a heartbeat and a confirmed frame before input", async (t) => {
  const beat = Promise.withResolvers();
  const reservation = Promise.withResolvers();
  let pendingControl = false,
    phase = "running";
  const viewer = mount(t, async (op, _, body) => {
    if (op === "request") return reservation.promise;
    if (op === "heartbeat") return beat.promise;
    if (op === "release") phase = "running";
    return {
      ...snapshot(body.tabId, phase),
      operatorOnly: true,
      pendingControl,
    };
  });
  const { state, bodies } = viewer;
  assert.equal(state.status.value, "正在获取画面…");
  await viewer.tick();
  assert.equal(state.status.value, manualStatus);
  const pending = state.send("request");
  assert.equal(state.status.value, confirming);
  pendingControl = true;
  reservation.resolve({ ticket: "manual", reconnectSeconds: 3 });
  await pending;
  await viewer.tick(100);
  assert.equal(state.status.value, confirming);
  assert(!state.interactive.value);
  await state.send("key", { key: "Enter" });
  beat.resolve(paused);
  await viewer.tick();
  assert.equal(state.status.value, confirming);
  assert(!state.interactive.value);
  await state.send("key", { key: "Enter" });
  assert.equal(bodies("key").length, 0);
  pendingControl = false;
  phase = "paused";
  state.refresh();
  await viewer.tick();
  assert(state.interactive.value);
  await state.send("release");
  await viewer.tick(100);
  assert.equal(state.status.value, manualStatus);
  assert.equal(state.warning.value, "");
  assert(!state.interactive.value);
});

test("only the current snapshot can identify a console window", async (t) => {
  let flags = { operatorOnly: true };
  const stale = Promise.withResolvers(),
    fresh = Promise.withResolvers();
  const viewer = mount(t, async (_, __, body) => {
    if (body.tabId === second.id) return fresh.promise;
    if (!flags) return stale.promise;
    return { ...snapshot(body.tabId, "running"), ...flags };
  });
  const { state } = viewer;
  await viewer.tick();
  assert.equal(state.status.value, manualStatus);
  for (const value of [{}, { operatorOnly: "true" }, { operatorOnly: true }]) {
    flags = value;
    await viewer.tick(1500);
    assert.equal(
      state.status.value,
      flags.operatorOnly === true ? manualStatus : scriptStatus,
    );
  }
  flags = undefined;
  state.refresh();
  state.switchTab(second.id);
  assert.equal(state.status.value, "正在获取画面…");
  assert(!state.canRequest.value);
  fresh.resolve(snapshot(second.id, "running"));
  await viewer.tick();
  stale.resolve({ ...snapshot(first.id, "running"), operatorOnly: true });
  await viewer.tick();
  assert.equal(state.status.value, scriptStatus);
  assert.equal(state.tab.value.id, second.id);
});

test("an empty console snapshot cannot enable input or keep an old status", async (t) => {
  await claim();
  const viewer = mount(t, async (op) =>
    op === "heartbeat"
      ? paused
      : { image: "", state: "paused", operatorOnly: true },
  );
  await viewer.tick();
  const { state, bodies } = viewer;
  assert(!state.image.value && !state.interactive.value);
  assert(state.warning.value);
  await state.send("key", { key: "Enter" });
  assert.equal(bodies("key").length, 0);
});

test("native image errors drop only the current broken frame and retry without input", async (t) => {
  await claim();
  let revision = 0;
  const v = mount(
    t,
    async (op, _, body) =>
      op === "heartbeat"
        ? paused
        : {
            ...snapshot(body.tabId),
            image: "pixels-" + ++revision,
            operatorOnly: true,
          },
    false,
  );
  const { state: s, bodies } = v;
  const notify = (type, currentTarget) =>
    s.imageResult({ type, currentTarget });
  const node = () => ({
    src: s.image.value,
    complete: true,
    naturalWidth: 800,
  });
  await v.tick();
  const firstImage = node();
  s.frameImage.value = firstImage;
  assert(!s.interactive.value);
  await s.send("key", { key: "Enter" });
  notify("load", firstImage);
  assert(s.interactive.value);
  s.text.value = "unfinished";
  await v.tick(800);
  assert(s.interactive.value);
  assert.equal(s.text.value, "unfinished");
  notify("error", firstImage);
  Object.assign(firstImage, node(), { complete: false, naturalWidth: 0 });
  notify("error", firstImage);
  Object.assign(firstImage, node());
  notify("error", firstImage);
  assert(s.interactive.value);
  s.switchTab(second.id);
  await v.tick();
  const secondImage = node();
  s.frameImage.value = secondImage;
  assert(!s.interactive.value);
  Object.assign(firstImage, node(), { naturalWidth: 0 });
  notify("error", firstImage);
  notify("load", secondImage);
  assert(s.interactive.value);
  secondImage.naturalWidth = 0;
  notify("error", secondImage);
  assert(!s.image.value && !s.interactive.value);
  assert(s.warning.value);
  await s.send("key", { key: "Enter" });
  await v.tick(1499);
  assert.equal(revision, 3);
  await v.tick(1);
  assert.equal(revision, 4);
  assert(!s.interactive.value);
  s.frameImage.value = node();
  notify("load", s.frameImage.value);
  assert.equal(s.warning.value, "");
  assert(s.interactive.value);
  assert.equal(bodies("key").length, 0);
});

test("a late operator heartbeat cannot authorize a replacement script window", async (t) => {
  await claim();
  const delayed = Promise.withResolvers();
  const v = mount(t, async (op, _, body) => {
    if (op === "heartbeat") return delayed.promise;
    return body.instanceId === "instance"
      ? { ...snapshot(first.id), operatorOnly: true }
      : frame;
  });
  await v.tick();
  assert.equal(v.state.status.value, confirming);
  assert(!v.state.interactive.value);
  v.replace("replacement");
  delayed.resolve(paused);
  await v.tick();
  assert.equal(v.state.status.value, scriptStatus);
  assert(!v.state.interactive.value);
  await v.state.send("key", { key: "Enter" });
  assert.equal(v.bodies("key").length, 0);
});

test("a malformed heartbeat cannot confirm even a decoded operator frame", async (t) => {
  await claim();
  const v = mount(t, async (op) =>
    op === "heartbeat" ? {} : { ...snapshot(first.id), operatorOnly: true },
  );
  await v.tick();
  assert.equal(v.state.status.value, confirming);
  assert(!v.state.interactive.value);
  await v.state.send("key", { key: "Enter" });
  assert.equal(v.bodies("key").length, 0);
});
const pointer = {
  clientX: 20,
  clientY: 30,
  deltaMode: 0,
  deltaX: 0,
  deltaY: 10,
  preventDefault() {},
  currentTarget: {
    width: 100,
    height: 100,
    naturalWidth: 100,
    naturalHeight: 100,
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 100, height: 100 }),
  },
};

// Synthetic buttons mirror the enabled controls in the SFC's navigation order.
function navigation({ state, document }) {
  const control = (name) =>
    vue.markRaw({
      name,
      focus() {
        document.activeElement = this;
      },
      closest() {
        return name === "status" ? null : this;
      },
      getAttribute() {
        return name;
      },
    });
  const status = control("status");
  const next = control("next"),
    previous = control("previous");
  const recover = control("recover"),
    refresh = control("refresh");
  state.tabStatus.value = status;
  state.viewer.value = vue.markRaw({
    contains(el) {
      return [status, next, previous, recover, refresh].includes(el);
    },
    querySelector(selector) {
      const tab = state.tab.value;
      const enabled = state.missingTab.value
        ? [recover]
        : [tab?.previous && previous, tab?.next && next, refresh].filter(
            Boolean,
          );
      return enabled.find(
        (button) =>
          !selector.includes("=") || selector.includes('"' + button.name + '"'),
      );
    },
  });
  return { status, next, previous, recover, refresh };
}

test("switching returns focus to an enabled direction unless the user moved away", async (t) => {
  const late = Promise.withResolvers();
  const viewer = mount(t, async (_, __, body) =>
    body.tabId === first.id ? late.promise : snapshot(body.tabId, "running"),
  );
  const { state, document } = viewer;
  const nav = navigation(viewer);
  await viewer.tick();
  nav.next.focus();
  state.switchTab(second.id);
  assert.equal(document.activeElement, nav.status);
  await viewer.tick();
  assert.equal(document.activeElement, nav.previous);
  state.switchTab(first.id);
  assert.equal(document.activeElement, nav.status);
  const elsewhere = {};
  document.activeElement = elsewhere;
  late.resolve(snapshot(first.id, "running"));
  await viewer.tick();
  assert.equal(state.tab.value.id, first.id);
  assert.equal(document.activeElement, elsewhere);
});

test("a closed tab focuses explicit recovery, then refresh for a lone page", async (t) => {
  let lost = false;
  const viewer = mount(t, async (_, __, body) => {
    if (body.tabId === second.id) {
      lost = true;
      throw new ApiError("tab_missing");
    }
    const result = snapshot(first.id, "running");
    if (lost) result.tab = { ...first, count: 1, next: null };
    return result;
  });
  const { state, document } = viewer;
  const nav = navigation(viewer);
  await viewer.tick();
  nav.next.focus();
  state.switchTab(second.id);
  await viewer.tick();
  assert.equal(document.activeElement, nav.recover);
  state.switchTab(null);
  await viewer.tick();
  assert.equal(document.activeElement, nav.refresh);
});

function touchFixture() {
  const image = { ...pointer.currentTarget, naturalHeight: 300 };
  return (y = 80, extra = {}) => ({
    pointerId: 12,
    pointerType: "touch",
    isPrimary: true,
    button: 0,
    currentTarget: image,
    clientX: 20,
    clientY: y,
    ...extra,
  });
}
async function mobile(t) {
  await claim();
  const viewer = mount(t, async (op, _, body) =>
    op === "snapshot" ? snapshot(body.tabId) : paused,
  );
  await viewer.tick();
  return viewer;
}
test("one finger scrolls at image scale and never turns a drag into a click", async (t) => {
  const v = await mobile(t),
    s = v.state,
    finger = touchFixture();
  s.startTouch(finger());
  s.moveTouch(finger(78));
  s.moveTouch(finger(68));
  s.moveTouch(finger(40));
  await v.tick(49);
  assert.equal(v.bodies("wheel").length, 0);
  await v.tick(1);
  assert.deepEqual(v.bodies("wheel"), [
    {
      id: "profile",
      instanceId: "instance",
      ticket: "synthetic",
      tabId: first.id,
      x: 0.2,
      y: 0.8,
      deltaX: 0,
      deltaY: 120,
    },
  ]);
  s.moveTouch(finger(85));
  s.finishTouch(finger(90));
  s.lostTouch(finger(90));
  s.click(finger(90));
  s.click(pointer);
  await v.tick(50);
  assert.equal(v.bodies("wheel")[1].deltaY, -150);
  assert.equal(v.bodies("click").length, 0);
});
test("a light tap consumes exactly one native click and a real mouse stays usable", async (t) => {
  const v = await mobile(t),
    s = v.state,
    finger = touchFixture();
  s.startTouch(finger());
  s.finishTouch(finger(78));
  s.lostTouch(finger(78));
  assert.equal(v.bodies("click").length, 0);
  s.click(finger(78));
  await v.tick();
  s.click(finger(78));
  assert.equal(v.bodies("click").length, 1);
  s.startTouch(finger());
  s.moveTouch(finger(70));
  s.cancelWheel();
  s.click(pointer);
  assert.equal(v.bodies("click").length, 1);
  s.startTouch({ ...pointer, pointerType: "mouse" });
  s.click(pointer);
  assert.equal(v.bodies("click").length, 2);
  assert.equal(v.bodies("wheel").length, 0);
});
test("a delayed compatibility click belongs to one contact on one displayed tab", async (t) => {
  const v = await mobile(t),
    s = v.state,
    finger = touchFixture();
  for (const mismatch of [
    touchFixture()(),
    finger(80, { pointerId: 13 }),
    finger(60),
  ]) {
    s.startTouch(finger());
    s.finishTouch(finger());
    s.click(mismatch);
    await v.tick();
  }
  s.startTouch(finger());
  s.finishTouch(finger());
  s.switchTab(second.id);
  await v.tick();
  assert.equal(s.tab.value.id, second.id);
  s.click(finger());
  assert.equal(v.bodies("click").length, 0);

  // A browser that still emits MouseEvent for a tap has no pointer metadata.
  s.startTouch(finger());
  s.finishTouch(finger());
  s.click({ currentTarget: finger().currentTarget, clientX: 20, clientY: 80 });
  assert.equal(v.bodies("click")[0].tabId, second.id);
});
test("a delayed wheel response cannot flush motion cancelled during a disconnect", async (t) => {
  await claim();
  const slow = Promise.withResolvers(),
    finger = touchFixture();
  const v = mount(t, async (op, _, body) => {
    if (op === "wheel") return slow.promise;
    return op === "snapshot" ? snapshot(body.tabId) : paused;
  });
  const s = v.state;
  await v.tick();
  s.startTouch(finger());
  s.moveTouch(finger(60));
  await v.tick(50);
  assert.equal(v.bodies("wheel").length, 1);
  s.moveTouch(finger(40));
  await v.tick(50);
  v.window.dispatchEvent(new Event("offline"));
  v.online();
  slow.resolve({});
  await v.tick();
  s.finishTouch(finger(32));
  s.click(finger(32));
  await v.tick(150);
  assert.equal(v.bodies("wheel").length, 1);
  assert.equal(v.bodies("click").length, 0);
});
test("read-only, horizontal gestures, local zoom and a second finger stay local", async (t) => {
  const v = mount(t, async (op, _, body) =>
    op === "snapshot" ? snapshot(body.tabId) : paused,
  );
  const s = v.state,
    finger = touchFixture();
  await v.tick();
  s.startTouch(finger());
  await claim();
  await v.tick();
  assert(s.interactive.value);
  s.finishTouch(finger());
  s.click(finger());
  s.startTouch(finger());
  s.moveTouch(finger(74, { clientX: 45 }));
  s.finishTouch(finger(18));
  s.click(finger(18));
  const viewport = v.window.visualViewport;
  viewport.scale = 2;
  viewport.dispatchEvent(new Event("resize"));
  s.startTouch(finger());
  s.finishTouch(finger(32));
  s.click(finger(32));
  viewport.scale = 1;
  viewport.dispatchEvent(new Event("resize"));
  s.startTouch(finger());
  s.moveTouch(finger(45));
  v.document.dispatchEvent(
    Object.assign(new Event("pointerdown"), {
      pointerType: "touch",
      pointerId: 13,
      isPrimary: false,
    }),
  );
  s.finishTouch(finger());
  s.click(finger());
  await v.tick(60);
  assert.equal(v.bodies("wheel").length, 0);
  assert.equal(v.bodies("click").length, 0);
});
test("queued swipes and late taps cannot cross a tab change, disconnect or release", async (t) => {
  const v = await mobile(t),
    s = v.state,
    finger = touchFixture();
  for (const interrupt of [
    () => s.switchTab(second.id),
    () => v.window.dispatchEvent(new Event("offline")),
    () => {
      v.hide(true);
      v.hide(false);
    },
    () => s.lostTouch(finger()),
    () => s.send("release"),
  ]) {
    assert(s.interactive.value);
    s.startTouch(finger());
    s.moveTouch(finger(52));
    await interrupt();
    await v.tick();
    s.moveTouch(finger(44));
    s.finishTouch(finger());
    s.click(finger());
    await v.tick(100);
    assert.equal(v.bodies("wheel").length, 0);
    assert.equal(v.bodies("click").length, 0);
  }
  assert.equal(v.bodies("release").length, 1);
});

test("switching tabs discards slow frames, pending wheel motion and unsent input", async (t) => {
  await claim();
  const oldFrame = Promise.withResolvers();
  const nextFrame = Promise.withResolvers();
  let slow = false;
  const viewer = mount(t, async (op, _, body) => {
    if (op !== "snapshot") return paused;
    if (body.tabId === second.id) return nextFrame.promise;
    if (slow) return oldFrame.promise;
    return snapshot(body.tabId);
  });
  const { state, bodies } = viewer;
  await viewer.tick();
  assert.equal(state.interactive.value, true);
  assert.deepEqual(state.tab.value, first);
  state.switchTab(null);
  state.switchTab("unrelated");
  assert.equal(bodies("snapshot").length, 1);
  slow = true;
  await viewer.tick(800);
  state.text.value = "first draft";
  state.wheel(pointer);
  state.switchTab(state.tab.value.next);
  assert.equal(state.text.value, "");
  assert.equal(state.image.value, "");
  assert.equal(state.interactive.value, false);
  state.click(pointer);
  await state.send("key", { key: "Enter" });
  await viewer.tick();
  assert.equal(bodies("snapshot").at(-1).tabId, second.id);
  nextFrame.resolve(snapshot(second.id));
  await viewer.tick(60);
  oldFrame.resolve(snapshot(first.id));
  await viewer.tick();
  assert.deepEqual(state.tab.value, second);
  assert.ok(state.image.value.endsWith(second.id));
  assert.equal(state.interactive.value, true);
  for (const op of ["wheel", "click", "key"]) assert.deepEqual(bodies(op), []);
  await viewer.tick(800);
  const reads = bodies("snapshot");
  assert(reads.every((body) => body.tabs === true && !("ticket" in body)));
  assert.deepEqual(
    reads.map((body) => body.tabId),
    [undefined, first.id, second.id, second.id],
  );
});

test("only confirmed takeover input targets the displayed tab and release keeps renewing", async (t) => {
  let phase = "running";
  const release = Promise.withResolvers();
  const viewer = mount(t, async (op, _, body) => {
    if (op === "snapshot") return snapshot(body.tabId, phase);
    if (op === "request") {
      phase = "pause_requested";
      return { ticket: "synthetic", reconnectSeconds: 3 };
    }
    if (op === "release") return release.promise;
    return { state: phase, reconnectSeconds: 3 };
  });
  const { state, bodies } = viewer;
  await viewer.tick();
  state.switchTab(second.id);
  await viewer.tick();
  assert.equal(state.tab.value.id, second.id);
  assert.equal(state.status.value, scriptStatus);
  await state.send("request");
  await viewer.tick(100);
  assert.equal(state.interactive.value, false);
  assert.equal(state.status.value, "等待脚本确认暂停，确认前只能查看。");
  await state.send("key", { key: "Enter" });
  assert.deepEqual(bodies("key"), []);
  phase = "paused";
  await viewer.tick(1000);
  assert.equal(state.tab.value.id, second.id);
  assert.equal(state.interactive.value, true);
  state.click(pointer);
  await viewer.tick(100);
  state.wheel(pointer);
  await viewer.tick(50);
  await viewer.tick(100);
  state.text.value = "second draft";
  await state.send("text", { text: state.text.value });
  await viewer.tick(100);
  state.keydown({ key: "PageDown", preventDefault() {} });
  await viewer.tick(100);
  for (const op of ["click", "wheel", "text", "key"]) {
    const sent = bodies(op);
    assert.equal(sent.length, 1, op);
    assert.equal(sent[0].tabId, second.id);
    assert.equal(sent[0].ticket, "synthetic");
  }
  assert.equal(state.text.value, "");
  const beats = bodies("heartbeat").length;
  const pending = state.send("release");
  state.switchTab(first.id);
  await state.send("key", { key: "Enter" });
  await viewer.tick(1000);
  assert.equal(bodies("key").length, 1);
  assert.equal(state.tab.value.id, second.id);
  assert.ok(bodies("heartbeat").length > beats);
  phase = "running";
  release.resolve({});
  await pending;
  await viewer.tick(100);
  assert.equal(state.interactive.value, false);
  assert.equal(state.token.value, "");
  assert.equal(state.warning.value, "");
  assert.equal(bodies("snapshot").at(-1).tabId, second.id);
  for (const op of ["request", "heartbeat", "release"]) {
    assert.ok(bodies(op).length);
    assert.ok(
      bodies(op).every((body) => !("tabId" in body) && !("tabs" in body)),
    );
  }
});

for (const source of ["snapshot", "key"]) {
  test(`tab_missing from ${source} stops frames until explicit recovery and keeps the lease`, async (t) => {
    await claim();
    let missing = false;
    const viewer = mount(t, async (op, _, body) => {
      if (missing && op === source) throw new ApiError("tab_missing");
      return op === "snapshot" ? snapshot(body.tabId) : paused;
    });
    const { state, bodies } = viewer;
    await viewer.tick();
    state.switchTab(second.id);
    await viewer.tick();
    state.text.value = "never replay";
    missing = true;
    if (source === "key") await state.send("key", { key: "Enter" });
    else await viewer.tick(800);
    assert.equal(state.missingTab.value, true);
    assert.equal(state.tab.value, undefined);
    assert.equal(state.image.value, "");
    assert.equal(state.text.value, "");
    assert.equal(state.interactive.value, false);
    const before = bodies("snapshot").length;
    const beats = bodies("heartbeat").length;
    missing = false;
    viewer.online();
    state.refresh();
    state.switchTab(first.id);
    await state.send("text", { text: "blocked" });
    await viewer.tick(3000);
    assert.ok(bodies("heartbeat").length > beats);
    assert.equal(bodies("snapshot").length, before);
    assert.deepEqual(bodies("text"), []);
    state.switchTab(null);
    await viewer.tick();
    assert.equal(bodies("snapshot").length, before + 1);
    assert.ok(!("tabId" in bodies("snapshot").at(-1)));
    assert.equal(state.missingTab.value, false);
    assert.equal(state.tab.value.id, first.id);
    assert.equal(state.interactive.value, true);
    assert.equal(bodies("key").length, source === "key" ? 1 : 0);
  });
}

test("a reply for a different tab cannot accept input or prevent release", async (t) => {
  await claim();
  const viewer = mount(t, async (op) =>
    op === "snapshot" ? snapshot(first.id) : paused,
  );
  const { state, bodies } = viewer;
  await viewer.tick();
  state.switchTab(second.id);
  await viewer.tick();
  assert.equal(state.missingTab.value, true);
  assert.equal(state.image.value, "");
  state.click(pointer);
  await state.send("release");
  await viewer.tick(3000);
  assert.equal(bodies("release").length, 1);
  assert.deepEqual(bodies("click"), []);
  assert.equal(state.token.value, "");
  assert.equal(bodies("snapshot").length, 2);
});

test("a replacement instance starts without the previous page or late errors", async (t) => {
  await claim();
  const delayed = Promise.withResolvers();
  const viewer = mount(t, async (op, _, body) => {
    if (op !== "snapshot") return paused;
    if (body.instanceId === "replacement")
      return snapshot(undefined, "running");
    if (body.tabId === second.id) return delayed.promise;
    return snapshot(body.tabId);
  });
  const { state, bodies } = viewer;
  await viewer.tick();
  state.switchTab(second.id);
  await viewer.tick();
  state.text.value = "abandoned";
  viewer.replace("replacement");
  await viewer.tick();
  delayed.reject(new ApiError("tab_missing"));
  await viewer.tick(1500);
  const reads = bodies("snapshot").filter(
    (body) => body.instanceId === "replacement",
  );
  assert.deepEqual(
    reads.map((body) => body.tabId),
    [undefined, first.id],
  );
  assert.equal(state.warning.value, "");
  assert.equal(state.text.value, "");
  assert.equal(state.token.value, "");
  assert.equal(state.tab.value.id, first.id);
  assert.equal(state.interactive.value, false);
});

test("a reserved ticket waits for its own heartbeat before the operator can type", async (t) => {
  const beat = Promise.withResolvers();
  let pending = false;
  const viewer = mount(t, async (op, _, body) => {
    if (op === "request") {
      assert.equal(body.deferUntilHeartbeat, true);
      pending = true;
      return { ticket: "reservation", reconnectSeconds: 30 };
    }
    if (op === "heartbeat") return beat.promise;
    return pending
      ? { ...frame, pendingControl: true }
      : { ...frame, state: body.tabId ? "paused" : "running" };
  });
  const { state, bodies } = viewer;
  await viewer.tick();
  await state.send("request");
  await viewer.tick(500);
  assert.equal(state.token.value, "reservation");
  assert.equal(state.interactive.value, false);
  assert.equal(bodies("heartbeat")[0].ticket, "reservation");
  beat.resolve({ state: "paused", reconnectSeconds: 30 });
  await viewer.tick();
  assert.equal(state.interactive.value, false);
});

test("composition and locally handled keys are never forwarded to a paused page", async (t) => {
  await claim();
  const viewer = mount(t, async (op) =>
    op === "heartbeat" ? { state: "paused" } : snapshot(first.id, "paused"),
  );
  await viewer.tick(50);
  assert.equal(viewer.state.interactive.value, true);
  for (const guard of [
    { isComposing: true },
    { keyCode: 229 },
    { defaultPrevented: true },
  ]) {
    viewer.state.keydown({
      key: "Enter",
      ...guard,
      preventDefault() {
        assert.fail("consumed a local key");
      },
    });
  }
  assert.deepEqual(viewer.bodies("key"), []);
});
