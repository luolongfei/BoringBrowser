// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  direct,
  editProxyDraft,
  formatProxyServer,
  librarySource,
  selectedProxyId,
  proxySelection,
  newProxyDraft,
  parseProxyPaste,
  parseProxyServer,
  replaceProxy,
  validateProxy,
  validateProxyDraft,
} from "./src/proxyFields.ts";

const address = { protocol: "http", host: "proxy.example.test", port: "80" };
const anonymous = { user: "", pass: "" };

test("remounting after a privacy mask retains incomplete fields and blocks direct fallback", () => {
  const initial = newProxyDraft("https://proxy.example.test:443");
  assert.equal(initial.keep, true);
  assert.equal(validateProxyDraft(initial), null);
  for (const pending of [
    { protocol: "https", host: "", port: "" },
    { protocol: "socks5", host: "", port: "1080" },
    { protocol: "http", host: " ", port: "80" },
    { ...address, port: "" },
    { ...address, port: "65536" },
  ]) {
    const draft = structuredClone({ ...initial, ...editProxyDraft(pending) });
    assert.equal(draft.keep, false);
    assert.equal(draft.server, "");
    assert.deepEqual(draft.proxyFields.address, pending);
    assert.ok(validateProxyDraft(draft));
  }
  for (const bad of [
    "",
    " ",
    "https://missing-port.test",
    "https://fixture:sample@proxy.example.test:443",
  ]) {
    const invalid = newProxyDraft(bad);
    assert.ok(validateProxyDraft(invalid));
    assert.equal(JSON.stringify(invalid).includes("sample"), false);
  }
  assert.ok(validateProxyDraft({ ...initial, server: "" }));
  assert.ok(
    validateProxyDraft({ ...initial, pass: "sample", user: "fixture" }),
  );
  assert.ok(
    validateProxyDraft({ ...initial, server: "http://different.test:80" }),
  );
  assert.equal(validateProxyDraft(newProxyDraft()), null);
});

test("copying a profile copies an address, clearing is explicit and restoring keeps credentials on the server", () => {
  const server = "HTTPS://proxy.example.test:443/";
  const initial = newProxyDraft(server);
  const draft = { ...initial, keep: false, user: "fixture", pass: "sample" };
  Object.assign(draft, editProxyDraft(address, "source"));
  assert.equal(draft.proxyFields.source, "source");
  assert.equal(draft.user, "");
  assert.equal(draft.pass, "");
  assert.equal(draft.keep, false);
  assert.equal(validateProxyDraft(draft), null);
  draft.proxyFields.badPaste = true;
  assert.ok(validateProxyDraft(structuredClone(draft)));
  Object.assign(draft, editProxyDraft(direct()));
  assert.equal(draft.server, "");
  assert.equal(draft.keep, false);
  assert.equal(validateProxyDraft(draft), null);
  Object.assign(draft, newProxyDraft(server));
  assert.deepEqual(draft, initial);
  assert.equal(validateProxyDraft(draft), null);
});

test("saved proxy addresses round-trip explicit default ports and IPv6", () => {
  for (const server of [
    "http://proxy.example.test:80",
    "https://proxy.example.test:443",
    "socks5://192.0.2.15:1080",
    "socks5://[2001:db8::3]:65535",
    "http://proxy:1",
  ]) {
    assert.equal(formatProxyServer(parseProxyServer(server)), server);
  }
  assert.deepEqual(parseProxyServer("HTTP://proxy.example.test:80/"), address);
  assert.equal(
    formatProxyServer({ ...address, host: "2001:db8::1" }),
    "http://[2001:db8::1]:80",
  );
});

test("reject missing ports, credentials in saved URLs and non-address components", () => {
  for (const server of [
    "",
    "http://proxy",
    "https://proxy:",
    "socks4://proxy:1080",
    "http://:80",
    "http://fixture:example@proxy:80",
    "http://proxy:80?query",
    "http://proxy:80#fragment",
    "http://proxy:80/path",
    "http://foo bar:80",
    "http://proxy\\path:80",
    "http://[bad::g]:80",
    "http://2001:db8::3:80",
    "http://[2001:db8::1]extra:80",
    "http://proxy:80\n",
    "http://" + "a".repeat(1024) + ":80",
  ])
    assert.equal(parseProxyServer(server), null);
});

test("replacing or removing an address drops the old credentials", () => {
  const draft = {
    server: "http://other.test:80",
    user: "fixture",
    pass: "sample",
    keep: true,
  };
  Object.assign(draft, replaceProxy(address));
  assert.deepEqual(draft, {
    server: "http://proxy.example.test:80",
    ...anonymous,
    keep: false,
  });
  Object.assign(draft, replaceProxy(direct()));
  assert.deepEqual(draft, { server: "", ...anonymous, keep: false });
  assert.equal(validateProxy(direct(), draft), null);
  assert.equal(
    validateProxy(direct(), { user: "fixture", pass: "sample" }).field,
    "server",
  );
});

test("paste uses the selected protocol when omitted and separates credentials", () => {
  assert.deepEqual(parseProxyPaste(" proxy.example.test:80 ").address, address);
  assert.equal(
    parseProxyPaste("[2001:db8::2]:1080", "socks5").draft.server,
    "socks5://[2001:db8::2]:1080",
  );
  const result = parseProxyPaste(
    "https://fixture%40test:p%3A%2F%40@proxy.example.test:443/",
    "socks5",
  );
  assert.deepEqual(result.draft, {
    server: "https://proxy.example.test:443",
    user: "fixture@test",
    pass: "p:/@",
    keep: false,
  });
  assert.equal(formatProxyServer(result.address), result.draft.server);
  const fourPart = parseProxyPaste(
    "[2001:db8::4]:1080:fixture:sample",
    "socks5",
  );
  assert.deepEqual(fourPart.draft, {
    server: "socks5://[2001:db8::4]:1080",
    user: "fixture",
    pass: "sample",
    keep: false,
  });
  for (const text of [
    "ftp://proxy:21",
    "2001:1:2:3",
    "proxy:80\nproxy:81",
    "user@proxy:80",
    "http://user:@proxy:80",
    "http://user:pass@@proxy:80",
    "proxy:80:fixture:sample@other.test:443",
    "http://user:%XX@proxy:80",
    "user:pass%00@proxy:80",
    "user:pass%0A@proxy:80",
    "proxy:80/path",
  ])
    assert.equal(parseProxyPaste(text), null);
});

test("validation targets the first error and enforces UTF-8 byte limits", () => {
  for (const host of [
    "",
    "bad name",
    "proxy:1234",
    "invalid@proxy",
    "[2001:db8::1]:80",
    "https://host",
  ]) {
    const invalid = { ...address, host, port: "" };
    assert.equal(validateProxy(invalid, anonymous).field, "server");
    assert.equal(formatProxyServer(invalid), "");
  }
  for (const port of ["", "0", "-1", "3.1", "1e3", "65536", " 443"]) {
    assert.equal(
      validateProxy({ ...address, port }, anonymous).field,
      "proxy-port",
    );
  }
  const issue = (user, pass) => validateProxy(address, { user, pass })?.field;
  assert.equal(issue("fixture", ""), "pass");
  assert.equal(issue("", "sample"), "user");
  assert.equal(issue("a".repeat(255), "字".repeat(85)), undefined);
  assert.equal(issue("a".repeat(256), "sample"), "user");
  assert.equal(issue("fixture", "字".repeat(86)), "pass");
});

test("named proxies reference the library without sending credentials", () => {
  const id = "a".repeat(32);
  const draft = editProxyDraft(address, librarySource(id));
  assert.equal(selectedProxyId(draft), id);
  assert.equal(validateProxyDraft(draft), null);
  assert.deepEqual(proxySelection(draft), { proxyId: id });
  assert.ok(validateProxyDraft({ ...draft, user: "test", pass: "test" }));
  assert.ok(
    validateProxyDraft(editProxyDraft(address, librarySource("invalid"))),
  );
  const copy = editProxyDraft(address, "profile");
  assert.deepEqual(proxySelection(copy), {
    proxy: {
      server: "http://proxy.example.test:80",
      username: "",
      password: "",
    },
  });
  assert.deepEqual(proxySelection(newProxyDraft()), { proxy: null });
});
