// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import test from "node:test";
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
