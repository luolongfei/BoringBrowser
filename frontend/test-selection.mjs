// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import test from "node:test";
import {
  pageState,
  changeSelection,
  resolveSelection,
} from "./src/selection.ts";
const profiles = Array.from({ length: 114 }, (_, i) => ({
  id: String(i + 1),
  revision: "r" + i,
  instance: i === 49 ? {} : null,
}));

test("select and unselect the visible stopped rows, preserving other pages", () => {
  const first = profiles.slice(0, 50),
    second = profiles.slice(50, 100);
  const items = changeSelection(new Map(), [second[0]], true);
  const top = pageState(first, items);
  assert.equal(top.eligible.length, 49);
  assert.equal(top.disabled, false);
  const all = changeSelection(items, top.eligible, true);
  assert.equal(pageState(first, all).all, true);
  assert.equal(pageState(second, all).indeterminate, true);
  assert.deepEqual(changeSelection(all, top.eligible, false), items);
  assert.equal(items.size, 1);
});
test("overflow cannot partially add another page", () => {
  const ready = profiles.filter((row) => !row.instance);
  const batch = changeSelection(new Map(), ready.slice(0, 100), true);
  assert.equal(batch.size, 100);
  assert.equal(pageState(ready.slice(0, 50), batch).disabled, false);
  assert.equal(pageState(ready.slice(95), batch).disabled, true);
  assert.equal(changeSelection(batch, ready.slice(95), true), batch);
  assert.equal(changeSelection(batch, [ready[0]], false).size, 99);
});
test("a changed, missing or running row invalidates the whole selection", () => {
  const rows = profiles.slice(0, 3);
  const batch = changeSelection(new Map(), rows, true);
  assert.deepEqual(resolveSelection(profiles, batch), rows);
  assert.deepEqual(resolveSelection(rows.slice(0, 2), batch), []);
  for (const delta of [
    { revision: "new" },
    { instance: {} },
    { revision: undefined },
  ]) {
    const edited = [rows[0], rows[1], { ...rows[2], ...delta }];
    assert.deepEqual(resolveSelection(edited, batch), []);
  }
  const blocked = [{ id: "x", revision: "r", instance: {} }, { id: "b" }];
  assert.equal(pageState(blocked, new Map()).disabled, true);
  assert.equal(changeSelection(batch, blocked, true), batch);
});
