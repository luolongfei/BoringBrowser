// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import test from "node:test";
import {
  parseDimension,
  parseDiskCacheMiB,
  parseWaitSeconds,
  parseWindowDimension,
} from "./src/editorNumbers.ts";

test("waits accept milliseconds without rounding user input", () => {
  for (const [text, ms] of [
    ["0", 0],
    [".001", 1],
    ["0.01", 10],
    ["1.001", 1001],
    [" ０３．１２５ ", 3125],
    ["3599.999", 3599999],
    ["3600.000", 3600000],
  ])
    assert.equal(Math.round(parseWaitSeconds(text) * 1000), ms);
  for (const text of ["1,5", "1.", "0.0001", "3.1250", "3600.001", "3601"])
    assert(Number.isNaN(parseWaitSeconds(text)), text);
});

test("dimensions require in-range whole pixels", () => {
  assert.equal(parseDimension("320"), 320);
  assert.equal(parseDimension(" １２８０ "), 1280);
  assert.equal(parseDimension("4096"), 4096);
  for (const text of ["319", "4097", "1280.6", "320.0", "３２０．５", "1,280"])
    assert(Number.isNaN(parseDimension(text)), text);
});

test("invalid drafts never become zero or silently merge digits", () => {
  for (const text of [
    "",
    "  ",
    "-320",
    "+320",
    "－３２０",
    "3 20",
    "3,20",
    "3\n20",
    "3e2",
    "0x140",
    "320px",
    "NaN",
    "Infinity",
    "九百",
  ])
    for (const parse of [parseWaitSeconds, parseDimension])
      assert(Number.isNaN(parse(text)), text);
});

test("window dimensions use outer bounds independent of the viewport", () => {
  assert.equal(parseWindowDimension("５００", 0), 500);
  assert.equal(parseWindowDimension("200", 1), 200);
  assert.equal(parseWindowDimension("8192", 0), 8192);
  assert(Number.isNaN(parseWindowDimension("499", 0)));
  assert(Number.isNaN(parseWindowDimension("199", 1)));
  for (const v of ["8193", "1,024", "500.4", "７ ５０", "", "Infinity"])
    for (const i of [0, 1]) assert(Number.isNaN(parseWindowDimension(v, i)));
});

test("disk cache hints are whole MiB within Chromium's signed byte range", () => {
  for (const [raw, n] of [
    ["1", 1],
    [" ０６４ ", 64],
    ["2047", 2047],
  ])
    assert.equal(parseDiskCacheMiB(raw), n);
  for (const raw of [
    "",
    " ",
    "0",
    "-1",
    "2048",
    "１２．５",
    "2,000",
    "1e2",
    "0x64",
    "3 4",
    "32MiB",
  ])
    assert.equal(parseDiskCacheMiB(raw), undefined, raw);
});
