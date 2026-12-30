// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { Script } from "node:vm";
import ts from "typescript";

const source = readFileSync(new URL("src/api.ts", import.meta.url), "utf8");
const code = new Script(
  ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
    },
  }).outputText,
);

function fixture(response) {
  const events = [],
    calls = [],
    exports = {};
  code.runInNewContext({
    exports,
    Event,
    DOMException,
    require: () => ({ t: (key) => key }),
    window: { dispatchEvent: (event) => events.push(event.type) },
    fetch: async (path, opts) => {
      calls.push({ path, ...opts });
      return response;
    },
  });
  return { ...exports, calls, events };
}

test("an incomplete write response is not a confirmed rejection", async () => {
  const examples = [
    '{"success":',
    "null",
    '{"success":true}',
    '{"success":"true","data":null}',
    '{"success":false}',
    '{"success":false,"code":"private text"}',
  ];
  for (const raw of examples) {
    const { api, ApiError, calls, events } = fixture(
      new Response(raw, { headers: { "Content-Type": "application/json" } }),
    );
    await assert.rejects(
      api("v1/environments/create", {}),
      (error) =>
        !(error instanceof ApiError) && error.message === "服务暂不可用。",
    );
    assert.equal(calls.length, 1);
    assert.equal(calls[0].redirect, "error");
    assert.deepEqual(events, []);
  }
});
test("recognized error envelopes trigger the normal draft conflict flow", async () => {
  const { api, ApiError, events } = fixture(
    Response.json(
      { success: false, code: "profile_changed", msg: "private" },
      { status: 409 },
    ),
  );
  await assert.rejects(
    api("v1/environments/edit"),
    (error) =>
      error instanceof ApiError &&
      error.code === "profile_changed" &&
      !error.message.includes("private"),
  );
  assert.deepEqual(events, ["profile-changed"]);
});
test("only an HTTP success can confirm the write, including a null reply", async () => {
  const good = { success: true, data: null };
  assert.equal(await fixture(Response.json(good)).api("logout"), null);
  await assert.rejects(
    fixture(Response.json(good, { status: 502 })).api("logout"),
    /服务暂不可用/,
  );
});

test("a throttled username check is a rejected save and the draft can be retried", async () => {
  for (const action of ["create", "edit"]) {
    const { api, ApiError, events } = fixture(
      Response.json(
        { success: false, code: "too_many_requests" },
        { status: 429 },
      ),
    );
    await assert.rejects(
      api(`v1/console/${action}-checked`),
      (error) =>
        error instanceof ApiError &&
        error.code === "too_many_requests" &&
        error.message === "尝试次数过多，请稍后再试。",
    );
    assert.deepEqual(events, []);
  }
});
