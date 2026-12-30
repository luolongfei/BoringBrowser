// SPDX-License-Identifier: GPL-3.0-only
import test from "node:test";
import assert from "node:assert/strict";
import { computed, reactive } from "vue";
import { browsingPlan, flags } from "./src/batchBrowsing.ts";
import { parseDiskCacheMiB } from "./src/editorNumbers.ts";

const items = [
  { id: "a", revision: "one" },
  { id: "b", revision: "two" },
];
const rows = [
  {
    ...items[0],
    instance: null,
    browsing: { muteAudio: true, blockImages: true, imageLimitKiB: 80 },
  },
  { ...items[1], browsing: { blockMedia: true, blockCamera: true } },
];

test("the drawer reacts to previously absent choices and can return to keep", () => {
  const draft = reactive({ imageLimitKiB: "0" });
  const plan = computed(() => browsingPlan(items, draft));
  assert.equal(plan.value.payload, undefined);
  draft.disableGpu = "on";
  assert.deepEqual(plan.value.payload.browsing, { disableGpu: true });
  draft.blockImages = "on";
  assert.deepEqual(plan.value.preview[0].changed, [
    "disableGpu",
    "blockImages",
  ]);
  draft.imageLimitKiB = "";
  assert.equal(plan.value.payload, undefined);
  draft.blockImages = "keep";
  assert.deepEqual(plan.value.payload.browsing, { disableGpu: true });
  draft.disableGpu = "keep";
  assert.equal(plan.value.payload, undefined);
});

test("preview counts changed profiles and sends only explicit settings and guarded IDs", () => {
  const before = structuredClone(rows);
  const draft = Object.freeze({
    blockMedia: "on",
    muteAudio: "off",
    memorySaver: "keep",
    blockCamera: "off",
    imageLimitKiB: "bad",
    revision: "ignore",
  });
  const plan = browsingPlan(rows, draft);
  assert.deepEqual(plan.preview, [
    { changed: ["blockMedia", "muteAudio"] },
    { changed: [] },
  ]);
  assert.equal(plan.changed, 1);
  assert.equal(plan.stale, false);
  assert.equal(plan.invalidLimit, false);
  assert.deepEqual(plan.payload, {
    items,
    browsing: { blockMedia: true, muteAudio: false },
  });
  assert.deepEqual(rows, before);
});

test("each flag uses the same on and off polarity, including disableGpu", () => {
  for (const key of flags) {
    const enabled = [{ ...items[0], browsing: { [key]: true } }];
    const on = { [key]: "on" };
    const off = { [key]: "off" };
    assert.deepEqual(browsingPlan(items, on).payload.browsing, { [key]: true });
    assert.deepEqual(browsingPlan(enabled, off).payload.browsing, {
      [key]: false,
    });
    assert.equal(browsingPlan(items, off).payload, undefined);
    assert.equal(browsingPlan(enabled, on).payload, undefined);
  }
});

const cached = [
  { ...rows[0], browsing: { ...rows[0].browsing, diskCacheMiB: 64 } },
  rows[1],
];

test("a cache target alone previews differences and keeps unrelated settings private", () => {
  const before = structuredClone(cached);
  for (const raw of ["1", " ６４ ", "2047"]) {
    const value = parseDiskCacheMiB(raw);
    const plan = browsingPlan(cached, {
      diskCacheMiB: "on",
      diskCacheValue: value,
    });
    assert.equal(plan.invalidCache, false);
    assert.deepEqual(plan.payload, {
      items,
      browsing: { diskCacheMiB: value },
    });
    assert.deepEqual(plan.preview, [
      { changed: value === 64 ? [] : ["diskCacheMiB"] },
      { changed: ["diskCacheMiB"] },
    ]);
    assert.equal(plan.changed, value === 64 ? 1 : 2);
  }
  assert.deepEqual(cached, before);
});

test("reset sends zero only for an explicit choice and ignores the custom draft", () => {
  const draft = reactive({ diskCacheValue: 64 });
  const plan = computed(() => browsingPlan(cached, draft));
  assert.equal(plan.value.payload, undefined);
  draft.diskCacheMiB = "off";
  assert.deepEqual(plan.value.payload, {
    items,
    browsing: { diskCacheMiB: 0 },
  });
  assert.deepEqual(plan.value.preview, [
    { changed: ["diskCacheMiB"] },
    { changed: [] },
  ]);
  assert.equal(browsingPlan(items, draft).payload, undefined);
  draft.diskCacheMiB = "keep";
  draft.muteAudio = "on";
  assert.deepEqual(plan.value.payload, {
    items,
    browsing: { muteAudio: true },
  });
  draft.diskCacheMiB = "on";
  assert.deepEqual(plan.value.preview[1].changed, [
    "muteAudio",
    "diskCacheMiB",
  ]);
  assert.equal(plan.value.changed, 1);
  assert.deepEqual(plan.value.payload.browsing, {
    muteAudio: true,
    diskCacheMiB: 64,
  });
});

test("invalid cache input cannot reset a target or apply just the other choices", () => {
  for (const diskCacheValue of [
    undefined,
    null,
    0,
    -1,
    1.5,
    2048,
    NaN,
    Infinity,
    true,
    "64",
  ]) {
    const plan = browsingPlan(cached, {
      diskCacheMiB: "on",
      diskCacheValue,
      blockImages: "off",
    });
    assert.equal(plan.invalidCache, true);
    assert.equal(plan.payload, undefined);
  }
  const inherited = Object.assign(Object.create({ diskCacheValue: 64 }), {
    diskCacheMiB: "on",
  });
  assert.equal(browsingPlan(cached, inherited).invalidCache, true);
  assert.equal(
    browsingPlan(cached, { diskCacheMiB: 0, muteAudio: "on" }).payload,
    undefined,
  );
});

test("a malformed saved target blocks the batch, including unrelated flags", () => {
  for (const diskCacheMiB of [null, -1, 1.5, 2048, true, "64"]) {
    const plan = browsingPlan(
      [cached[0], { ...items[1], browsing: { diskCacheMiB } }],
      { blockImages: "off" },
    );
    assert.equal(plan.stale, true);
    assert.equal(plan.payload, undefined);
  }
  assert.equal(
    browsingPlan([{ ...items[0], browsing: { diskCacheMiB: 0 } }], {
      diskCacheMiB: "off",
    }).payload,
    undefined,
  );
});

test("threshold changes count once and zero explicitly clears a previous limit", () => {
  for (const imageLimitKiB of ["0", "0008", "80", "2097151"]) {
    const plan = browsingPlan(rows, { blockImages: "on", imageLimitKiB });
    assert.deepEqual(plan.payload, {
      items,
      browsing: { blockImages: true, imageLimitKiB: Number(imageLimitKiB) },
    });
    assert.deepEqual(
      plan.preview[0].changed,
      imageLimitKiB === "80" ? [] : ["blockImages"],
    );
    assert.deepEqual(plan.preview[1].changed, ["blockImages"]);
  }
  const unlimited = [{ ...items[0], browsing: { blockImages: true } }];
  assert.equal(
    browsingPlan(unlimited, { blockImages: "on", imageLimitKiB: "0" }).payload,
    undefined,
  );
});

test("off clears via the driver merge and keep leaves the old threshold alone", () => {
  const off = browsingPlan(rows, {
    blockImages: "off",
    imageLimitKiB: "invalid",
  });
  assert.deepEqual(off.payload, { items, browsing: { blockImages: false } });
  assert.deepEqual(off.preview, [
    { changed: ["blockImages"] },
    { changed: [] },
  ]);
  for (const draft of [
    {},
    { imageLimitKiB: "10" },
    { blockImages: "keep", imageLimitKiB: "" },
  ]) {
    const plan = browsingPlan(rows, draft);
    assert.equal(plan.changed, 0);
    assert.equal(plan.invalidLimit, false);
    assert.equal(plan.payload, undefined);
  }
});

test("invalid thresholds prevent the entire batch without partial parsing", () => {
  for (const imageLimitKiB of [
    undefined,
    null,
    1,
    true,
    "",
    " ",
    "\n",
    "1\n",
    " 20",
    "-1",
    "+2",
    "1.0",
    "2e2",
    "0x40",
    "1,000",
    "12px",
    "2097152",
    "9".repeat(320),
  ]) {
    const plan = browsingPlan(rows, {
      muteAudio: "off",
      blockImages: "on",
      imageLimitKiB,
    });
    assert.equal(plan.invalidLimit, true);
    assert.equal(plan.payload, undefined);
  }
});

test("invalid choices and inherited values cannot apply extra settings", () => {
  for (const muteAudio of [null, true, false, 1, "true", ""]) {
    assert.equal(
      browsingPlan(rows, { muteAudio, disableGpu: "on" }).payload,
      undefined,
    );
  }
  const draft = Object.create({ memorySaver: "on", imageLimitKiB: "18" });
  draft.disableGpu = "on";
  assert.deepEqual(browsingPlan(rows, draft).payload.browsing, {
    disableGpu: true,
  });
  draft.blockImages = "on";
  assert.equal(browsingPlan(rows, draft).invalidLimit, true);
});

test("one invalid, busy or duplicate row blocks the whole selection", () => {
  const draft = { muteAudio: "on" };
  const hundred = Array.from({ length: 100 }, (_, i) => ({
    id: String(i),
    revision: "ok",
  }));
  assert.equal(browsingPlan(hundred, draft).payload.items.length, 100);
  for (const selection of [
    [],
    [...hundred, items[0]],
    [items[0], null],
    [items[0], ...Array(1)],
  ]) {
    assert.equal(browsingPlan(selection, draft).payload, undefined);
  }
  for (const invalid of [
    { id: "a" },
    { id: "bad/" },
    { id: "" },
    { id: 1 },
    { revision: "" },
    { revision: " " },
    { revision: undefined },
    { revision: 42 },
    { instance: { state: "stopping" } },
    { browsing: [] },
    { browsing: { muteAudio: "false" } },
    { browsing: { imageLimitKiB: 2 } },
  ]) {
    const plan = browsingPlan([items[0], { ...items[1], ...invalid }], draft);
    assert.equal(plan.stale, true);
    assert.equal(plan.payload, undefined);
  }
});
