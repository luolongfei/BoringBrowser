// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import test from "node:test";
import { cookiePayload, parseCookieRows } from "./src/cookieFields.ts";
import { cookieText } from "./src/cookieText.ts";
import { apiText } from "./src/apiText.ts";

const row = (text = "", hostname = "") => ({ text, hostname });
const json = (value, hostname) => row(JSON.stringify(value), hostname);
const example = { name: "lang", value: "demo" };

test("blank input preserves pending cookies and stays out of the payload", () => {
  assert.deepEqual(parseCookieRows([row(), row(" \n", " ")]), []);
  assert.deepEqual(cookiePayload([row()]), []);
  const custom = json({ ...example, domain: "example.test" });
  const rows = [row(), row("  lang=demo ", " .example.test "), custom];
  assert.deepEqual(cookiePayload(rows), [
    { cookie: "lang=demo", hostname: ".example.test" },
    { cookie: custom.text },
  ]);
});

test("backup JSON round-trips without carrying domains between groups", () => {
  const scoped = { ...example, domain: ".original.test", path: "/demo" };
  const byUrl = { ...example, url: "https://page.test/start" };
  const rows = [
    row('Cookie: lang=en; x=a=b==; empty=; q="demo";', ".one.test"),
    json([example, scoped, byUrl], "two.test"),
    json({ ...example, value: "測試", secure: true }, "[::1]"),
  ];
  const before = structuredClone(rows);
  const backup = parseCookieRows(rows);
  assert.deepEqual(backup, [
    { name: "lang", value: "en", domain: ".one.test" },
    { name: "x", value: "a=b==", domain: ".one.test" },
    { name: "empty", value: "", domain: ".one.test" },
    { name: "q", value: '"demo"', domain: ".one.test" },
    { ...example, domain: "two.test" },
    scoped,
    byUrl,
    { ...example, value: "測試", secure: true, domain: "[::1]" },
  ]);
  assert.deepEqual(parseCookieRows([json(backup)]), backup);
  assert.deepEqual(rows, before);
});

function expectIssue(input, field) {
  const result = parseCookieRows([row("lang=en", "first.test"), input]);
  assert.equal(result.index, 1);
  assert.equal(result.field, field);
  assert.deepEqual(Object.keys(result).sort(), ["field", "index", "message"]);
  assert.ok(
    Object.hasOwn(cookieText, result.message) ||
      Object.hasOwn(apiText, result.message),
  );
}

test("scope errors select the right domain input and never return cookie values", () => {
  expectIssue(json(example), "hostname");
  expectIssue(row("lang=demo"), "hostname");
  expectIssue(row("", "sample.test"), "text");
  for (const host of [
    "https://example.test",
    "host.test:443",
    "host.test/a",
    "bad..test",
    ".",
    "user@host.test",
    "x y",
  ]) {
    expectIssue(row("lang=demo", host), "hostname");
  }
  for (const host of ["localhost", ".example.test", "[::1]", "例子.test"]) {
    assert.ok(Array.isArray(parseCookieRows([row("lang=demo", host)])));
  }
});

test("invalid JSON, malformed headers and ambiguous scopes never yield partial exports", () => {
  for (const text of [
    "[]",
    "[null]",
    "[bad json",
    "{}",
    "=demo",
    "lang=en; flag",
    "Set-Cookie: lang=en",
    "lang=bad value",
    'x="demo',
    "x=y;;a=b",
    "x=y;\nfoo=bar",
  ]) {
    expectIssue(row(text, "example.test"), "text");
  }
  for (const fields of [
    { value: 1 },
    { name: "bad name" },
    { path: "relative" },
    { url: "file:///tmp" },
    { url: "https://test.example", domain: "other.test" },
  ]) {
    expectIssue(json({ ...example, ...fields }, "example.test"), "text");
  }
});

test("group and cookie limits apply across the whole draft", () => {
  const rows = Array.from({ length: 20 }, () => row("a=b", "example.test"));
  assert.equal(parseCookieRows(rows).length, 20);
  assert.equal(parseCookieRows([...rows, rows[0]]).index, 20);
  assert.equal(
    parseCookieRows([row("a=b;".repeat(5000), "example.test")]).length,
    5000,
  );
  expectIssue(row("a=b;".repeat(5000), "example.test"), "text");
});
