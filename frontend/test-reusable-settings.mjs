// SPDX-License-Identifier: GPL-3.0-only
import test from "node:test";
import assert from "node:assert/strict";
import { reusableSettings } from "./src/reusableSettings.ts";
import {
  editProxyDraft,
  validateProxyDraft,
  direct,
} from "./src/proxyFields.ts";

function source() {
  return {
    id: "private-id",
    name: "private-name",
    revision: "private-revision",
    groupId: "qa",
    tags: ["mobile"],
    size: [1280, 720],
    mode: "persistent",
    policy: "auto",
    locale: "en-US",
    timezoneId: "UTC",
    colorScheme: "light",
    reducedMotion: "reduce",
    browsing: {
      muteAudio: true,
      blockClipboardRead: false,
      imageLimitKiB: 32,
      diskCacheMiB: 64,
      future: "private",
    },
    startup: {
      windowSize: [900, 600],
      showHome: true,
      restoreTabs: false,
      waitMs: 0,
      requireNetwork: true,
      clearHistory: true,
      clearCookies: true,
      cache: "all",
      future: "private",
    },
    proxy: { server: "socks5://private.test:9000", authenticated: true },
    platform: "private-site",
    remark: "private-note",
    hasAccount: true,
    account: { username: "private-name" },
    startupCookies: [{ value: "private-cookie" }],
    urls: ["https://private.test/"],
    instance: { size: [800, 600], instanceId: "private-running" },
  };
}

test("reuse carries only reviewed settings, never identifiers, content, routes or cleanup", () => {
  const original = source();
  const seed = reusableSettings(original);
  assert.deepEqual(seed, {
    protocol: "socks5",
    fields: {
      groupId: "qa",
      tags: ["mobile"],
      size: [1280, 720],
      mode: "persistent",
      policy: "auto",
      locale: "en-US",
      timezoneId: "UTC",
      colorScheme: "light",
      reducedMotion: "reduce",
      browsing: {
        muteAudio: true,
        blockClipboardRead: false,
        imageLimitKiB: 32,
        diskCacheMiB: 64,
      },
      startup: {
        windowSize: [900, 600],
        showHome: true,
        restoreTabs: false,
        waitMs: 0,
        requireNetwork: true,
      },
    },
  });
  assert.doesNotMatch(JSON.stringify(seed), /private/);
  seed.fields.size[0] = 1024;
  seed.fields.startup.windowSize[0] = 500;
  seed.fields.tags.length = 0;
  seed.fields.browsing.muteAudio = false;
  assert.deepEqual(original, source());
});
test("proxied presets need a fresh route or an explicit change to direct", () => {
  for (const protocol of ["http", "https", "socks5"]) {
    const seed = reusableSettings({
      ...source(),
      proxy: { server: protocol + "://private.test:80" },
    });
    assert.equal(seed.protocol, protocol);
    assert.equal(
      validateProxyDraft(
        editProxyDraft({ ...direct(), protocol: seed.protocol }),
      ).field,
      "server",
    );
  }
  assert.equal(validateProxyDraft(editProxyDraft(direct())), null);
  assert.equal(
    reusableSettings({ ...source(), proxy: null }).protocol,
    "direct",
  );
});
test("older profiles keep defaults and ignore unrelated settings", () => {
  const opts = reusableSettings({
    groupId: "default",
    mode: "temporary",
    policy: "fixed",
    size: [960, 600],
    proxy: null,
  });
  assert.deepEqual(opts.fields.browsing, {});
  assert.deepEqual(opts.fields.startup, {});
  assert.deepEqual(opts.fields.tags, []);
  assert.equal(opts.fields.colorScheme, "system");
});

test("a one-off route also requires an explicit new connection choice", () => {
  const seed = reusableSettings({
    ...source(),
    proxy: null,
    instance: { proxyServer: "https://private-override.test:8080" },
  });
  assert.equal(seed.protocol, "https");
  assert.doesNotMatch(JSON.stringify(seed), /private/);
});
