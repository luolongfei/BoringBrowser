// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { Script } from "node:vm";
import ts from "typescript";
import * as vue from "vue";
import { compileScript, parse } from "vue/compiler-sfc";
import * as selection from "./src/selection.ts";
const { pageState, changeSelection, resolveSelection } = selection;
const profiles = Array.from({ length: 114 }, (_, i) => ({
  seq: i + 1,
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
  assert.equal(top.elsewhere, 1);
  assert.equal(top.disabled, false);
  const all = changeSelection(items, top.eligible, true);
  assert.equal(pageState(first, all).all, true);
  assert.equal(pageState(second, all).indeterminate, true);
  assert.equal(pageState(second, all).elsewhere, 49);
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

// Run the real list's Vue setup with synthetic rows, without a DOM or a server.
const source = readFileSync(
  new URL("src/EnvironmentList.vue", import.meta.url),
  "utf8",
);
const { content } = compileScript(parse(source).descriptor, { id: "list" });
const script = new Script(
  ts.transpileModule(content, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
    },
  }).outputText,
);
function mount(t) {
  const props = vue.shallowReactive({
    rows: profiles,
    filterText: "qa",
    masked: false,
  });
  const notices = [];
  const modules = {
    vue,
    "./selection": selection,
    "./i18n": { t: (key) => key },
    "./toasts": { notify: (msg) => notices.push(msg) },
  };
  const exports = {};
  script.runInNewContext({
    exports,
    require: (name) => modules[name] ?? {},
    document: {},
  });
  const scope = vue.effectScope();
  const list = scope.run(() => exports.default.setup(props, { expose() {} }));
  t.after(() => scope.stop());
  return { props, list, notices };
}

test("selected only keeps the original page and order, including selections on other pages", async (t) => {
  const { list, props } = mount(t);
  list.pickPage();
  list.go(3);
  list.pickPage();
  assert.equal(list.stateOnPage.value.elsewhere, 49);
  list.toggleReview();
  assert.equal(list.pages.value, 2);
  assert.equal(list.view.value.page, 1);
  assert.equal(list.current.value.length, 63);
  assert.equal(list.stateOnPage.value.elsewhere, 13);
  list.reverseOrder();
  assert.equal(list.visible.value[0].seq, 114);
  list.go(2);
  list.pickPage();
  await vue.nextTick();
  assert.equal(list.view.value.page, 1);
  assert.equal(list.current.value.length, 50);
  assert.equal(list.stateOnPage.value.elsewhere, 0);
  list.toggleReview();
  await vue.nextTick();
  assert.equal(list.view.value.page, 3);
  assert.equal(list.view.value.descending, false);
  assert.equal(list.visible.value[0].seq, 101);
  assert.equal(list.current.value.length, 50);
  assert.equal(props.filterText, "qa");
});

test("deselecting the final row exits review and preserves the search", async (t) => {
  const { list, props, notices } = mount(t);
  list.go(2);
  list.pickOne(profiles[67]);
  list.toggleReview();
  assert.equal(list.visible.value.length, 1);
  assert.equal(list.visible.value[0], profiles[67]);
  list.pickOne(profiles[67]);
  await vue.nextTick();
  assert.equal(list.review.value, undefined);
  assert.equal(list.view.value.page, 2);
  assert.equal(list.picked.value.size, 0);
  assert.equal(props.filterText, "qa");
  assert.deepEqual(notices, []);
});

test("keyboard removal focuses the next selection, then the same row on the original page", async (t) => {
  const { list } = mount(t);
  list.go(2);
  list.pickOne(profiles[0]);
  list.pickOne(profiles[67]);
  list.toggleReview();
  const focused = [];
  list.table.value = {
    contains: () => true,
    querySelectorAll: () =>
      list.visible.value.map((row, i) => ({
        focus: () => focused.push([row.seq, i]),
      })),
  };
  list.pickOne(profiles[0]);
  await vue.nextTick();
  list.pickOne(profiles[67]);
  await vue.nextTick();
  assert.deepEqual(focused, [
    [68, 0],
    [68, 17],
  ]);
});

test("search, privacy, clear and stale snapshots cannot retain hidden batch targets", async (t) => {
  for (const reason of ["search", "privacy", "clear", "stale"]) {
    const { list, props, notices } = mount(t);
    list.go(3);
    list.pickPage();
    list.toggleReview();
    if (reason === "search") props.filterText = "qa-2";
    if (reason === "privacy") props.masked = true;
    if (reason === "clear") list.clearSelection();
    if (reason === "stale") props.rows = profiles.slice(0, -1);
    await vue.nextTick();
    assert.equal(list.picked.value.size, 0);
    assert.equal(list.review.value, undefined);
    assert.equal(list.current.value.length, 0);
    assert.equal(list.view.value.page, reason === "search" ? 1 : 3);
    assert.equal(notices.length, reason === "stale" ? 1 : 0);
  }
});

test("live updates keep unrelated picks but starting one reviewed environment cancels the whole batch", async (t) => {
  const { list, props, notices } = mount(t);
  list.pickOne(profiles[3]);
  list.go(3);
  list.pickOne(profiles[102]);
  list.toggleReview();
  // Live sync changes the instance independently of the profile revision.
  async function externalStart(index) {
    const row = profiles[index];
    props.rows = profiles.with(index, {
      ...row,
      instance: { id: row.id, instanceId: "external", state: "running" },
    });
    await vue.nextTick();
  }
  await externalStart(8);
  assert.deepEqual(
    Array.from(list.visible.value, (row) => row.seq),
    [4, 103],
  );
  assert.equal(notices.length, 0);
  await externalStart(3);
  assert.equal(list.picked.value.size, 0);
  assert.equal(list.review.value, undefined);
  assert.equal(list.view.value.page, 3);
  assert.equal(notices.length, 1);
  props.rows = profiles;
  await vue.nextTick();
  assert.equal(list.current.value.length, 0);
  assert.equal(list.stateOnPage.value.elsewhere, 0);
});
