// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import test from "node:test";
import { previewUrlPaste, startUrls } from "./src/startUrls.ts";

const one = "https://a.test/path,a?tag=red,blue#one";
const two = "http://b.test/next";
const csv = one + "," + two;

test("saved URLs keep commas, even before a nested URL", () => {
  const saved = [one, csv, two, two];
  assert.deepEqual(startUrls(saved.join("\n")), saved);
  for (const value of [
    one,
    two,
    one + "\n" + two,
    "https://a.test/path%2Chttps://b.test/",
  ])
    assert.equal(previewUrlPaste("", 0, 0, value), undefined);
});

test("only pasted comma delimiters offer a split and the original stays selectable", () => {
  for (const separator of [",", ", ", ",\r\n"]) {
    const raw = one + separator + two;
    const result = previewUrlPaste("", 0, 0, raw);
    assert.deepEqual(result.urls, [one, two]);
    assert.equal(result.split.text, one + "\n" + two);
    assert.equal(result.original.text, raw.replace("\r\n", "\n"));
  }
  const nested = "https://a.test/?return=one," + two;
  assert.equal(previewUrlPaste("", 0, 0, nested).original.text, nested);
});

test("the preview counts the existing draft and preserves adjacent URLs and selection boundaries", () => {
  const old = csv + "\n" + two;
  const before = previewUrlPaste(old, 0, 0, csv);
  assert.deepEqual(before.urls, [one, two, csv, two]);
  assert.equal(before.split.text.slice(before.split.caret), old);
  const after = previewUrlPaste(old, old.length, old.length, csv);
  assert.deepEqual(after.urls, [csv, two, one, two]);
  assert.equal(after.split.caret, after.split.text.length);
  const selected = previewUrlPaste(old, csv.length + 1, old.length, csv);
  assert.deepEqual(selected.urls, [csv, one, two]);
  assert.equal(selected.original.text, csv + "\n" + csv);
});

test("the 12-URL limit applies separately to both choices, with no truncation", () => {
  const draft = Array(11).fill(two).join("\n") + "\n";
  const add = previewUrlPaste(draft, draft.length, draft.length, csv);
  assert.equal(add.tooMany, true);
  assert.equal(add.originalTooLong, false);
  assert.equal(add.original.text, draft + csv);
  const replace = previewUrlPaste(draft, 0, two.length, csv);
  assert.equal(replace.tooMany, false);
  assert.equal(replace.urls.length, 12);
  const over = previewUrlPaste(
    draft,
    draft.length,
    draft.length,
    csv + "\n" + one,
  );
  assert.equal(over.tooMany, true);
  assert.equal(over.originalTooLong, true);
});
