// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { Script } from "node:vm";
import ts from "typescript";
import * as vue from "vue";
import { compileScript, parse } from "vue/compiler-sfc";
import * as cookieFields from "./src/cookieFields.ts";
import * as editorNumbers from "./src/editorNumbers.ts";
import * as proxyFields from "./src/proxyFields.ts";
import * as startUrls from "./src/startUrls.ts";

// Run just the two component setup functions with isolated, in-memory requests.
function compile(name) {
  const filename = name + ".vue";
  const source = readFileSync(
    new URL("src/" + filename, import.meta.url),
    "utf8",
  );
  const { descriptor, errors } = parse(source, { filename });
  assert.deepEqual(errors, []);
  const { content } = compileScript(descriptor, { id: name });
  return new Script(
    ts.transpileModule(content, {
      compilerOptions: {
        target: ts.ScriptTarget.ES2022,
        module: ts.ModuleKind.CommonJS,
      },
    }).outputText,
    { filename },
  );
}
const editor = compile("EnvironmentEditor"),
  dialog = compile("EditorConflict");
const detail = "v1/environments/detail";
const edit = "v1/environments/edit";
class ApiError extends Error {
  constructor(code) {
    super(code);
    this.code = code;
  }
}
function mount(t, component, props, api, emit) {
  const scope = vue.effectScope();
  t.after(() => scope.stop());
  const exports = {};
  let start;
  const modules = {
    vue: {
      ...vue,
      useModel: (obj, name) => vue.toRef(obj, name),
      useId: () => "test",
      onMounted: (fn) => {
        start = fn;
      },
      onBeforeUnmount: vue.onScopeDispose,
    },
    "./api": {
      api,
      ApiError,
      modes: { persistent: "persistent", temporary: "temporary" },
      policies: { auto: "auto" },
    },
    "./i18n": { t: (s) => s },
    "./cookieFields": cookieFields,
    "./editorNumbers": editorNumbers,
    "./proxyFields": proxyFields,
    "./startUrls": startUrls,
  };
  component.runInNewContext({
    exports,
    require: (name) => modules[name] ?? {},
    window: Object.assign(new EventTarget(), { setTimeout }),
    clearTimeout,
    AbortController,
    Event,
    document: { getElementById: () => undefined },
  });
  const state = scope.run(() =>
    exports.default.setup(vue.reactive(props), { emit, expose: () => {} }),
  );
  return { state, start, stop: () => scope.stop() };
}

async function conflict(t, reason = new ApiError("profile_changed")) {
  const original = {
    id: "example",
    seq: 11,
    revision: "first",
    name: "before",
    groupId: "qa",
    groupName: "First",
    tags: ["a"],
    tagNames: ["One"],
    mode: "persistent",
    policy: "auto",
    instance: null,
    urls: ["https://example.invalid/PRIVATE-url"],
    remark: "PRIVATE-notes",
    platform: "PRIVATE-platform",
    proxy: { server: "http://PRIVATE-proxy.invalid:8080", authenticated: true },
    hasAccount: true,
    pendingCookieCount: 7,
    size: [1280, 720],
    browsing: { diskCacheMiB: 64 },
  };
  const latest = {
    ...original,
    name: "after",
    revision: "next",
    groupName: "Current",
    tagNames: ["Two"],
    browsing: { diskCacheMiB: 32 },
  };
  const requests = [],
    events = [];
  const responses = {
    [edit]: reason,
    [detail]: latest,
    "v1/groups": [{ id: "qa", groupName: "Current" }],
    "v1/editor": { tags: [{ id: "a", tagName: "One" }], proxies: [] },
  };
  async function api(path, body, signal) {
    requests.push({ path, body, signal });
    if (!(path in responses)) throw new Error("unexpected request");
    const answer = responses[path];
    if (answer instanceof Error) throw answer;
    return answer;
  }
  const host = mount(
    t,
    editor,
    {
      selected: original,
      groups: [{ id: "qa", groupName: "First" }],
      profiles: [],
      masked: false,
    },
    api,
    (event) => events.push(event),
  );
  const form = host.state;
  await host.start();
  requests.length = 0;
  const draft = form.draft.value;
  Object.assign(draft, {
    name: "mine",
    diskCacheDraft: "96",
    accountMode: "replace",
    account: { password: "PRIVATE-account" },
    keep: false,
    user: "PRIVATE-user",
    pass: "PRIVATE-secret",
    cookieRows: [{ text: "test=PRIVATE-cookie", hostname: "example.invalid" }],
  });
  await form.save();
  assert.deepEqual(
    requests.map((r) => r.path),
    [edit],
  );
  assert.equal(form.canReview.value, true);
  assert.equal(form.reviewing.value, false);
  assert.equal(form.dirty.value, true);
  responses["v1/editor"] = { tags: [{ id: "a", tagName: "Two" }], proxies: [] };
  function open() {
    form.reviewing.value = true;
    const view = mount(
      t,
      dialog,
      {
        request: form.editorRequest,
        original: form.selected.value,
        draft: form.reviewDraft.value,
      },
      api,
      (event, ...args) => {
        if (event === "dismiss") form.reviewing.value = false;
        if (event === "reload") form.reloadReviewed(...args);
      },
    );
    const stop = vue.watch(form.reviewing, (active) => {
      if (!active) {
        view.stop();
        stop();
      }
    });
    t.after(stop);
    return { d: view.state, ready: view.start() };
  }
  return { form, draft, responses, original, latest, requests, events, open };
}
async function confirm(d) {
  d.confirming.value = true;
  await d.review(true);
}

test("review is opt-in, limits the comparison to ordinary settings and preserves the draft on cancel", async (t) => {
  const { form, draft, requests, open } = await conflict(t);
  await form.save();
  assert.equal(requests.length, 1);
  const { d, ready } = open();
  await ready;
  const rows = JSON.parse(JSON.stringify(d.rows.value));
  assert.deepEqual(
    rows.find((r) => r.label === "环境名称"),
    { label: "环境名称", original: "before", draft: "mine", latest: "after" },
  );
  assert.deepEqual(
    rows.find((r) => r.label === "磁盘缓存建议值"),
    {
      label: "磁盘缓存建议值",
      original: "64 MiB",
      draft: "96 MiB",
      latest: "32 MiB",
    },
  );
  assert.doesNotMatch(
    JSON.stringify([rows, form.reviewDraft.value]),
    /PRIVATE|Cookie|account|proxy|urls|remark/i,
  );
  await d.review(true); // no confirmation yet
  assert.deepEqual(
    requests.map((r) => r.path),
    [edit, detail],
  );
  assert.equal(JSON.stringify(requests[1].body), '{"id":"example"}');
  d.confirming.value = true;
  d.dismiss();
  await vue.nextTick();
  assert.equal(form.reviewing.value, false);
  assert.equal(form.draft.value, draft);
  assert.equal(form.saveDisabled.value, true);
  assert.equal(form.selected.value.revision, "first");
});

test("confirmed reload replaces the local baseline, never writes, and sends the fresh revision on the next edit", async (t) => {
  const { form, responses, requests, events, original, open } =
    await conflict(t);
  const { d, ready } = open();
  await ready;
  await confirm(d);
  assert.deepEqual(
    requests.map((r) => r.path),
    [edit, detail, "v1/groups", "v1/editor", detail],
  );
  assert.equal(form.selected.value.revision, "next");
  assert.equal(original.revision, "first");
  assert.equal(form.dirty.value, false);
  assert.equal(form.saveDisabled.value, false);
  assert.equal(form.draft.value.name, "after");
  assert.equal(form.fieldsRevision.value, 1);
  assert.doesNotMatch(
    JSON.stringify(form.draft.value),
    /PRIVATE-(account|secret|user|cookie)/,
  );
  responses[edit] = {};
  form.draft.value.name = "revised";
  await form.save();
  const body = requests.at(-1).body;
  assert.equal(body.revision, "next");
  assert.equal(body.selectedCatalog.group.groupName, "Current");
  assert.equal(body.selectedCatalog.tags[0].tagName, "Two");
  for (const key of ["account", "startupCookies", "proxy"])
    assert(!(key in body));
  assert.deepEqual(events, ["saved"]);
});

test("missing or busy profiles and failed reads are retryable and do not replace or stop anything", async (t) => {
  const { form, draft, requests, responses, latest, open } = await conflict(
    t,
    new ApiError("not_found"),
  );
  responses[detail] = new ApiError("not_found");
  const { d, ready } = open();
  await ready;
  assert.equal(d.message.value, "missing");
  for (const bad of [
    new Error("PRIVATE-response"),
    { ...latest, id: "other" },
    { ...latest, seq: 12 },
    { ...latest, revision: "" },
  ]) {
    responses[detail] = bad;
    await d.review();
    assert.equal(d.message.value, "failed");
    assert.equal(d.current.value, undefined);
  }
  responses[detail] = { ...latest, instance: { instanceId: "active" } };
  await d.review();
  await confirm(d);
  assert.equal(form.draft.value, draft);
  assert(requests.slice(1).every((r) => r.path === detail));
  responses[detail] = latest;
  await d.review();
  assert.equal(d.current.value.instance, null);
  await confirm(d);
  assert.equal(form.dirty.value, false);
});

test("busy saves can be retried without discarding edits", async (t) => {
  const { form, draft, requests, responses, events } = await conflict(
    t,
    new ApiError("environment_busy"),
  );
  assert.equal(form.saveDisabled.value, false);
  responses[edit] = {};
  await form.save();
  assert.deepEqual(
    requests.map((r) => r.path),
    [edit, edit],
  );
  assert.equal(requests.at(-1).body.name, draft.name);
  assert.deepEqual(events, ["saved"]);
});

test("a second change, catalog rename or failure requires a fresh explicit review", async (t) => {
  const { form, draft, responses, latest, open } = await conflict(t);
  const { d, ready } = open();
  await ready;
  responses[detail] = { ...latest, revision: "third" };
  await confirm(d);
  assert.equal(d.message.value, "changed");
  assert.equal(d.confirming.value, false);
  responses["v1/groups"] = [{ id: "qa", groupName: "Renamed" }];
  await confirm(d);
  assert.equal(d.message.value, "changed");
  responses["v1/editor"] = new Error("PRIVATE-response");
  await confirm(d);
  assert.equal(d.message.value, "failed");
  assert.equal(form.draft.value, draft);
  assert.equal(form.selected.value.revision, "first");
});

test("masking while confirming aborts the read and ignores a late reply, even after revealing again", async (t) => {
  const { form, draft, requests, responses, latest, open } = await conflict(
    t,
    new Error("response lost"),
  );
  const { d, ready } = open();
  await ready;
  const deferred = Promise.withResolvers();
  responses[detail] = deferred.promise;
  const pending = confirm(d);
  await new Promise((resolve) => setImmediate(resolve));
  const request = requests.at(-1);
  assert.equal(request.path, detail);
  assert.equal(request.signal.aborted, false);
  form.masked.value = true;
  await vue.nextTick();
  assert.equal(request.signal.aborted, true);
  form.masked.value = false;
  await vue.nextTick();
  deferred.resolve(latest);
  await pending;
  assert.equal(form.draft.value, draft);
  assert.equal(form.reviewing.value, false);
  assert.equal(form.saveDisabled.value, true);
  assert.equal(requests.filter((r) => r.path === edit).length, 1);
});
