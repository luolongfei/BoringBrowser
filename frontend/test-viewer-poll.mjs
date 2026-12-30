// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import test from "node:test";
import { clearControlTickets, useControlTicket } from "./src/controlTickets.ts";
import { heartbeatDelay, viewerPoll } from "./src/viewerPoll.ts";

test("a blocked frame does not interrupt a short lease", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  assert.equal(heartbeatDelay(), 3000);
  assert.equal(heartbeatDelay(300), 3000);
  assert.equal(heartbeatDelay(2), 666);
  let beats = 0;
  const renewal = viewerPoll(
    async () => ++beats,
    () => {},
    assert.fail,
    () => heartbeatDelay(2),
  );
  const frame = Promise.withResolvers();
  const frames = viewerPoll(
    () => frame.promise,
    assert.fail,
    assert.fail,
    () => 800,
  );
  const pending = frames.start();
  await renewal.start();
  for (let i = 0; i < 4; i++) {
    t.mock.timers.tick(666);
    await Promise.resolve();
  }
  assert.equal(beats, 5);
  renewal.stop();
  frames.stop();
  frame.resolve("old frame");
  await pending;
  t.mock.timers.tick(3000);
  assert.equal(beats, 5);
});

test("refresh and close invalidate both late frames and late errors", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const requests = [];
  const received = [];
  const frames = viewerPoll(
    ({ signal }) => {
      const request = Promise.withResolvers();
      requests.push({ ...request, signal });
      return request.promise;
    },
    (frame) => received.push(frame),
    assert.fail,
    () => 800,
  );
  const stale = frames.start();
  const current = frames.start();
  assert.equal(requests[0].signal.aborted, true);
  requests[0].reject(new Error("stale"));
  requests[1].resolve("current");
  await Promise.all([stale, current]);
  assert.deepEqual(received, ["current"]);
  t.mock.timers.tick(800);
  assert.equal(requests.length, 3);
  frames.stop();
  assert.equal(requests[2].signal.aborted, true);
  requests[2].resolve("late");
  await Promise.resolve();
  t.mock.timers.tick(800);
  assert.deepEqual(received, ["current"]);
  assert.equal(requests.length, 3);
});

test("input discards a pre-input frame before taking one fresh snapshot", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const stale = Promise.withResolvers();
  const images = [];
  let count = 0;
  const frames = viewerPoll(
    () => (++count === 1 ? stale.promise : Promise.resolve("after input")),
    (image) => images.push(image),
    assert.fail,
    () => 800,
  );
  const reading = frames.start();
  frames.invalidate();
  frames.schedule(90);
  t.mock.timers.tick(800);
  assert.equal(count, 1);
  stale.resolve("before input");
  await reading;
  t.mock.timers.tick(0);
  await Promise.resolve();
  assert.deepEqual(images, ["after input"]);
  assert.equal(count, 2);
  frames.stop();
});

test("reopening shares a pending claim but never reuses a released ticket", async (t) => {
  t.after(clearControlTickets);
  const first = useControlTicket("example");
  const claim = Promise.withResolvers();
  const pending = first.request(() => claim.promise);
  const reopened = useControlTicket("example");
  assert.equal(reopened.requesting.value, true);
  await reopened.request(assert.fail);
  claim.resolve({ ticket: "old" });
  await pending;
  assert.equal(reopened.token.value, "old");
  reopened.clear("old");
  assert.equal(first.token.value, "");
  await reopened.request(async () => ({ ticket: "new" }));
  first.clear("old");
  assert.equal(reopened.token.value, "new");
  assert.equal(useControlTicket("another").token.value, "");
});

test("a previous login cannot grant control or unlock a new request", async (t) => {
  t.after(clearControlTickets);
  const prior = useControlTicket("example");
  const late = Promise.withResolvers();
  const stale = prior.request(() => late.promise);
  clearControlTickets();
  const current = useControlTicket("example");
  const claim = Promise.withResolvers();
  const pending = current.request(() => claim.promise);
  late.resolve({ ticket: "stale" });
  await stale;
  assert.equal(current.requesting.value, true);
  assert.equal(current.token.value, "");
  claim.resolve({ ticket: "current" });
  await pending;
  assert.equal(prior.token.value, "");
  assert.equal(current.token.value, "current");
});

test("grace updates do not rewrite storage, and returning control forgets the saved ticket", async (t) => {
  const original = Object.getOwnPropertyDescriptor(
    globalThis,
    "sessionStorage",
  );
  let writes = 0;
  const storage = {
    setItem(key, value) {
      writes++;
      this[key] = value;
    },
    removeItem(key) {
      delete this[key];
    },
  };
  Object.defineProperty(globalThis, "sessionStorage", {
    configurable: true,
    value: storage,
  });
  t.after(() => {
    clearControlTickets();
    if (original) Object.defineProperty(globalThis, "sessionStorage", original);
    else delete globalThis.sessionStorage;
  });
  const active = useControlTicket("example");
  await active.request(async () => ({ ticket: "demo", reconnectSeconds: 300 }));
  const reopened = useControlTicket("example");
  assert.equal(reopened.reconnectSeconds.value, 300);
  active.renew(2);
  active.renew(2);
  assert.equal(heartbeatDelay(reopened.reconnectSeconds.value), 666);
  assert.equal(writes, 1);
  assert.equal(storage["bb.control.example"], "demo");
  reopened.clear("demo");
  active.renew(300);
  assert.equal(storage["bb.control.example"], undefined);
  assert.equal(active.reconnectSeconds.value, undefined);
  assert.equal(active.token.value, "");
});
