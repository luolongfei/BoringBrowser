// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { Client } from "./dist/index.js";

const client = Client.remote("http://127.0.0.1:1", "fixture");
const requests = [];
const rows = [{ id: "demo" }];
client.call = async (path, data) => {
  assert.equal(path, "/v1/environments");
  requests.push(data);
  return rows; // Legacy drivers returned all for [].
};
const filters = { groupId: "default", name: "Test" };
const ids = ["demo", "other", "demo"];
assert.deepEqual(await client.environments(), rows);
assert.deepEqual(await client.environments(filters), rows);
assert.deepEqual(await client.environments({ ...filters, ids }), rows);
ids.length = 0;
const empty = client.environments({ ids });
ids.push("demo");
assert.deepEqual(await empty, []);
assert.deepEqual(
  await client.environments({ ...filters, ids: Object.freeze([]) }),
  [],
);
for (const value of [null, "demo", []])
  await assert.rejects(client.environments(value), /invalid_request/);
for (const value of ["demo", "", {}, undefined, null, false, 0])
  await assert.rejects(client.environments({ ids: value }), /invalid_request/);
for (const value of ["", "bad id", "a".repeat(65), null, [], true, 1])
  await assert.rejects(
    client.environments({ ids: ["demo", value] }),
    /invalid_id/,
  );
await assert.rejects(client.environments({ ids: Array(1) }), /invalid_id/);
assert.deepEqual(requests, [
  {},
  filters,
  { ...filters, ids: ["demo", "other", "demo"] },
  { ids: [] },
  { ...filters, ids: [] },
]);
client.call = async () => {
  throw new Error("forbidden");
};
await assert.rejects(client.environments({ ids: [] }), /forbidden/);
await client.close();
