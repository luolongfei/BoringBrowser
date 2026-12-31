// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { setImmediate } from "node:timers/promises";
import { Script } from "node:vm";
import ts from "typescript";
import * as vue from "vue";
import { compileScript, parse } from "vue/compiler-sfc";
import * as tickets from "./src/controlTickets.ts";
import { reusableSettings } from "./src/reusableSettings.ts";

// Execute App's real setup, including the session, catalog and opener watchers.
// A delayed response deliberately ignores AbortSignal to exercise stale replies.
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

function profile(id, revision = "v1") {
  return {
    id,
    revision,
    name: "fixture-" + id,
    groupId: "qa",
    groupName: "QA",
    seq: id === "one" ? 1 : 2,
    tags: [],
    mode: "temporary",
    policy: "auto",
    size: [1280, 720],
    urls: ["https://example.test/"],
    hasAccount: true,
    remark: "private",
  };
}
function snapshot(rows, revision = "catalog-next") {
  return {
    revision,
    catalogRevision: "groups",
    groups: [{ id: "qa", groupName: "QA" }],
    environments: rows,
  };
}
async function mount(t, { health = false } = {}) {
  const window = Object.assign(new EventTarget(), {
    setTimeout,
    setInterval,
  });
  const document = new EventTarget();
  class Element {
    isConnected = true;
    scrollTop = 0;
    contains(node) {
      return this === node || node?.parent === this;
    }
    matches(selector) {
      return selector === ".ant-drawer-close" && this.close;
    }
    focus(options) {
      document.activeElement = this;
      this.focusOptions = options;
    }
    closest(selector) {
      return selector === ".ant-drawer-content" ? this : null;
    }
    querySelector(selector) {
      if (selector === ".ant-drawer-body") return this;
      if (selector === '[data-detail-action="' + this.mode + '"]')
        return this.button;
    }
  }
  const opener = new Element(),
    header = new Element(),
    action = new Element();
  action.scrollTop = 207;
  Object.assign(document, {
    body: new Element(),
    activeElement: opener,
    querySelector: (selector) =>
      selector === ".co-page-header button.ant-btn" ? header : null,
  });
  let start, stop, reply;
  const reads = [],
    starts = [];
  const nothing = () => {};
  const modules = {
    vue: {
      ...vue,
      onMounted: (fn) => (start = fn),
      onBeforeUnmount: (fn) => (stop = fn),
      defineAsyncComponent: () => ({}),
    },
    "./i18n": { t: (key) => key, locale: vue.ref("zh-CN") },
    "./activity": { record: nothing, activity: vue.ref([]) },
    "./controlTickets": tickets,
    "./toasts": { notify: nothing, clearToasts: nothing },
    "./reusableSettings": { reusableSettings },
    "./api": {
      async api(path, body, signal) {
        if (path === "v1/console/start") {
          starts.push(body);
          return { id: body.id };
        }
        reads.push({ path, body, signal });
        const response = reply;
        reply = undefined;
        return (
          response ?? snapshot([profile("one"), profile("two")], "catalog-v1")
        );
      },
    },
  };
  const exports = {};
  script.runInNewContext({
    exports,
    require: (name) => modules[name] ?? {},
    document,
    window,
    HTMLElement: Element,
    clearInterval,
    clearTimeout,
    AbortController,
  });
  const scope = vue.effectScope();
  const app = scope.run(() => exports.default.setup({}, { expose() {} }));
  t.after(() => {
    stop();
    scope.stop();
    tickets.clearControlTickets();
    assert(
      reads.every(
        ({ path }) =>
          path === "v1/console/sync" || (health && path === "v1/health"),
      ),
    );
  });
  await start();
  assert.equal(app.auth.value, true);
  app.query.value = "fixture";
  return {
    app,
    document,
    window,
    opener,
    header,
    action,
    reads,
    starts,
    Element,
    respond(value) {
      reply = value;
    },
  };
}

function visibility(document, hidden) {
  document.hidden = hidden;
  document.dispatchEvent(new Event("visibilitychange"));
}

test("returning just before the old tick starts a fresh eight-second interval", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "setInterval"] });
  const { document, reads } = await mount(t);
  visibility(document, true);
  t.mock.timers.tick(7900);
  visibility(document, false);
  await setImmediate();
  assert.equal(reads.length, 2);
  assert.equal(reads[1].body.revision, "catalog-v1");
  t.mock.timers.tick(7999);
  assert.equal(reads.length, 2);
  t.mock.timers.tick(1);
  assert.equal(reads.length, 3);
});

test("a hidden tab drops the timer even after an outstanding read finishes", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "setInterval"] });
  const { app, document, reads, respond } = await mount(t);
  const pending = Promise.withResolvers();
  respond(pending.promise);
  t.mock.timers.tick(8000);
  visibility(document, true);
  visibility(document, false);
  assert.equal(reads.length, 2);
  assert.equal(reads[1].signal.aborted, false);
  visibility(document, true);
  pending.resolve({ revision: "catalog-v1" });
  await setImmediate();
  let checks = 0;
  Object.defineProperty(document, "hidden", {
    configurable: true,
    get: () => (++checks, true),
  });
  t.mock.timers.tick(24000);
  assert.equal(checks, 0);
  delete document.hidden;
  visibility(document, false);
  assert.equal(reads.length, 3);
  await setImmediate();
  app.signOut();
  t.mock.timers.tick(24000);
  assert.equal(reads.length, 3);
});

test("a drawer probe cannot replace the list refresh after returning to the list", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "setInterval"] });
  const { app, document, reads, respond } = await mount(t, { health: true });
  app.show(app.envs.value[0], "edit");
  const pending = Promise.withResolvers();
  respond(pending.promise);
  t.mock.timers.tick(8000);
  assert.equal(reads[1].path, "v1/health");
  await app.dismissEditor();
  visibility(document, true);
  visibility(document, false);
  assert.equal(reads.length, 2);
  pending.resolve({ ok: true });
  await setImmediate();
  assert.equal(reads.length, 3);
  assert.equal(reads[2].path, "v1/console/sync");
  assert.equal(reads[2].body.revision, "catalog-v1");
  t.mock.timers.tick(7999);
  assert.equal(reads.length, 3);
});

test("direct list editing returns focus to the original list item without scrolling", async (t) => {
  const { app, document, opener, reads } = await mount(t);
  app.show(app.envs.value[0], "edit");
  await vue.nextTick();
  document.body.focus();
  await app.dismissEditor();
  await setImmediate();
  assert.equal(app.modal.value, "");
  assert.equal(app.selected.value, undefined);
  assert.equal(app.query.value, "fixture");
  assert.equal(document.activeElement, opener);
  assert.equal(opener.focusOptions.preventScroll, true);
  assert.equal(reads.length, 1);
});

test("direct creation success refreshes once without reopening a panel", async (t) => {
  const { app, reads } = await mount(t);
  app.show(undefined, "edit");
  await vue.nextTick();
  app.saved();
  await setImmediate();
  assert.equal(app.modal.value, "");
  assert.equal(reads.length, 2);
  assert.equal(app.loading.value, false);
});

async function fromDetails(t, mode = "edit") {
  const ui = await mount(t);
  const { app, action, document } = ui;
  app.show(app.envs.value[0], "details");
  await vue.nextTick();
  action.focus();
  app.editFromDetails(app.selected.value, mode, { currentTarget: action });
  await vue.nextTick();
  assert.equal(app.modal.value, "edit");
  if (mode === "edit") {
    assert.equal(app.selected.value.id, "one");
    assert.equal(app.preset.value, undefined);
  } else {
    assert.equal(app.selected.value, undefined);
    assert.equal(app.preset.value.fields.groupId, "qa");
    assert(!Object.hasOwn(app.preset.value.fields, "urls"));
  }
  document.body.focus();
  return ui;
}

for (const mode of ["edit", "reuse"]) {
  test(
    mode +
      " returns to the latest details by ID, then to the original list button",
    async (t) => {
      const { app, respond, document, opener, reads, Element } =
        await fromDetails(t, mode);
      const updated = {
        ...profile("one", "v2"),
        name: "fixture-renamed",
        hasAccount: false,
      };
      respond(snapshot([profile("two"), updated]));
      await app.dismissEditor();
      assert.equal(reads.length, 2);
      assert.equal(reads[1].body.revision, "catalog-v1");
      assert.equal(app.modal.value, "details");
      assert.equal(app.selected.value.name, "fixture-renamed");
      assert.equal(app.selected.value.hasAccount, false);
      assert.equal(app.preset.value, undefined);
      assert.equal(app.query.value, "fixture");
      const actions = new Element(),
        button = new Element();
      actions.button = button;
      actions.mode = mode;
      app.detailsActions.value = vue.markRaw(actions);
      await vue.nextTick();
      // The footer is mounted before the drawer becomes focusable.
      assert.notEqual(actions.scrollTop, 207);
      assert.notEqual(document.activeElement, button);
      app.restoreDetails();
      assert.equal(actions.scrollTop, 207);
      assert.equal(document.activeElement, button);
      assert.equal(button.focusOptions.preventScroll, true);
      actions.scrollTop = 13;
      app.restoreDetails();
      assert.equal(actions.scrollTop, 13);
      app.close();
      document.body.focus();
      await setImmediate();
      assert.equal(document.activeElement, opener);
    },
  );

  test(mode + " success never adds a return step", async (t) => {
    const { app, reads } = await fromDetails(t, mode);
    app.saved();
    await setImmediate();
    assert.equal(app.modal.value, "");
    assert.equal(app.selected.value, undefined);
    assert.equal(app.preset.value, undefined);
    assert.equal(reads.length, 2);
  });
}

test("a revision-only reply reuses the last synchronized snapshot", async (t) => {
  const { app, respond, reads } = await fromDetails(t);
  respond({ revision: "catalog-v1" });
  await app.dismissEditor();
  assert.equal(reads[1].body.revision, "catalog-v1");
  assert.equal(app.modal.value, "details");
  assert.equal(app.selected.value.id, "one");
  assert.equal(app.selected.value.revision, "v1");
});

test("the editing action cannot target another profile or take over a running instance", async (t) => {
  const { app, action } = await mount(t);
  const running = {
    ...profile("one"),
    instance: { instanceId: "live", proxyServer: "https://proxy.test:81" },
  };
  app.show(running, "details");
  app.editFromDetails(profile("two"), "reuse", { currentTarget: action });
  app.editFromDetails(running, "edit", { currentTarget: action });
  assert.equal(app.modal.value, "details");
  assert.equal(app.selected.value.id, "one");
  app.editFromDetails(running, "reuse", { currentTarget: action });
  assert.equal(app.modal.value, "edit");
  assert.equal(app.preset.value.protocol, "https");
  assert(!Object.hasOwn(app.preset.value.fields, "instance"));
});

for (const close of [false, true]) {
  test(
    "return after focus moved to " +
      (close ? "the default close button" : "another control"),
    async (t) => {
      const { app, document, respond, Element } = await fromDetails(t);
      respond(snapshot([profile("one", "v2")]));
      await app.dismissEditor();
      const actions = new Element();
      actions.mode = "edit";
      actions.button = new Element();
      app.detailsActions.value = vue.markRaw(actions);
      await vue.nextTick();
      const focused = Object.assign(new Element(), { parent: actions, close });
      focused.focus();
      app.restoreDetails();
      assert.equal(actions.scrollTop, 207);
      assert.equal(document.activeElement, close ? actions.button : focused);
    },
  );
}

test("a profile started elsewhere returns to details without focusing the takeover action", async (t) => {
  const { app, document, respond, Element } = await fromDetails(t);
  respond(
    snapshot([{ ...profile("one", "v2"), instance: { instanceId: "live" } }]),
  );
  await app.dismissEditor();
  assert.equal(app.modal.value, "details");
  assert.equal(app.selected.value.instance.instanceId, "live");
  const actions = new Element();
  actions.mode = "view";
  actions.button = new Element();
  app.detailsActions.value = vue.markRaw(actions);
  await vue.nextTick();
  app.restoreDetails();
  assert.equal(actions.scrollTop, 207);
  assert.notEqual(document.activeElement, actions.button);
});

test("catalog edits force a fresh list and a missing source cannot be reopened", async (t) => {
  const { app, respond, reads, opener, header, document } = await fromDetails(
    t,
    "reuse",
  );
  app.catalogChanged();
  opener.isConnected = false;
  respond(snapshot([profile("two")]));
  await app.dismissEditor();
  await setImmediate();
  assert(!Object.hasOwn(reads[1].body, "revision"));
  assert.equal(app.modal.value, "");
  assert.equal(app.selected.value, undefined);
  assert.equal(app.preset.value, undefined);
  assert.equal(document.activeElement, header);
  assert.equal(header.focusOptions.preventScroll, true);
});

test("a failed return refresh never reopens the cached row", async (t) => {
  const { app, respond } = await fromDetails(t);
  respond(Promise.reject(new Error("fixture offline")));
  await app.dismissEditor();
  assert(app.stale.value);
  assert.equal(app.modal.value, "");
  assert.equal(app.selected.value, undefined);
});

test("a successful-looking reply after the timeout cannot replace the list or reopen details", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { app, respond, reads } = await fromDetails(t);
  const delayed = Promise.withResolvers();
  respond(delayed.promise);
  const done = app.dismissEditor();
  t.mock.timers.tick(15_001);
  assert(reads[1].signal.aborted);
  delayed.resolve(snapshot([profile("one", "late")]));
  await done;
  assert.equal(app.envs.value[0].revision, "v1");
  assert.equal(app.modal.value, "");
  assert.equal(app.selected.value, undefined);
});

test("dismissing under the privacy screen never queues a return", async (t) => {
  const { app, reads } = await fromDetails(t);
  app.toggleMask();
  await app.dismissEditor();
  app.toggleMask();
  await setImmediate();
  assert.equal(reads.length, 1);
  assert.equal(app.modal.value, "");
  assert.equal(app.selected.value, undefined);
});

for (const interruption of [
  "another panel",
  "open then close",
  "privacy",
  "new search",
  "group filter",
  "sign-out",
  "session expiry",
]) {
  test("a slow return cannot override " + interruption, async (t) => {
    const { app, respond, window } = await fromDetails(t, "reuse");
    const pending = Promise.withResolvers();
    respond(pending.promise);
    const done = app.dismissEditor();
    await setImmediate();
    assert.equal(app.modal.value, "");
    if (interruption === "privacy") {
      app.toggleMask();
      app.toggleMask();
    } else if (interruption === "new search") app.query.value = "changed";
    else if (interruption === "group filter") app.navigate("all", "qa");
    else if (interruption === "sign-out") app.signOut();
    else if (interruption === "session expiry")
      window.dispatchEvent(new Event("signed-out"));
    else {
      app.show(app.envs.value[1], "details");
      if (interruption === "open then close") app.close();
    }
    pending.resolve(snapshot([profile("one", "late"), profile("two")]));
    await done;
    const other = interruption === "another panel";
    assert.equal(app.modal.value, other ? "details" : "");
    assert.equal(app.selected.value?.id, other ? "two" : undefined);
    assert.equal(app.preset.value, undefined);
    if (interruption === "sign-out" || interruption === "session expiry") {
      assert.equal(app.auth.value, false);
      assert.equal(app.envs.value.length, 0);
    }
  });
}

test("a superseded return cannot open old details while a conflict sync is pending", async (t) => {
  const { app, respond, window, reads } = await fromDetails(t);
  const older = Promise.withResolvers(),
    newer = Promise.withResolvers();
  respond(older.promise);
  const done = app.dismissEditor();
  await setImmediate();
  respond(newer.promise);
  window.dispatchEvent(new Event("profile-changed"));
  assert.equal(reads.length, 3);
  assert.equal(reads[1].signal.aborted, true);
  older.resolve(snapshot([profile("one", "late")]));
  await done;
  const inBetween = app.modal.value;
  newer.resolve(snapshot([profile("two")]));
  await setImmediate();
  assert.equal(inBetween, "");
  assert.equal(app.modal.value, "");
  assert.equal(app.selected.value, undefined);
  assert.equal(app.envs.value[0].id, "two");
});

async function mountLive(t) {
  const page = await mount(t);
  const one = { ...profile("one"), instance: null };
  const two = { ...profile("two"), instance: null };
  page.respond({
    ...snapshot([one, two], "start"),
    profilesRevision: "saved",
  });
  await page.app.refresh();
  return { ...page, one, two };
}
const active = {
  id: "one",
  instanceId: "initial",
  state: "running",
  contexts: [],
};

test("only a complete accepted list can retire a closed viewer's ticket", async (t) => {
  const { app, respond, one, two } = await mountLive(t);
  const owner = tickets.useControlTicket(active.instanceId);
  await owner.request(async () => ({ ticket: "current" }));
  respond({
    ...snapshot([{ ...one, instance: active }, two]),
    profilesRevision: "saved",
  });
  await app.refresh();
  app.query.value = "no match";
  assert.equal(app.rows.value.length, 0);
  respond({ revision: "catalog-next" });
  await app.refresh(false, true);
  assert.equal(owner.token.value, "current");

  const late = Promise.withResolvers();
  respond(late.promise);
  const old = app.refresh(false, true);
  respond({ revision: "live", instances: [active] });
  await app.refresh(false, true);
  late.resolve({ revision: "older", instances: [] });
  await old;
  assert.equal(owner.token.value, "current");
  respond({
    revision: "bad",
    instances: [{ ...active, id: "unknown", instanceId: "new" }],
  });
  await assert.rejects(app.refresh(false, true));
  assert.equal(owner.token.value, "current");
  for (const malformed of [
    snapshot([{ ...one, instance: {} }, two]),
    snapshot([{ ...two, instance: { ...active, instanceId: "another" } }]),
    snapshot([two, two]),
    { ...snapshot([]), instances: [] },
  ]) {
    respond(malformed);
    await app.refresh();
    assert.equal(owner.token.value, "current");
  }
  respond(snapshot([two]));
  await app.refresh();
  assert.equal(owner.token.value, "");
});

test("live sync retires only the stopped or replaced generation", async (t) => {
  const { app, respond } = await mountLive(t);
  const first = tickets.useControlTicket(active.instanceId);
  const second = tickets.useControlTicket("new");
  await first.request(async () => ({ ticket: "first" }));
  const pending = Promise.withResolvers();
  respond(pending.promise);
  const read = app.refresh(false, true);
  await second.request(async () => ({ ticket: "second" }));
  pending.resolve({ revision: "same", instances: [active] });
  await read;
  assert.equal(first.token.value, "first");
  assert.equal(second.token.value, "second");
  respond({
    revision: "changed",
    instances: [{ ...active, instanceId: "new" }],
  });
  await app.refresh(false, true);
  assert.equal(first.token.value, "");
  assert.equal(second.token.value, "second");
  respond({ revision: "empty", instances: [] });
  await app.refresh(false, true);
  assert.equal(second.token.value, "");
});

test("an open drawer checks health without retiring a ticket", async (t) => {
  const { app, respond, reads } = await mount(t, { health: true });
  const owner = tickets.useControlTicket("open");
  await owner.request(async () => ({ ticket: "current" }));
  app.show(app.envs.value[0], "details");
  respond({ ok: true });
  app.sync();
  await setImmediate();
  assert.equal(reads.at(-1).path, "v1/health");
  assert.equal(owner.token.value, "current");
});

test("a full response from a previous login cannot retire new tickets", async (t) => {
  const { app, respond } = await mountLive(t);
  await tickets
    .useControlTicket("old")
    .request(async () => ({ ticket: "old" }));
  const late = Promise.withResolvers();
  respond(late.promise);
  const old = app.refresh();
  app.signOut();
  await app.refresh();
  const current = tickets.useControlTicket("fresh");
  await current.request(async () => ({ ticket: "current" }));
  late.resolve(snapshot([]));
  await old;
  assert.equal(current.token.value, "current");
});

test("live updates replace sessions by environment without rewriting saved rows", async (t) => {
  const { app, respond, reads, one, two } = await mountLive(t);
  const sequence = [
    active,
    { ...active, state: "paused", contexts: ["secondary"] },
    { ...active, instanceId: "replacement" },
    null,
  ];
  let revision = "start";
  for (const [i, instance] of sequence.entries()) {
    respond({ revision: String(i), instances: instance ? [instance] : [] });
    await app.refresh(false, true);
    const { body } = reads.at(-1);
    assert.equal(body.profilesRevision, "saved");
    assert.equal(body.revision, revision);
    assert.equal(app.envs.value[0].instance, instance);
    assert.equal(app.envs.value[0].revision, "v1");
    assert.equal(one.instance, null);
    assert.equal(app.envs.value[1], two);
    assert.equal(app.running.value, instance ? 1 : 0);
    revision = String(i);
  }
  const last = app.envs.value;
  respond({ revision });
  await app.refresh(false, true);
  assert.equal(app.envs.value, last);
});

test("a superseded live poll cannot overwrite a later full refresh", async (t) => {
  const { app, respond, reads } = await mountLive(t);
  const late = Promise.withResolvers();
  respond(late.promise);
  const oldRead = app.refresh(false, true);
  const fresh = snapshot([profile("two", "new")], "changed");
  respond(fresh);
  await app.refresh();
  late.resolve({ revision: "stale", instances: [active] });
  await oldRead;
  assert.equal(app.envs.value, fresh.environments);
  // Older drivers never receive an extra field they cannot handle.
  respond({ revision: "changed" });
  await app.refresh(false, true);
  assert.deepEqual({ ...reads.at(-1).body }, { revision: "changed" });
});

test("an invalid live set preserves the last snapshot and forces a full retry", async (t) => {
  const { app, respond, reads, one, two } = await mountLive(t);
  for (const instances of [
    [active, { ...active, id: "unknown" }],
    [active, active],
    [{ ...active, instanceId: "" }],
  ]) {
    respond({ revision: "bad", instances });
    await assert.rejects(app.refresh(false, true));
    assert.equal(app.envs.value[0], one);
    assert.equal(app.envs.value[1], two);
    respond({ ...snapshot([one, two]), profilesRevision: "saved" });
    await app.refresh(false, true);
    assert.deepEqual({ ...reads.at(-1).body }, {});
  }
});

test("the first refresh after sign-out cannot reuse live identifiers", async (t) => {
  const { app, reads } = await mountLive(t);
  app.signOut();
  await app.refresh(false, true);
  assert.deepEqual({ ...reads.at(-1).body }, {});
});

test("one-off navigation sends the reviewed version but never updates the saved list", async (t) => {
  const { app, starts, one } = await mountLive(t);
  const address = "https://example.test/once?labels=x,y#section";
  app.show(one, "details");
  await app.start(one, address);
  assert.deepEqual(
    { ...starts[0] },
    {
      id: one.id,
      revision: one.revision,
      ignore_urls: true,
      start_url: address,
    },
  );
  assert.equal(app.modal.value, "");
  assert.deepEqual(one.urls, ["https://example.test/"]);
  app.show(one, "details");
  await app.start(one, "");
  assert.deepEqual(
    { ...starts[1] },
    {
      id: one.id,
      revision: one.revision,
      ignore_urls: true,
    },
  );
  await app.start(one);
  assert.deepEqual({ ...starts[2] }, { id: one.id });
});

test("one-off launches require the stopped, unmasked, reviewed row", async (t) => {
  const { app, starts, one, two } = await mountLive(t);
  await app.start(one, "");
  app.show(one, "details");
  await app.start(two, "");
  await app.start({ ...one, instance: active }, "");
  await app.start({ ...one, revision: undefined }, "");
  app.toggleMask();
  await app.start(one, "https://example.test/");
  assert.equal(starts.length, 0);
  assert.equal(app.modal.value, "details");
});
