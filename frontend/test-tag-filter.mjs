// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { setImmediate } from "node:timers/promises";
import { Script } from "node:vm";
import ts from "typescript";
import * as vue from "vue";
import { compileScript, parse } from "vue/compiler-sfc";
import { pageState } from "./src/selection.ts";

// Exercise the real app's filters and session watchers with synthetic snapshots.
const source = readFileSync(new URL("src/App.vue", import.meta.url), "utf8");
const { content } = compileScript(parse(source).descriptor, { id: "app" });
const script = new Script(
  ts.transpileModule(content, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
    },
  }).outputText,
);

const tag = { id: "qa", tagName: "Review" };
function snapshot(name = tag.tagName) {
  const group = { id: "a", groupName: "A" };
  const other = { id: "b", groupName: "B" };
  function row(id, group, tags, tagNames) {
    return {
      id,
      name: "Sample " + id,
      remark: "Review",
      groupId: group.id,
      groupName: group.groupName,
      revision: "saved",
      tags,
      tagNames,
    };
  }
  return {
    revision: "view",
    profilesRevision: "profiles",
    catalogRevision: "groups",
    groups: [group, other],
    environments: [
      row("one", group, ["x", tag.id], ["Other", name]),
      {
        ...row("two", other, [tag.id], [name]),
        instance: { state: "running" },
      },
      row("three", group, ["qa-copy"], [tag.tagName]),
      row("four", other, [], []),
    ],
  };
}
async function mount(t) {
  const calls = [];
  let next = snapshot();
  const exports = {};
  const noop = () => {};
  const modules = {
    vue: {
      ...vue,
      onMounted: noop,
      onBeforeUnmount: noop,
      defineAsyncComponent: noop,
    },
    "./i18n": { t: (key) => key, locale: vue.ref("zh-CN") },
    "./api": {
      api(path, body) {
        calls.push({ path, body });
        const result = next;
        next = { revision: result.revision };
        return result;
      },
    },
    "./activity": { activity: vue.ref([]) },
    "./toasts": { clearToasts: noop },
    "./controlTickets": { beginControlSync: noop, clearControlTickets: noop },
  };
  script.runInNewContext({
    exports,
    require: (name) => modules[name] ?? {},
    window: { setTimeout },
    clearTimeout,
    AbortController,
    document: {},
    HTMLElement: class {},
  });
  const scope = vue.effectScope();
  const app = scope.run(() => exports.default.setup({}, { expose: noop }));
  t.after(() => scope.stop());
  await app.refresh();
  app.navigate("groups");
  app.openTags();
  return {
    app,
    calls,
    ids: () => app.rows.value.map((e) => e.id),
    reply: (value) => {
      next = value;
    },
  };
}

test("open exact tag references across groups, including running profiles", async (t) => {
  const { app, ids, calls } = await mount(t);
  let focused;
  app.clearTagButton.value = { focus: () => (focused = "filter") };
  app.search.value = { focus: () => (focused = "search") };
  app.viewTag(tag);
  await setImmediate();
  assert.equal(app.modal.value, "");
  assert.equal(app.section.value, "all");
  assert.equal(focused, "filter");
  assert.deepEqual(ids(), ["one", "two"]);
  assert.equal(pageState(app.rows.value, new Map()).eligible.length, 1);
  assert.equal(calls.length, 2);
  assert.equal(calls[1].path, "v1/console/sync");
  assert.equal(calls[1].body.profilesRevision, "profiles");
  const first = app.listKey.value;
  app.navigate("all", "b");
  assert.notEqual(app.listKey.value, first);
  assert.deepEqual(ids(), ["two"]);
  app.navigate("all", "");
  app.query.value = "three";
  assert.deepEqual(ids(), []);
  app.clearTagFilter();
  await vue.nextTick();
  assert.notEqual(app.listKey.value, first);
  assert.equal(focused, "search");
  assert.equal(app.query.value, "three");
  assert.deepEqual(ids(), ["three"]);
  assert.equal(calls.length, 2);
});

test("follow tag renames, never widen a filter when its last reference disappears", async (t) => {
  const { app, ids, calls, reply } = await mount(t);
  app.catalogChanged();
  reply(snapshot("Saved"));
  app.viewTag({ ...tag, tagName: "Saved" });
  await setImmediate();
  assert.equal(Object.keys(calls[1].body).length, 0);
  const key = app.listKey.value;
  reply(snapshot("Renamed"));
  await app.refresh();
  assert.equal(app.tagFilter.value.tagName, "Renamed");
  assert.equal(app.listKey.value, key);
  assert.deepEqual(ids(), ["one", "two"]);
  reply({ ...snapshot(), environments: snapshot().environments.slice(2) });
  await app.refresh();
  assert.deepEqual(ids(), []);
  assert.equal(app.tagFilter.value.tagName, "Renamed");
  assert.equal(app.blankTitle.value, "没有匹配的环境");
  app.navigate("groups");
  assert.equal(app.tagFilter.value, undefined);
});

test("masking and logout clear the filter, including during a refresh", async (t) => {
  const { app, calls } = await mount(t);
  app.masked.value = true;
  app.viewTag(tag);
  assert.equal(calls.length, 1);
  app.masked.value = false;
  app.viewTag(tag);
  const key = app.listKey.value;
  app.masked.value = true;
  await setImmediate();
  assert.notEqual(app.listKey.value, key);
  assert.equal(app.tagFilter.value, undefined);
  assert(app.rows.value.every((row) => !row.tagNames.length));
  app.masked.value = false;
  app.navigate("groups");
  app.openTags();
  app.viewTag(tag);
  app.signOut();
  await setImmediate();
  assert.equal(app.tagFilter.value, undefined);
  assert.equal(app.auth.value, false);
  assert.equal(app.rows.value.length, 0);
});
