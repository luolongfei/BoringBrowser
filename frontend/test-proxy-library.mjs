// SPDX-License-Identifier: GPL-3.0-only
import { test } from "node:test";
import assert from "node:assert/strict";
import { applyLibraryChange, libraryWrite } from "./src/proxyLibrary.ts";
import {
  editProxyDraft,
  librarySource,
  parseProxyServer,
  proxySelection,
  validateProxyDraft,
} from "./src/proxyFields.ts";

const item = Object.freeze({
  id: "a".repeat(32),
  name: "Office",
  server: "socks5://office.test:1080",
  authenticated: true,
});
const nextId = "b".repeat(32);
const left = { ...item, id: "c".repeat(32), name: "Left" };
const right = { ...item, id: "d".repeat(32), name: "Right" };
const rows = Object.freeze([left, item, right]);
const rename = { kind: "rename", item };
const replace = { kind: "replace", item };
const renamed = { ...item, id: nextId, name: "Branch" };
const changed = {
  ...item,
  id: nextId,
  server: "https://[2001:db8::1]:443",
  authenticated: false,
};

test("rename submits only the old id and trimmed name, never the current proxy", () => {
  const input = {
    proxy: {
      server: changed.server,
      username: "synthetic",
      password: "fixture",
    },
  };
  assert.deepEqual(libraryWrite(rename, " Branch ", input), {
    id: item.id,
    name: "Branch",
  });
  assert.deepEqual(libraryWrite(rename, "OFFICE"), {
    id: item.id,
    name: "OFFICE",
  });
  for (const name of [" ", " Office ", "x".repeat(81)]) {
    assert.equal(libraryWrite(rename, name), undefined);
  }
});

test("rename rotates a selected draft's id only if its route stays the same", () => {
  const result = applyLibraryChange(
    rows,
    rename,
    { ...renamed, username: "discard", password: "discard" },
    item.id,
  );
  assert.deepEqual(result.records, [left, renamed, right]);
  assert.equal(result.records[0], left);
  assert.equal(result.records[2], right);
  assert.equal(rows[1], item);
  assert.equal(result.migrate, result.records[1]);
  const draft = editProxyDraft(
    parseProxyServer(result.migrate.server),
    librarySource(result.migrate.id),
  );
  assert.equal(validateProxyDraft(draft), null);
  assert.deepEqual(proxySelection(draft), { proxyId: nextId });
  assert.equal(
    applyLibraryChange(rows, rename, renamed, right.id).migrate,
    undefined,
  );
  for (const bad of [
    { ...renamed, server: changed.server },
    { ...renamed, authenticated: false },
  ]) {
    assert.equal(applyLibraryChange(rows, rename, bad, item.id), undefined);
  }
});

test("replacement uses the create source and preserves the library name", () => {
  const draft = editProxyDraft(parseProxyServer(changed.server));
  Object.assign(draft, { user: "synthetic", pass: "fixture" });
  assert.equal(validateProxyDraft(draft), null);
  const typed = proxySelection(draft);
  const saved = { profileId: "fixture", revision: "v2" };
  for (const source of [typed, saved]) {
    const created = libraryWrite(undefined, " Office ", source);
    const replaced = libraryWrite(replace, "ignored", source);
    assert.deepEqual(created, { name: item.name, ...source });
    assert.deepEqual(replaced, { ...created, id: item.id });
    assert.deepEqual(
      libraryWrite(replace, "", { ...source, id: right.id, name: right.name }),
      replaced,
    );
  }
});

test("an unavailable source cannot silently turn a replacement into a rename", () => {
  for (const source of [
    undefined,
    { proxy: null },
    { proxyId: right.id },
    { profileId: "fixture" },
    { profileId: "", revision: "v2" },
    { profileId: "fixture", revision: "v2", proxy: { server: changed.server } },
  ]) {
    assert.equal(libraryWrite(replace, "Office", source), undefined);
    assert.equal(libraryWrite(undefined, "Office", source), undefined);
  }
});

test("replacement leaves other drafts alone, even for credential-only changes", () => {
  for (const updated of [changed, { ...item, id: nextId }]) {
    const result = applyLibraryChange(rows, replace, updated, right.id);
    assert.deepEqual(result.records, [left, updated, right]);
    assert.equal(result.migrate, undefined);
    assert.equal(
      applyLibraryChange(rows, replace, updated, item.id),
      undefined,
    );
  }
  assert.equal(applyLibraryChange(rows, replace, renamed, ""), undefined);
});

test("stale, removed or invalid results never overwrite or append a library entry", () => {
  const stale = [left, { ...item, name: "Edited" }, right];
  for (const snapshot of [[left, right], stale, [left, renamed, right]]) {
    assert.equal(
      applyLibraryChange(snapshot, rename, renamed, item.id),
      undefined,
    );
  }
  for (const id of [item.id, left.id, "bad", "", [nextId]]) {
    assert.equal(
      applyLibraryChange(rows, rename, { ...renamed, id }, item.id),
      undefined,
    );
  }
});
