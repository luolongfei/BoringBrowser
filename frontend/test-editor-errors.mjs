// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { Script } from "node:vm";
import ts from "typescript";
import * as vue from "vue";
import { compileScript, parse } from "vue/compiler-sfc";
import * as cookieFields from "./src/cookieFields.ts";
import * as proxyFields from "./src/proxyFields.ts";
import * as startUrls from "./src/startUrls.ts";
import * as editorNumbers from "./src/editorNumbers.ts";

function compile(name) {
  const source = readFileSync(
    new URL("src/" + name + ".vue", import.meta.url),
    "utf8",
  );
  const { content } = compileScript(parse(source).descriptor, { id: name });
  return new Script(
    ts.transpileModule(content, {
      compilerOptions: {
        target: ts.ScriptTarget.ES2022,
        module: ts.ModuleKind.CommonJS,
      },
    }).outputText,
  );
}
const editorScript = compile("EnvironmentEditor"),
  cookies = compile("CookieFields"),
  proxies = compile("ProxyFields");
class ApiError extends Error {
  constructor(code) {
    super(code);
    this.code = code;
  }
}

// Measure the viewport after all three SFCs finish their Vue ticks. Focusing a
// control may scroll the inner form, but a later section jump can undo that.
async function mount(t, code = "invalid_cookies") {
  const calls = [],
    nodes = new Map();
  let height = 260,
    resize;
  const document = { getElementById: (id) => nodes.get(id) };
  const viewport = Object.assign(new EventTarget(), {
    height: 800,
    scale: 1,
    offsetTop: 0,
  });
  const sectionTops = [0, 700, 5000, 6000, 7300];
  const sections = sectionTops.map((y, section) => ({
    contains: (el) => el.section === section,
    getBoundingClientRect: () => ({ top: y - root.scrollTop }),
  }));
  const root = vue.markRaw({
    scrollTop: 7300,
    scrollHeight: 8500,
    isConnected: true,
    get clientHeight() {
      return height;
    },
    getBoundingClientRect: () => ({ top: 0, bottom: height }),
    contains: (el) => nodes.has(el.id),
    querySelectorAll: (selector) =>
      selector === "[data-section]" ? sections : [],
    querySelector(selector) {
      const match = /data-section="(\d+)"/.exec(selector);
      if (match) return sections[Number(match[1])];
      return nodes.get(/id="(.+)"/.exec(selector)?.[1] ?? selector.slice(1));
    },
  });
  function field(id, section, y, fold) {
    const el = {
      id,
      section,
      closest: (selector) => (selector === "details" ? fold : null),
      matches: () => false,
      getBoundingClientRect: () => ({
        top: y - root.scrollTop,
        bottom: y + 36 - root.scrollTop,
      }),
      focus(options) {
        if (fold && !fold.open) return;
        document.activeElement = this;
        if (!options?.preventScroll) this.scrollIntoView();
      },
      scrollIntoView() {
        if (section === undefined) return;
        if (y < root.scrollTop) root.scrollTop = y;
        if (y + 36 > root.scrollTop + height) root.scrollTop = y + 36 - height;
      },
      visible: () => y >= root.scrollTop && y + 36 <= root.scrollTop + height,
    };
    nodes.set(id, el);
    return el;
  }
  field("editor-error");
  const noop = () => {};
  const modules = {
    vue: {
      ...vue,
      onMounted: noop,
      onBeforeUnmount: noop,
      useModel: (props, name) => vue.toRef(props, name),
      useId: () => "draft",
    },
    "./i18n": { t: (v) => v },
    "./editorNumbers": editorNumbers,
    "./startUrls": startUrls,
    "./cookieFields": cookieFields,
    "./proxyFields": proxyFields,
    "./api": {
      ApiError,
      async api(path) {
        calls.push(path);
        throw new ApiError(code);
      },
    },
  };
  const scope = vue.effectScope();
  t.after(() => scope.stop());
  function setup(script, props, emit = noop) {
    const exports = {};
    script.runInNewContext({
      exports,
      require: (k) => modules[k] ?? {},
      document,
      window: { setTimeout, visualViewport: viewport },
      clearTimeout,
      AbortController,
      ResizeObserver: class {
        constructor(fn) {
          resize = fn;
        }
        observe() {}
        disconnect() {}
      },
    });
    return scope.run(() =>
      exports.default.setup(vue.reactive(props), { emit, expose: noop }),
    );
  }
  const editor = setup(editorScript, {
    selected: {
      id: "example",
      name: "Example",
      groupId: "qa",
      urls: [],
      size: [1280, 720],
    },
    groups: [{ id: "qa", groupName: "QA" }],
    profiles: [],
    masked: false,
  });
  const draft = editor.draft.value;
  const child = (extras) => ({
    ...extras,
    draft,
    disabled: false,
    get invalid() {
      return editor.invalid.value;
    },
  });
  const onChange = (event) => {
    if (event === "clearError") editor.clearError();
  };
  function mountCookie(savedCount) {
    const cookie = setup(
      cookies,
      child({ savedCount, inputPrefix: editor.cookiePrefix }),
      onChange,
    );
    cookie.root.value = root;
    editor.cookieFields.value = vue.markRaw(cookie);
    return cookie;
  }
  const cookie = mountCookie(0);
  const proxy = setup(
    proxies,
    child({ library: editor.meta.value.proxies, profiles: [] }),
    onChange,
  );
  proxy.root.value = editor.scroller.value = root;
  editor.proxyFields.value = vue.markRaw(proxy);
  await vue.nextTick();
  return {
    editor,
    draft,
    field,
    calls,
    document,
    cookie,
    mountCookie,
    proxy,
    viewport,
    root,
    resize(n) {
      height = n;
      resize();
    },
  };
}

test("saving a long Cookie draft reveals the failing row even when the keyboard reduces the viewport", async (t) => {
  const { editor, draft, field, document, calls, resize } = await mount(t);
  draft.cookieRows = Array.from({ length: 20 }, (_, n) => ({
    text: "sample=" + n,
    hostname: n === 19 ? "" : "fixture.test",
  }));
  const target = field("draft-hostname-19", 1, 4550);
  await editor.save();
  assert.equal(document.activeElement, target);
  assert.equal(editor.tab.value, 1);
  assert(target.visible());
  resize(120);
  assert(target.visible());
  assert.equal(calls.length, 0);
});

for (const op of ["checkProxy", "save"]) {
  test(
    op + " reveals the missing proxy password on a narrow screen",
    async (t) => {
      const { draft, field, document, editor, calls } = await mount(t);
      Object.assign(
        draft,
        proxyFields.editProxyDraft({
          protocol: "socks5",
          host: "fixture.test",
          port: "1080",
        }),
        { user: "example" },
      );
      const target = field("pass", 2, 5740);
      await editor[op]();
      assert.equal(document.activeElement, target);
      assert.equal(editor.tab.value, 2);
      assert(target.visible());
      assert.equal(calls.length, 0);
    },
  );
}
for (const [code, section, target] of [
  ["invalid_cookies", 1, "editor-error"],
  ["invalid_account", 0, "editor-error"],
  ["invalid_platform", 0, "env-platform"],
]) {
  test(
    code + " moves to the field or the summary if no field is known",
    async (t) => {
      const { editor, calls, field, document } = await mount(t, code);
      field("env-platform", 0, 540);
      await editor.save();
      assert.equal(calls.length, 1);
      assert.equal(editor.tab.value, section);
      assert.equal(document.activeElement?.id, target);
    },
  );
}

test("the virtual keyboard can resize without a drawer resize and zoom is left alone", async (t) => {
  const { editor, draft, field, viewport, root } = await mount(t);
  draft.accountMode = "replace";
  draft.account = {};
  const target = field("platform-user", 0, 610);
  await editor.save();
  assert.equal(editor.invalid.value, "platform-user");
  const initial = root.scrollTop;
  viewport.height = 120;
  viewport.scale = 2;
  viewport.dispatchEvent(new Event("resize"));
  assert.equal(root.scrollTop, initial);
  viewport.scale = 1;
  viewport.dispatchEvent(new Event("resize"));
  assert.equal(target.getBoundingClientRect().bottom, 120);
  editor.clearError();
  viewport.height = 96;
  viewport.dispatchEvent(new Event("resize"));
  assert.equal(target.getBoundingClientRect().bottom, 120);
});

test("an invalid disk cache target opens performance settings and keeps the user's input", async (t) => {
  const { editor, draft, field, document } = await mount(t);
  const fold = { open: false, parentElement: { closest: () => null } };
  draft.browsing.diskCacheMiB = 64;
  draft.diskCacheDraft = "2048";
  const target = field("disk-cache-mib", 3, 7080, fold);
  await editor.save();
  assert(fold.open);
  assert.equal(editor.tab.value, 3);
  assert.equal(document.activeElement, target);
  assert.equal(draft.diskCacheDraft, "2048");
  assert.equal(draft.browsing.diskCacheMiB, 64);
});

test("window size errors open nested disclosures before focusing", async (t) => {
  const { editor, draft, field, document } = await mount(t);
  const outer = { open: false },
    inner = { open: false, parentElement: { closest: () => outer } };
  draft.desktopDraft = ["499", "600"];
  const target = field("desktop-width", 3, 7080, inner);
  await editor.save();
  assert(inner.open && outer.open);
  assert.equal(editor.tab.value, 3);
  assert.equal(document.activeElement, target);
  assert(target.visible());
});

test("removing a Cookie row clears its error association before the next validation", async (t) => {
  const { editor, draft, cookie, field } = await mount(t);
  draft.cookieRows = [
    { text: "", hostname: "" },
    { text: "{", hostname: "" },
  ];
  field("draft-text-1", 1, 1400);
  await editor.save();
  assert.equal(
    cookie.fieldState(1, "text")["aria-describedby"],
    "editor-error",
  );
  assert.equal(cookie.fieldState(0, "text")["aria-invalid"], false);
  cookie.remove(1);
  await vue.nextTick();
  assert.equal(editor.error.value, "");
  assert.equal(cookie.fieldState(0, "text")["aria-describedby"], undefined);
  assert.equal(cookie.validate(), undefined);
});

test("an empty pending replacement stays editable on privacy remount until cancelled", async (t) => {
  const { editor, mountCookie, field, document, calls } = await mount(t);
  const target = field("draft-text-0", 1, 960);
  mountCookie(3).replace();
  await editor.save();
  assert.equal(document.activeElement, target);
  const restored = mountCookie(3);
  assert(restored.replacing.value);
  assert.equal(
    restored.fieldState(0, "text")["aria-describedby"],
    "editor-error",
  );
  await editor.save();
  assert.equal(calls.length, 0);
  restored.reset();
  assert.equal(editor.error.value, "");
  assert(!mountCookie(3).replacing.value);
  assert(!editor.dirty.value);
});

test("a backup error stays in the Cookie component with its own accessible description", async (t) => {
  const { cookie, draft, field, document, editor } = await mount(t);
  draft.cookieRows = [{ text: "{", hostname: "" }];
  const target = field("draft-text-0", 1, 900);
  cookie.backup();
  await vue.nextTick();
  assert.equal(document.activeElement, target);
  assert.equal(
    cookie.fieldState(0, "text")["aria-describedby"],
    "draft-notice",
  );
  assert.equal(cookie.backupCount.value, 0);
  assert.equal(editor.error.value, "");
});

test("a missing library entry focuses proxy source with no network check", async (t) => {
  const { draft, editor, field, document, calls, proxy } = await mount(t);
  Object.assign(
    draft,
    proxyFields.editProxyDraft(
      { protocol: "http", host: "fixture.test", port: "80" },
      proxyFields.librarySource("a".repeat(32)),
    ),
  );
  const target = field("proxy-source", 2, 5110);
  await editor.checkProxy();
  assert.equal(document.activeElement, target);
  assert(target.visible());
  assert.equal(proxy.state("proxy-source")["aria-describedby"], "editor-error");
  assert.equal(calls.length, 0);
});

test("a proxy removed during a check returns focus only after controls are enabled", async (t) => {
  const { editor, proxy, field, calls, document } = await mount(
    t,
    "proxy_missing",
  );
  const route = {
    id: "a".repeat(32),
    name: "fixture",
    server: "http://fixture.test:80",
  };
  editor.meta.value.proxies.push(route);
  editor.meta.value.canCheckProxy = true;
  proxy.chooseLibrary(route);
  const target = field("proxy-source", 2, 5110);
  target.matches = () => editor.loading.value;
  await editor.checkProxy();
  assert.deepEqual(calls, ["v1/proxy/check"]);
  assert.equal(editor.meta.value.proxies.length, 0);
  assert.equal(document.activeElement, target);
});

for (const interrupt of ["mask", "clear", "unmount"]) {
  test("a stale error cannot change focus after " + interrupt, async (t) => {
    const { editor, field, document } = await mount(t);
    const current = field("urls", 0, 460);
    current.focus();
    field("width", 4, 7600);
    const done = editor.report("fixture", 4, "width");
    if (interrupt === "mask") editor.masked.value = true;
    else if (interrupt === "clear") editor.clearError();
    else editor.controller.abort();
    await done;
    assert.equal(document.activeElement, current);
    assert.equal(editor.tab.value, 0);
  });
}
