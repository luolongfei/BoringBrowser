// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { setImmediate } from "node:timers/promises";
import { Script } from "node:vm";
import ts from "typescript";
import * as vue from "vue";
import { compileScript, parse } from "vue/compiler-sfc";
import * as proxyFields from "./src/proxyFields.ts";
import * as editorNumbers from "./src/editorNumbers.ts";
import * as startUrls from "./src/startUrls.ts";
import * as cookieFields from "./src/cookieFields.ts";

// Use Vue's real component, model, slot and unmount handling with a small in-memory
// host. No browser, Ant portal, credentials or network are required.
const scripts = new Map();
for (const name of [
  "Modal",
  "PrivacyNotice",
  "PanelDrawer",
  "AccountFields",
  "CookieFields",
  "CommonFields",
  "EnvironmentEditor",
]) {
  const filename = name + ".vue";
  const source = readFileSync(
    new URL("src/" + filename, import.meta.url),
    "utf8",
  );
  const { content } = compileScript(parse(source, { filename }).descriptor, {
    id: name,
    inlineTemplate: true,
  });
  const { outputText } = ts.transpileModule(content, {
    compilerOptions: {
      target: ts.ScriptTarget.ES2022,
      module: ts.ModuleKind.CommonJS,
      esModuleInterop: true,
    },
  });
  scripts.set("./" + filename, new Script(outputText, { filename }));
}
const settle = async () => {
  await setImmediate();
  await vue.nextTick();
};

class ApiError extends Error {
  constructor(code) {
    super(code);
    this.code = code;
  }
}
async function mount(t, { create = false, browsing, rejectChecked } = {}) {
  const doc = new EventTarget();
  const win = Object.assign(new EventTarget(), {
    innerWidth: 390,
    setTimeout,
    clearTimeout,
  });
  const walk = (node) => [node, ...node.children.flatMap(walk)];
  const pick = (node, fn) => walk(node).find(fn);
  const cls = (node, name) =>
    String(node.props.class).split(" ").includes(name);
  class Box {
    children = [];
    props = {};
    scrollTop = 0;
    tabIndex = 0;
    constructor(tag, text = "") {
      this.tag = tag;
      this.text = text;
      vue.markRaw(this);
    }
    get textContent() {
      return this.text + this.children.map((c) => c.textContent).join("");
    }
    get isConnected() {
      return root.contains(this);
    }
    showModal() {
      this.querySelector("[autofocus]")?.focus();
    }
    close() {}
    focus() {
      doc.activeElement = this;
    }
    contains(el) {
      return walk(this).includes(el);
    }
    setAttribute(k, v) {
      this.props[k] = v;
    }
    closest(selector) {
      if (selector === ".ant-drawer-content" || selector === ".ant-drawer")
        return this.tag === "aside" ? this : this.parent?.closest(selector);
      const reveal =
        selector === "[data-account-reveal]" &&
        "data-account-reveal" in this.props;
      return reveal || selector === this.tag
        ? this
        : this.parent?.closest(selector);
    }
    matches(selector) {
      return selector === ":disabled" && !!this.props.disabled;
    }
    getClientRects() {
      return [this.getBoundingClientRect()];
    }
    getBoundingClientRect() {
      return { top: 0, bottom: 40 };
    }
    querySelectorAll(selector) {
      return walk(this).filter((el) =>
        selector === "details"
          ? el.tag === "details"
          : ["input", "button", "textarea"].includes(el.tag),
      );
    }
    querySelector(selector) {
      const section = selector.match(/data-section="(\d+)"/)?.[1];
      const input = selector.match(/id="([^"]+)"/)?.[1];
      return pick(this, (el) => {
        if (input) return el.props.id === input;
        if (section) return String(el.props["data-section"]) === section;
        if (selector.includes("autofocus"))
          return "autofocus" in el.props || "data-initial-focus" in el.props;
        if (selector.includes("aria-pressed"))
          return el.props["aria-pressed"] === true;
        return cls(el, selector.slice(1));
      });
    }
  }
  const root = new Box("root");
  const id = (value) =>
    pick(root, (el) =>
      value === "cookie"
        ? el.props.id?.endsWith("-text-0")
        : el.props.id === value,
    );
  Object.assign(doc, {
    body: root,
    activeElement: root,
    getElementById: id,
    querySelector: () => null,
  });
  const renderer = vue.createRenderer({
    querySelector: (selector) => (selector === "body" ? root : null),
    createElement: (tag) => new Box(tag),
    createText: (text) => new Box("text", text),
    createComment: () => new Box("comment"),
    patchProp(el, key, _, v) {
      el.props[key] = v;
    },
    parentNode: (el) => el.parent,
    nextSibling: (el) =>
      el.parent?.children[el.parent.children.indexOf(el) + 1],
    setText(el, value) {
      el.text = value;
    },
    setElementText(el, value) {
      el.children = [];
      el.text = value;
    },
    insert(el, parent, anchor) {
      el.parent = parent;
      const children = parent.children;
      children.splice(
        anchor ? children.indexOf(anchor) : children.length,
        0,
        el,
      );
    },
    remove(el) {
      if (el.contains(doc.activeElement)) root.focus();
      el.parent.children.splice(el.parent.children.indexOf(el), 1);
      el.parent = null;
    },
  });
  const masked = vue.ref(false),
    calls = [];
  const pending = Promise.withResolvers();
  const history = [];
  const modules = {
    vue,
    "ant-design-vue": {
      Drawer: (_, { slots }) =>
        vue.h("aside", null, [
          slots.title(),
          slots.default(),
          slots.footer?.(),
        ]),
      Button: "button",
      Checkbox: "checkbox",
      Flex: "div",
      Input: "input",
      InputPassword: "input",
      InputNumber: "input",
      Textarea: "textarea",
      Select: "select",
      Switch: "switch",
    },
    "@phosphor-icons/vue": new Proxy({}, { get: () => "svg" }),
    "./i18n": { t: (value) => value },
    "./appearance": { themeOptions: [] },
    "./drawerSwipe": { attachDrawerSwipe: () => () => {} },
    "./overlayHistory": {
      registerOverlayBack(handler) {
        history.push(handler);
        return () => history.splice(history.indexOf(handler), 1);
      },
    },
    "./keyboard": {},
    "./toasts": {},
    "./api": {
      ApiError,
      modes: {},
      policies: {},
      async api(path, body, signal) {
        if (path === "v1/editor") return { tags: [], createToken: "ticket" };
        calls.push({ path, body, signal });
        if (path === "v1/environments/account") return pending.promise;
        if (path.endsWith("-checked") && rejectChecked)
          throw new ApiError(rejectChecked);
        return {};
      },
    },
    "./proxyFields": proxyFields,
    "./editorNumbers": editorNumbers,
    "./startUrls": startUrls,
    "./cookieFields": cookieFields,
    "./ProxyFields.vue": {
      setup(_, { expose }) {
        expose({ validate: () => "" });
        return () => null;
      },
    },
  };
  for (const [name, s] of scripts) {
    const exports = {};
    s.runInNewContext({
      exports,
      require: (name) => modules[name] ?? "stub",
      window: win,
      document: doc,
      clearTimeout,
      AbortController,
      ResizeObserver: class {
        observe() {}
        disconnect() {}
      },
    });
    modules[name] = exports;
  }
  const props = {
    selected: {
      id: "fixture",
      revision: "rev",
      name: "demo",
      hasAccount: true,
      browsing: browsing ?? { diskCacheMiB: 64, muteAudio: true },
      urls: [],
      size: [1280, 720],
      groupId: "qa",
    },
    group: "qa",
    groups: [{ id: "qa", groupName: "QA" }],
    profiles: [],
  };
  if (create) delete props.selected;
  const app = renderer.createApp({
    render: () =>
      vue.h(modules["./EnvironmentEditor.vue"].default, {
        ...props,
        masked: masked.value,
        "onUpdate:masked": (v) => (masked.value = v),
      }),
  });
  app.mount(root);
  t.after(() => app.unmount());
  await settle();
  const button = (label) =>
    pick(
      pick(root, (n) => n.tag === "dialog") ?? root,
      (n) => n.tag === "button" && n.textContent.trim() === label,
    );
  const click = async (el) => {
    assert.ok(el);
    el.props.onClick({});
    await settle();
  };
  const update = (key, value) => id(key).props["onUpdate:value"](value);
  return {
    id,
    button,
    root,
    masked,
    doc,
    calls,
    pending,
    update,
    click,
    history,
    hide: () => click(root.querySelector(".bb-drawer-privacy")),
    reveal: () => click(button("显示敏感信息")),
    submit: async () => {
      id("bb-editor").props.onSubmit({ preventDefault() {} });
      await settle();
    },
  };
}

test("masking removes all account fields and editor actions without dropping unsaved input", async (t) => {
  const v = await mount(t);
  const hide = v.root.querySelector(".bb-drawer-privacy");
  assert.equal(hide.props["aria-label"], "隐藏敏感信息");
  assert.equal(hide.props.type, "button");
  v.update("env-name", "local draft");
  v.update("cookie", "sample=fixture");
  await v.click(v.button("查看账号"));
  v.update("verify-account", "test");
  v.pending.resolve({ username: "sample-only" });
  await v.click(v.button("查看账号"));
  assert.equal(v.id("saved-username")?.props.value, "sample-only");
  v.id("cookie").focus();
  await v.hide();
  assert.equal(v.masked.value, true);
  for (const k of ["saved-username", "env-name", "cookie", "bb-editor"])
    assert(!v.id(k));
  assert(!v.button("保存环境"));
  assert(!v.root.querySelector(".bb-drawer-privacy"));
  assert.equal(v.doc.activeElement, v.button("显示敏感信息"));
  await v.reveal();
  assert(!v.id("saved-username"));
  assert(v.button("查看账号"));
  assert.equal(v.id("env-name").props.value, "local draft");
  assert.equal(v.id("cookie").props.value, "sample=fixture");
  assert.equal(v.doc.activeElement, v.id("cookie"));
  assert.equal(v.calls.length, 1);
});

test("an account reply arriving after masking cannot reopen the credentials", async (t) => {
  const v = await mount(t);
  await v.click(v.button("查看账号"));
  v.update("verify-account", "sample-only");
  await v.click(v.button("查看账号"));
  assert.equal(v.calls[0].signal.aborted, false);
  // Keyboard masking works even while a native dialog covers the drawer header.
  v.masked.value = true;
  await settle();
  assert(v.calls[0].signal.aborted);
  assert(!v.id("verify-account"));
  await v.reveal();
  v.pending.resolve({ username: "stale-fixture" });
  await settle();
  assert(!v.id("saved-username"));
  assert(v.button("查看账号"));
});

test("blank account replacement is blocked and keeping the original clears only its error", async (t) => {
  const v = await mount(t);
  await v.click(v.button("替换账号"));
  await v.submit();
  assert(v.id("editor-error"));
  assert.equal(v.doc.activeElement, v.id("platform-user"));
  assert.equal(v.id("platform-user").props["aria-describedby"], "editor-error");
  await v.click(v.button("保留原账号"));
  assert(!v.id("editor-error"));
  assert.equal(v.doc.activeElement, v.button("替换账号"));
  assert.equal(v.calls.length, 0);

  await v.click(v.button("替换账号"));
  v.update("env-name", "");
  await v.submit();
  const error = v.id("editor-error");
  assert.equal(v.doc.activeElement, v.id("env-name"));
  await v.click(v.button("保留原账号"));
  assert.equal(v.id("editor-error"), error);
  v.update("env-name", "draft");
  await v.submit();
  assert.equal(v.calls[0].path, "v1/environments/edit");
  assert(!Object.hasOwn(v.calls[0].body, "account"));
});

test("restoring a replacement draft does not move focus away from a chosen control", async (t) => {
  const v = await mount(t);
  await v.click(v.button("替换账号"));
  v.update("platform-user", "draft-user");
  v.update("platform-password", "draft-input");
  v.id("platform-user").focus();
  await v.hide();
  assert(!v.id("platform-password"));
  const close = v.root.querySelector(".ant-drawer-close");
  close.focus();
  v.masked.value = false;
  await settle();
  assert.equal(v.doc.activeElement, close);
  assert.equal(v.id("platform-user").props.value, "draft-user");
  assert.equal(v.id("platform-password").props.value, "draft-input");
  assert.equal(v.calls.length, 0);
});

test("a Cookie backup is cancelled by Back and masking without losing the draft", async (t) => {
  const v = await mount(t);
  const sample = JSON.stringify([
    { name: "test", value: "fixture", domain: "example.test", path: "/" },
  ]);
  v.update("cookie", sample);
  await settle();
  const open = () => v.click(v.root.querySelector(".cookie-backup-open"));
  await open();
  assert.equal(v.history.length, 2);
  assert.equal(
    v.doc.activeElement,
    v.root.querySelector(".cookie-backup-cancel"),
  );
  v.history.at(-1)();
  await settle();
  assert.equal(v.history.length, 1);
  assert(v.id("bb-editor"));
  await open();
  const oldConfirm = v.root.querySelector(".cookie-backup-confirm");
  assert(oldConfirm);
  v.masked.value = true;
  await settle();
  assert.equal(v.history.length, 1);
  assert(!v.root.querySelector(".cookie-backup-confirm"));
  await v.reveal();
  await v.click(oldConfirm);
  assert.equal(v.id("cookie").props.value, sample);
  assert(!v.root.querySelector(".cookie-backup-confirm"));
  assert.equal(v.calls.length, 0);
});

test("a new profile previews three independent folds without changing settings", async (t) => {
  const v = await mount(t, { create: true });
  const folds = () =>
    v.root.querySelector(".common-fields").querySelectorAll("details");
  const titles = folds().map(
    (fold) =>
      fold.children.find((child) => child.tag === "summary").textContent,
  );
  assert.equal(titles.length, 3);
  assert.match(titles[0], /媒体、提示与剪贴板/);
  assert.match(titles[1], /启动与清理.*窗口尺寸/);
  assert.match(titles[2], /性能与兼容.*省内存与磁盘缓存/);
  assert(folds().every((fold) => !("open" in fold.props) && !fold.open));
  folds()[0].open = folds()[2].open = true;
  await v.hide();
  assert(!v.root.querySelector(".common-fields"));
  await v.reveal();
  assert.deepEqual(
    folds().map((fold) => !!fold.open),
    [true, false, true],
  );
  v.update("env-name", "fixture");
  await v.submit();
  assert.equal(v.calls.length, 1);
  assert.equal(v.calls[0].path, "v1/environments/create");
  assert.deepEqual(Object.keys(v.calls[0].body.browsing), []);
  assert.deepEqual(Object.keys(v.calls[0].body.startup), []);
});

test("only the reported image or window input describes the current error", async (t) => {
  const v = await mount(t, { browsing: { blockImages: true } });
  const describe = (id) => v.id(id).props["aria-describedby"];
  v.update("desktop-window-size", "custom");
  await settle();
  const image = v.id("image-limit");
  image.props.onInput("1.5");
  await v.submit();
  assert.equal(v.doc.activeElement, image);
  assert.equal(describe("image-limit"), "editor-error image-help");
  assert.equal(describe("desktop-width"), "desktop-window-help");
  image.props.onInput("32");
  v.update("image-limit", 32);
  v.id("bb-editor").props.onInput();
  await settle();
  assert.equal(describe("image-limit"), "image-help");
  for (const field of ["desktop-width", "desktop-height"]) {
    v.update(field, "1");
    const fold = v.id(field).closest("details");
    fold.open = false;
    await v.submit();
    assert.equal(fold.open, true);
    assert.equal(v.doc.activeElement, v.id(field));
    assert.equal(describe(field), "editor-error desktop-window-help");
    const other =
      field === "desktop-width" ? "desktop-height" : "desktop-width";
    assert.equal(describe(other), "desktop-window-help");
    assert.equal(describe("desktop-window-size"), "desktop-window-help");
    v.update(field, "800");
    await settle();
    assert(!v.id("editor-error"));
    assert.equal(describe(field), "desktop-window-help");
  }
  assert.equal(v.calls.length, 0);
});

test("an unrelated edit preserves the saved disk cache target", async (t) => {
  const v = await mount(t);
  assert.equal(v.id("disk-cache-mib").props.value, "64");
  v.update("env-name", "renamed");
  await v.submit();
  assert.equal(v.calls[0].path, "v1/environments/edit");
  assert.deepEqual(
    { ...v.calls[0].body.browsing },
    {
      diskCacheMiB: 64,
      muteAudio: true,
    },
  );
});

test("clearing the disk cache target survives masking and removes only that setting", async (t) => {
  const v = await mount(t);
  v.update("disk-cache-mib", "");
  await v.hide();
  assert(!v.id("disk-cache-mib"));
  await v.reveal();
  assert.equal(v.id("disk-cache-mib").props.value, "");
  await v.submit();
  assert.deepEqual({ ...v.calls[0].body.browsing }, { muteAudio: true });
});

test("a masked invalid cache draft cannot silently submit the previous value", async (t) => {
  const v = await mount(t);
  const form = v.id("bb-editor");
  v.update("disk-cache-mib", "2048");
  await v.hide();
  form.props.onSubmit({ preventDefault() {} });
  await settle();
  assert.equal(v.calls.length, 0);
  await v.reveal();
  const input = v.id("disk-cache-mib");
  assert.equal(input.props.value, "2048");
  assert.equal(input.props["aria-invalid"], true);
  await v.submit();
  assert.equal(v.calls.length, 0);
  assert.equal(input.closest("details").open, true);
  assert.equal(v.doc.activeElement, input);
  assert.equal(input.props["aria-describedby"], "editor-error");
  v.update("disk-cache-mib", " １２８ ");
  await settle();
  assert.equal(input.props["aria-describedby"], "disk-cache-help");
  await v.submit();
  assert.equal(v.calls.length, 1);
  assert.equal(v.calls[0].body.browsing.diskCacheMiB, 128);
});

for (const create of [true, false]) {
  test(`checked ${create ? "create" : "edit"} verifies just before saving and keeps a duplicate draft`, async (t) => {
    const v = await mount(t, { create, rejectChecked: "account_name_taken" });
    if (create) v.update("env-name", "fixture");
    else await v.click(v.button("替换账号"));
    const toggle = () => v.id("check-username").props;
    assert.equal(toggle().disabled, true);
    v.update("platform-user", "Example User");
    v.update("platform-password", "sample-platform");
    await settle();
    assert.equal(toggle().disabled, false);
    toggle()["onUpdate:checked"](true);
    await v.submit();
    assert.equal(v.calls.length, 0);
    v.update("verify-account", "cancelled");
    await v.click(v.button("取消"));
    assert.equal(v.calls.length, 0);
    await v.submit();
    assert.equal(v.id("verify-account").props.value, "");
    v.update("verify-account", "sample-verification");
    await v.click(v.button("检查并保存"));
    assert.equal(v.calls.length, 1);
    assert(!v.id("verify-account"));
    const { path, body } = v.calls[0];
    assert.equal(
      path,
      create ? "v1/console/create-checked" : "v1/console/edit-checked",
    );
    assert.deepEqual(Object.keys(body).sort(), ["environment", "password"]);
    assert.equal(body.password, "sample-verification");
    assert.equal(body.environment.account.password, "sample-platform");
    assert.equal(body.environment.account.username, "Example User");
    assert.equal(body.environment.revision, create ? undefined : "rev");
    assert.equal(body.environment.createToken, create ? "ticket" : undefined);
    assert(!JSON.stringify(body.environment).includes("sample-verification"));
    assert(!Object.hasOwn(body.environment, "checkUsername"));
    assert.equal(v.doc.activeElement, v.id("platform-user"));
    assert.equal(
      v.id("platform-user").props["aria-describedby"],
      "editor-error",
    );
    assert.equal(v.id("platform-user").props.value, "Example User");
    assert.equal(toggle().checked, true);
    await v.submit();
    assert.equal(v.calls.length, 1);
    assert.equal(v.id("verify-account").props.value, "");
    await v.click(v.button("取消"));
    toggle()["onUpdate:checked"](false);
    await v.submit();
    assert.equal(v.calls.length, 2);
    assert.equal(
      v.calls[1].path,
      create ? "v1/environments/create" : "v1/environments/edit",
    );
    assert.deepEqual(v.calls[1].body, body.environment);
  });
}

test("leaving the page cancels verification without discarding a typed username", async (t) => {
  const v = await mount(t);
  await v.click(v.button("替换账号"));
  v.update("platform-user", "draft");
  await settle();
  v.id("check-username").props["onUpdate:checked"](true);
  await v.submit();
  v.update("verify-account", "discard");
  v.doc.hidden = true;
  v.doc.dispatchEvent(new Event("visibilitychange"));
  await settle();
  assert(!v.id("verify-account"));
  v.doc.hidden = false;
  await v.submit();
  assert.equal(v.id("verify-account").props.value, "");
  await v.click(v.button("取消"));
  assert.equal(v.id("platform-user").props.value, "draft");
  assert.equal(v.id("check-username").props.checked, true);
  v.update("platform-user", " ");
  await settle();
  assert.equal(v.id("check-username").props.disabled, true);
  assert.equal(v.id("check-username").props.checked, false);
  v.update("platform-user", "other");
  await settle();
  v.id("check-username").props["onUpdate:checked"](true);
  await v.click(v.button("保留原账号"));
  await v.click(v.button("替换账号"));
  assert.equal(v.id("check-username").props.checked, false);
  assert.equal(v.calls.length, 0);
});
