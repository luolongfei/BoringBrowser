// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { test } from "node:test";
import { registerOverlayBack as open } from "./src/overlayHistory.ts";

function browser(t) {
  const pages = [{ before: true }, { page: "profiles" }];
  let at = 1;
  const listeners = new Set();
  const calls = [];
  const move = (delta) => {
    at += delta;
    assert.ok(at >= 0 && at < pages.length);
    for (const fn of [...listeners]) fn();
  };
  globalThis.window = {
    location: { href: "https://test.invalid/profiles" },
    history: {
      get state() {
        return pages[at];
      },
      pushState(state) {
        pages.splice(++at, Infinity, structuredClone(state));
      },
      go(delta) {
        calls.push(delta);
      },
    },
    addEventListener: (_, fn) => listeners.add(fn),
    removeEventListener: (_, fn) => listeners.delete(fn),
  };
  t.after(() => {
    delete globalThis.window;
    assert.equal(listeners.size, 0);
  });
  return {
    pages,
    calls,
    get at() {
      return at;
    },
    back: () => move(-1),
    settle: () => move(calls.shift()),
  };
}

test("Back closes nested overlays once in reverse order", async (t) => {
  const win = browser(t);
  const events = [];
  const close = open(() => events.push("parent"));
  const release = open(() => events.push("child"));
  assert.equal(window.history.state.page, "profiles");
  win.back();
  release();
  release();
  assert.deepEqual(events, ["child"]);
  win.back();
  close();
  await Promise.resolve();
  assert.deepEqual(events, ["child", "parent"]);
  assert.deepEqual(win.calls, []);
  assert.deepEqual(window.history.state, { page: "profiles" });
  win.back();
  assert.equal(win.at, 0);
});

test("a busy drawer may open its own confirmation before returning false", async (t) => {
  const win = browser(t);
  let confirmed = false;
  const release = open(() => {
    open(() => {
      confirmed = true;
    });
    return false;
  });
  win.back();
  assert.equal(win.at, 3);
  win.back();
  assert.ok(confirmed);
  assert.equal(win.at, 2);
  release();
  await Promise.resolve();
  assert.deepEqual(win.calls, [-1]);
  win.settle();
  assert.equal(win.at, 1);
});

test("release batches closes and protects a replacement during asynchronous go", async (t) => {
  const win = browser(t);
  let calls = 0;
  const callback = () => {
    calls++;
  };
  const release = open(callback);
  const child = open(callback);
  release();
  child();
  await Promise.resolve();
  assert.deepEqual(win.calls, [-2]);
  const close = open(callback);
  win.settle();
  assert.equal(calls, 0);
  assert.equal(win.at, 2);
  close();
  open(callback);
  await Promise.resolve();
  assert.deepEqual(win.calls, []);
  win.back();
  assert.equal(calls, 1);
  assert.equal(win.at, 1);
});

test("programmatic close cannot navigate away from an unrelated state", async (t) => {
  const win = browser(t);
  const close = open(() => {});
  window.history.pushState({ foreign: true }, "");
  close();
  await Promise.resolve();
  assert.deepEqual(win.calls, []);
  assert.deepEqual(window.history.state, { foreign: true });
});

test("a copied marker cannot authorize a rewind or replace a real forward entry", async (t) => {
  const win = browser(t);
  window.navigation = {
    get currentEntry() {
      return { index: win.at, key: String(win.at) };
    },
    entries() {
      return win.pages.map((_, i) => ({ key: String(i) }));
    },
  };
  const close = open(() => {});
  window.history.pushState({ ...window.history.state, tab: 2 }, "");
  close();
  await Promise.resolve();
  assert.deepEqual(win.calls, []);
  win.back();
  open(() => {})();
  await Promise.resolve();
  assert.equal(win.pages.at(-1).tab, 2);
  assert.deepEqual(win.calls, []);
});

test("SSR, missing history and blocked writes leave no listener", (t) => {
  open(() => {})();
  const win = browser(t);
  window.history.pushState = () => {
    throw new Error("blocked");
  };
  open(() => {})();
  delete window.history;
  open(() => {})();
  assert.equal(win.at, 1);
});
