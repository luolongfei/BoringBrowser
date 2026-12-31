// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer } from "node:http";
import { Client } from "./dist/index.js";

const runId = "a".repeat(32);
const record = { browserId: "fixture", runId, state: "running" };
const startPath = "/rpa/run";
const stopPath = "/rpa/stop";
const statusPath = "/v1/rpa/status";
const calls = [];
const pending = new Map();
const server = createServer(async (req, res) => {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  const args = JSON.parse(raw);
  const { id } = args;
  calls.push([req.url, args]);
  function send(data, code, status = 200) {
    res.writeHead(status, { "content-type": "application/json" });
    res.end(JSON.stringify({ success: !code, data, code, msg: "private" }));
  }
  if (req.headers["x-api-key"] !== "fixture-key")
    return send(null, "unauthorized", 401);
  const row = { ...record, id };
  if (id === "forbidden") return send(row, "forbidden");
  if (id === "busy") return send(row, "environment_busy");
  if (id === "private") return send(row, "private response");
  if (id === "failed")
    return send({ ...row, state: "failed", error: "wait_timeout" });
  if (req.url === startPath && id !== "smoke") {
    pending.set(id, send);
    server.emit("ready", id);
    return;
  }
  if (req.url === stopPath) {
    if ("ifRunId" in args && args.ifRunId !== runId)
      return send(row, "instance_changed");
    pending.get(id)?.(null, "task_ended");
    return send({ ...row, state: "stopped" });
  }
  send({ ...row, ignored: "unused" });
});

server.listen(0, "127.0.0.1");
await once(server, "listening");
const base = "http://127.0.0.1:" + server.address().port;
const api = Client.remote(base, "fixture-key");
const aborted = Client.remote(base, "fixture-key");
const timeout = Client.remote(base, "fixture-key", { timeoutMs: 200 });
const denied = Client.remote(base, "denied");
try {
  for (const bad of [null, false, "", "../../unsafe", {}, "b".repeat(65)]) {
    await assert.rejects(api.runRpa(bad), /invalid_id/);
    await assert.rejects(api.rpaStatus(bad), /invalid_id/);
    await assert.rejects(api.stopRpa(bad), /invalid_id/);
    await assert.rejects(api.stopRpa("smoke", { ifRunId: bad }), /invalid_id/);
  }
  for (const bad of [null, [], {}, { runId }, { ifRunId: runId, id: "other" }])
    await assert.rejects(api.stopRpa("smoke", bad), /invalid_request/);
  await assert.rejects(api.stopRpa("smoke", { ifRunId: undefined }), /invalid_id/);
  assert.deepEqual(calls, []);
  const receipt = await api.runRpa("smoke");
  assert.deepEqual(receipt, { ...record, id: "smoke" });
  assert.deepEqual(await api.rpaStatus("smoke"), receipt);
  assert.equal((await api.stopRpa("smoke", { ifRunId: runId })).state, "stopped");
  await api.stopRpa("smoke");
  assert.deepEqual(calls, [
    [startPath, { id: "smoke" }],
    [statusPath, { id: "smoke" }],
    [stopPath, { id: "smoke", ifRunId: runId }],
    [stopPath, { id: "smoke" }],
  ]);
  await assert.rejects(api.runRpa("forbidden"), /forbidden/);
  await assert.rejects(api.runRpa("busy"), /environment_busy/);
  await assert.rejects(api.runRpa("private"), /request_failed/);
  await assert.rejects(denied.rpaStatus("smoke"), /unauthorized/);
  await assert.rejects(
    api.stopRpa("smoke", { ifRunId: "b".repeat(32) }),
    /instance_changed/,
  );
  assert.equal((await api.rpaStatus("failed")).error, "wait_timeout");

  // Explicitly stop a pending startup without waiting for its HTTP reply.
  const entering = once(server, "ready", { signal: AbortSignal.timeout(3000) });
  const starting = assert.rejects(api.runRpa("pending"), /task_ended/);
  await entering;
  assert.equal((await api.stopRpa("pending", { ifRunId: runId })).state, "stopped");
  await starting;

  // Losing the request must never cause an unguarded stop or a second launch.
  calls.length = 0;
  const ready = once(server, "ready", { signal: AbortSignal.timeout(3000) });
  const abandoned = assert.rejects(aborted.runRpa("cancel"), /driver_disconnected/);
  await ready;
  await aborted.close();
  await abandoned;
  await api.rpaStatus("cancel");
  await assert.rejects(timeout.runRpa("timeout"), /request_timeout/);
  assert.deepEqual(await timeout.rpaStatus("timeout"), await timeout.rpaStatus("timeout"));
  assert.deepEqual(calls, [
    [startPath, { id: "cancel" }],
    [statusPath, { id: "cancel" }],
    [startPath, { id: "timeout" }],
    [statusPath, { id: "timeout" }],
    [statusPath, { id: "timeout" }],
  ]);
} finally {
  await Promise.all([api.close(), aborted.close(), timeout.close(), denied.close()]);
  server.closeAllConnections();
  await new Promise((resolve) => server.close(resolve));
}

const mock = Client.remote("http://127.0.0.1:1", "forbidden");
const status = { ...record, id: "demo" };
for (const bad of [
  undefined,
  { ...status, id: "other" },
  { ...status, state: "unknown" },
  { ...status, runId: null },
  { ...status, runId: "A".repeat(32) },
  { ...status, instanceId: "" },
]) {
  mock.call = async () => bad;
  await assert.rejects(mock.rpaStatus("demo"), /invalid_response/);
}
mock.call = async () => ({ ...status, state: "idle", runId: null });
assert.equal((await mock.rpaStatus("demo")).runId, null);
await assert.rejects(mock.runRpa("demo"), /invalid_response/);
await assert.rejects(mock.stopRpa("demo", { ifRunId: runId }), /instance_changed/);
mock.call = async () => ({ ...status, state: "failed", error: "forbidden" });
assert.equal((await mock.rpaStatus("demo")).error, "request_failed");
await mock.close();
