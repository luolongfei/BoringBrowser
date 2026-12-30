// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { Script } from "node:vm";
import ts from "typescript";
import * as vue from "vue";
import { compileScript, parse } from "vue/compiler-sfc";
import * as fields from "./src/cookieFields.ts";

// Mount the actual dialog and CookieFields templates on an in-memory Vue host.
function compile(name) {
  const source = readFileSync(
    new URL(`src/${name}.vue`, import.meta.url),
    "utf8",
  );
  const { content } = compileScript(parse(source).descriptor, {
    id: name,
    inlineTemplate: true,
  });
  return new Script(
    ts.transpileModule(content, {
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        target: ts.ScriptTarget.ES2022,
      },
    }).outputText,
  );
}
const modal = compile("Modal");
const editor = compile("CookieFields");
const element = (tag, text = "") =>
  vue.markRaw({
    tag,
    text,
    props: {},
    children: [],
    isConnected: true,
    showModal() {},
    close() {},
    querySelector: () => null,
  });
function remove(node) {
  const siblings = node.parent?.children;
  if (siblings?.includes(node)) siblings.splice(siblings.indexOf(node), 1);
  node.isConnected = false;
}
function walk(node) {
  return [node, ...node.children.flatMap(walk)];
}
function words(node) {
  return walk(node)
    .map((n) => n.text)
    .join("");
}
const draft = (text = "a=one; b=two") => ({
  cookieRows: [{ text, hostname: text ? "fixture.test" : "" }],
  clearCookies: false,
  account: { password: "saved-password" },
  startupCookies: [{ name: "stored", value: "saved-value" }],
});

function mount(t, input = draft(), savedCount = 0) {
  const root = element("main"),
    body = element("body");
  const renderer = vue.createRenderer({
    createElement: element,
    createText: (text) => element("#text", text),
    createComment: () => element("#comment"),
    setText: (node, value) => (node.text = value),
    setElementText: (node, value) => (node.text = value),
    patchProp: (node, key, _, value) => (node.props[key] = value),
    parentNode: (node) => node.parent,
    nextSibling(node) {
      const all = node.parent.children;
      return all[all.indexOf(node) + 1] ?? null;
    },
    querySelector: () => body,
    insert(child, parent, before) {
      if (child.parent) remove(child);
      const all = parent.children;
      all.splice(before ? all.indexOf(before) : all.length, 0, child);
      child.parent = parent;
      child.isConnected = true;
    },
    remove,
  });
  const files = [],
    clicks = [],
    timers = [],
    revoked = [];
  const clipboard = {};
  let back;
  const modules = {
    vue,
    "./cookieFields": fields,
    "./i18n": { t: (msg, options) => msg.replace("{n}", options?.n) },
    "./overlayHistory": {
      registerOverlayBack(fn) {
        back = fn;
        return () => {
          back = undefined;
        };
      },
    },
    "ant-design-vue": {
      Button: (props, { slots }) => vue.h("button", props, slots.default?.()),
      Input: "input",
      Textarea: "textarea",
    },
    "@phosphor-icons/vue": { PhPlus: "i", PhX: "i" },
  };
  function load(script) {
    const exports = {};
    script.runInNewContext({
      exports,
      require: (key) => modules[key],
      Blob,
      navigator: { clipboard },
      document: {
        createElement(tag) {
          assert.equal(tag, "a");
          return {
            click() {
              clicks.push(this.download);
            },
          };
        },
      },
      URL: {
        createObjectURL(file) {
          files.push(file);
          return "blob:fixture";
        },
        revokeObjectURL(url) {
          revoked.push(url);
        },
      },
      setTimeout: (fn) => timers.push(fn),
    });
    return exports;
  }
  modules["./Modal.vue"] = load(modal);
  const component = load(editor).default;
  const props = vue.reactive({ draft: input, savedCount, disabled: false });
  const app = renderer.createApp({
    render: () => vue.h(component, { ...props, ref: "fields" }),
  });
  const vm = app.mount(root);
  let mounted = true;
  function close() {
    if (mounted) app.unmount();
    mounted = false;
  }
  t.after(close);
  const find = (name) =>
    [...walk(root), ...walk(body)].find((node) => node.props.class === name);
  async function open() {
    find("cookie-backup-open").props.onClick();
    await vue.nextTick();
  }
  return {
    root,
    body,
    props,
    files,
    clicks,
    timers,
    revoked,
    clipboard,
    close,
    find,
    open,
    back: () => back(),
    closing: () => vm.$refs.fields.cancelBackup(),
  };
}

test("show only the draft count, then export exactly once with no saved data", async (t) => {
  const ui = mount(t, draft(""), 81);
  assert(!ui.find("cookie-backup-open"));
  walk(ui.root)
    .find((node) => node.tag === "button" && words(node) === "替换待导入项")
    .props.onClick();
  ui.props.draft.cookieRows[0].text = "a=one; b=two";
  ui.props.draft.cookieRows[0].hostname = "fixture.test";
  await vue.nextTick();
  await ui.open();
  assert.equal(ui.files.length, 0);
  assert.match(words(ui.body), /2 条 Cookie.*明文 JSON/);
  assert.doesNotMatch(words(ui.body), /one|two|fixture\.test|81|saved-/);
  const cancel = ui.find("cookie-backup-cancel");
  assert.deepEqual(
    walk(ui.body).filter((node) => "autofocus" in node.props),
    [cancel],
  );
  const confirm = ui.find("cookie-backup-confirm").props.onClick;
  confirm();
  confirm();
  await vue.nextTick();
  assert(!ui.find("cookie-backup-confirm"));
  assert.deepEqual(ui.clicks, ["startup-cookies.json"]);
  assert.equal(ui.files.length, 1);
  assert.equal(ui.files[0].type, "application/json");
  assert.deepEqual(JSON.parse(await ui.files[0].text()), [
    { name: "a", value: "one", domain: "fixture.test" },
    { name: "b", value: "two", domain: "fixture.test" },
  ]);
  ui.timers.forEach((fn) => fn());
  assert.deepEqual(ui.revoked, ["blob:fixture"]);
});

for (const [reason, cancel] of Object.entries({
  cancel: (ui) => ui.find("cookie-backup-cancel").props.onClick(),
  escape: (ui) =>
    ui.find("dialog").props.onCancel(new Event("cancel", { cancelable: true })),
  back: (ui) => ui.back(),
  drawer: (ui) => ui.closing(),
  mask: (ui) => ui.close(),
  disabled: (ui) => (ui.props.disabled = true),
  replacement: (ui) => (ui.props.draft = draft()),
  "same-count edit": (ui) =>
    (ui.props.draft.cookieRows[0].text = "a=changed; b=two"),
  "pending removal": (ui) => (ui.props.draft.clearCookies = true),
})) {
  test(`${reason} invalidates confirmation without creating a download`, async (t) => {
    const ui = mount(t);
    await ui.open();
    const confirm = ui.find("cookie-backup-confirm").props.onClick;
    cancel(ui);
    await vue.nextTick();
    confirm();
    assert(!ui.find("cookie-backup-confirm"));
    assert.deepEqual(
      [ui.files.length, ui.clicks.length, ui.timers.length],
      [0, 0, 0],
    );
  });
}

test("invalid or empty input cannot open a confirmation", async (t) => {
  for (const text of ["bad data", ""]) {
    const ui = mount(t, draft(text));
    await ui.open();
    assert(!ui.find("cookie-backup-confirm"));
    assert.equal(ui.files.length, 0);
  }
});

test("a late clipboard reply cannot replace the reviewed input", async (t) => {
  const ui = mount(t);
  let reply;
  ui.clipboard.readText = () => new Promise((resolve) => (reply = resolve));
  ui.find("cookie-fields full").querySelector = () => ({
    isConnected: true,
    focus: () => assert.fail("stale clipboard reply"),
  });
  const paste = walk(ui.root)
    .find((node) => node.tag === "button" && words(node) === "粘贴")
    .props.onClick();
  await ui.open();
  reply("other=fixture");
  await paste;
  assert.equal(ui.props.draft.cookieRows[0].text, "a=one; b=two");
  assert.equal(ui.files.length, 0);
  ui.find("cookie-backup-confirm").props.onClick();
  assert.equal(ui.files.length, 1);
  assert.deepEqual(
    JSON.parse(await ui.files[0].text()).map((cookie) => cookie.name),
    ["a", "b"],
  );
});
