// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import test from "node:test";
import {
  editStartUrl,
  maxStartUrls,
  pasteUrlLines,
  previewUrlPaste,
  startUrlRange,
  startUrls,
  uniqueStartUrls,
} from "./src/startUrls.ts";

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

test("bulk paste at a line edge separates adjacent URLs without damaging the surrounding draft", () => {
  const raw = " \r\n" + one + "\r\n" + two + "\n";
  const first = pasteUrlLines(csv, 0, 0, raw);
  assert.deepEqual(startUrls(first.text), [one, two, csv]);
  assert.equal(first.text.slice(first.caret), csv);
  const last = pasteUrlLines(csv, csv.length, csv.length, raw);
  assert.deepEqual(startUrls(last.text), [csv, one, two]);
  assert.equal(last.caret, last.text.length);
  const before = one + "\n" + two;
  const replaceBreak = pasteUrlLines(before, one.length, one.length + 1, raw);
  assert.deepEqual(startUrls(replaceBreak.text), [one, one, two, two]);
  assert.equal(replaceBreak.text.slice(replaceBreak.caret), two);
  assert.equal(pasteUrlLines(one, 1, 2, raw), undefined);
  assert.equal(pasteUrlLines(one, 0, one.length, raw), undefined);
  assert.equal(pasteUrlLines(one, one.length, one.length, two), undefined);
  assert.equal(pasteUrlLines(one, 0, 0, "line\n" + two), undefined);
});

test("deduplication is explicit and retains the first exact match including query and fragment", () => {
  const unique = [one, csv, two, one + "2", two + "?q=1", two + "?q=2"];
  const saved = Object.freeze([one, csv, one, two, ...unique, two]);
  assert.deepEqual(uniqueStartUrls(saved), unique);
  assert.deepEqual(startUrls(saved.join("\n")), saved);
  assert.deepEqual(uniqueStartUrls([]), []);
});

test("moving or removing a row preserves intentional duplicates, commas and keyboard focus", () => {
  const saved = Object.freeze([csv, two, one, two]);
  const up = editStartUrl(saved, 2, "up");
  assert.deepEqual(up, { text: [csv, one, two, two].join("\n"), focus: 1 });
  const down = editStartUrl(startUrls(up.text), up.focus, "down");
  assert.deepEqual(down, { text: saved.join("\n"), focus: 2 });
  assert.deepEqual(editStartUrl(saved, 1, "remove"), {
    text: [csv, one, two].join("\n"),
    focus: 1,
  });
  assert.deepEqual(editStartUrl(saved, 3, "remove"), {
    text: [csv, two, one].join("\n"),
    focus: 2,
  });
  assert.deepEqual(editStartUrl([one], 0, "remove"), { text: "", focus: -1 });
  assert.equal(editStartUrl(saved, 0, "up"), undefined);
  assert.equal(editStartUrl(saved, saved.length - 1, "down"), undefined);
  for (const index of [-1, 0.5, NaN, saved.length]) {
    assert.equal(editStartUrl(saved, index, "remove"), undefined);
  }
});

test("text selection uses the original offsets even for repeated URLs and non-BMP characters", () => {
  const prefix = " \t" + one + "\n\nhttps://one.test/🌙\t";
  const text = prefix + one + "\n";
  assert.deepEqual(startUrlRange(text, 2), {
    start: prefix.length,
    end: prefix.length + one.length,
  });
  assert.equal(startUrlRange(text, 3), undefined);
  assert.equal(startUrlRange(text, -1), undefined);
  assert.equal(startUrlRange("", 0), undefined);
});

test("overflow stays intact so the editor can select just the excess or remove duplicates", () => {
  const saved = Array.from({ length: maxStartUrls }, (_, i) => two + "/" + i);
  const text = saved.join("\n");
  const pasted = pasteUrlLines(
    text,
    text.length,
    text.length,
    saved[0] + "\r\n" + saved[1],
  );
  assert.equal(startUrls(pasted.text).length, 14);
  assert.deepEqual(uniqueStartUrls(startUrls(pasted.text)), saved);
  const range = startUrlRange(pasted.text, maxStartUrls);
  assert.deepEqual(
    startUrls(pasted.text.slice(range.start)),
    saved.slice(0, 2),
  );
  assert.deepEqual(startUrls(pasted.text.slice(0, range.start)), saved);
});
