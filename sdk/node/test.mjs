import { Client } from "./dist/index.js";
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { inspect } from "node:util";

const data = await mkdtemp(join(tmpdir(), "bb-ts-"));
const client = Client.local({ python: process.env.PYTHON, data });
try {
  const { id } = await client.create({ name: "Local test", mode: "resident" });
  const s = await client.launch(id);
  assert.equal(s.info.policy, "fixed");
  assert.equal(s.info.ws, "");
  await s.page.setContent('<input id="check"/>');
  await s.page.fill("input", "original");
  await s.finish();
  const again = await client.connect(id);
  assert.equal(again.info.instanceId, s.info.instanceId);
  assert.equal(await again.page.inputValue("input"), "original");
  await again.stop();
  await again.stop();
  const temp = await client.launch(id, { mode: "temporary" });
  assert.equal(temp.info.policy, "random");
  await assert.rejects(again.stop(), /instance_changed/);
  await temp.finish();
  const fixed = await client.launch(id, { mode: "temporary", policy: "fixed" });
  assert.equal(fixed.info.policy, "fixed");
  await fixed.stop();
  assert.deepEqual(await client.call("/v1/instances"), []);
  console.log("TypeScript resident reconnect and lifecycle policies passed");
} finally {
  await Promise.all([client.close(), client.close()]);
  await rm(data, { recursive: true, force: true });
}
const failed = Client.local({ python: join(data, "missing-python") });
await assert.rejects(failed.call("/v1/groups"), /driver_disconnected/);
await failed.close();

const server = createServer((req, res) => {
  if (req.url === "/slow") return;
  if (req.url === "/bad") return res.end("bad response");
  if (req.headers["x-api-key"] !== "synthetic-credential")
    return res
      .writeHead(401)
      .end(JSON.stringify({ success: false, code: "unauthorized" }));
  res.setHeader("Content-Type", "application/json");
  res.end(
    JSON.stringify({
      success: true,
      data:
        req.url === "/v1/connect"
          ? { ws: "ws://127.0.0.1:1/connect/synthetic-ticket" }
          : { ok: true },
    }),
  );
});
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const base = "http://127.0.0.1:" + server.address().port;
const remote = Client.remote(base, "synthetic-credential");
try {
  assert(!inspect(remote).includes("synthetic-credential"));
  assert.deepEqual(await remote.call("/v1/health"), { ok: true });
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
  console.log("TypeScript HTTP error handling, timeout and redaction passed");
} finally {
  await remote.close();
  server.close();
  server.closeAllConnections();
}
