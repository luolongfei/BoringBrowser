// SPDX-License-Identifier: GPL-3.0-only
import test from "node:test";
import assert from "node:assert/strict";
import { organizationPlan } from "./src/organize.ts";

const initial = { addTagIds: [], removeTagIds: [] };
const profiles = [
  {
    id: "a",
    revision: "one",
    groupId: "a",
    name: "One",
    tags: ["t1", "t2", "t3"],
    urls: ["https://example.test"],
  },
  { id: "b", revision: "two", groupId: "b", tags: ["t2"] },
];
const items = [
  { id: "a", revision: "one" },
  { id: "b", revision: "two" },
];

test("moving one profile still guards every selected revision and sends no extra fields", () => {
  const { preview, changed, payload } = organizationPlan(profiles, {
    ...initial,
    groupId: "b",
  });
  assert.equal(changed, 1);
  assert.equal(preview[0].moved, true);
  assert.equal(preview[1].changed, false);
  assert.deepEqual(payload, { items, groupId: "b" });
});

test("removing a tag opens a slot in the same operation, keeping each profile's order", () => {
  const before = structuredClone(profiles);
  const edits = { addTagIds: ["t4"], removeTagIds: ["t2"] };
  const { preview, changed, invalid, payload } = organizationPlan(
    profiles,
    edits,
  );
  assert.deepEqual(preview[0].kept, ["t1", "t3"]);
  assert.deepEqual(preview[0].added, ["t4"]);
  assert.deepEqual(preview[0].removed, ["t2"]);
  assert.equal(preview[0].count, 3);
  assert.equal(preview[1].count, 1);
  assert.equal(changed, 2);
  assert.equal(invalid, -1);
  assert.deepEqual(payload, { items, ...edits });
  assert.deepEqual(profiles, before);
});

test("a single excess tag blocks the whole batch, including a valid group change", () => {
  const result = organizationPlan(profiles.toReversed(), {
    ...initial,
    groupId: "b",
    addTagIds: ["t4"],
  });
  assert.equal(result.invalid, 1);
  assert.equal(result.preview[1].count, 4);
  assert.equal(result.payload, undefined);
});

test("legacy tag lists allow moves, removals, and existing labels without data loss", () => {
  const tags = ["legacy", "t1", "t1", "t2", "t3"];
  const rows = [{ ...profiles[0], tags }];
  const moved = organizationPlan(rows, {
    ...initial,
    groupId: "b",
    addTagIds: ["t3"],
  });
  assert.deepEqual(moved.preview[0].kept, tags);
  assert.ok(moved.payload);
  const reduced = organizationPlan(rows, { ...initial, removeTagIds: ["t3"] });
  assert.equal(reduced.preview[0].count, 4);
  assert.ok(reduced.payload);
  assert.equal(
    organizationPlan(rows, { ...initial, addTagIds: ["t4"] }).invalid,
    0,
  );
});

test("no changes or conflicting tags never generate a request", () => {
  for (const options of [
    initial,
    { ...initial, addTagIds: ["t2"] },
    { ...initial, removeTagIds: ["unused"] },
    { addTagIds: ["t1"], removeTagIds: ["t1"] },
  ])
    assert.equal(organizationPlan(profiles, options).payload, undefined);
});

test("one unversioned or active environment disables the operation", () => {
  for (const delta of [
    { revision: undefined },
    { instance: { state: "starting" } },
  ]) {
    const plan = organizationPlan([profiles[0], { ...profiles[1], ...delta }], {
      ...initial,
      groupId: "new",
    });
    assert.equal(plan.stale, true);
    assert.equal(plan.payload, undefined);
  }
});

const annotated = [
  { ...profiles[0], remark: "Existing note" },
  profiles[1], // Imported profiles may have no remark field.
];

test("keeping notes omits the field even after entering a replacement", () => {
  for (const remarkMode of [undefined, "keep"]) {
    const plan = organizationPlan(annotated, {
      ...initial,
      groupId: "b",
      remarkMode,
      remark: "Discarded replacement",
    });
    assert.deepEqual(plan.payload, { items, groupId: "b" });
    assert.deepEqual(
      plan.preview.map((row) => row.remarkAction),
      ["keep", "keep"],
    );
  }
});

test("replacement previews expose only the action and count each changed profile once", () => {
  const remark = "  New note\n第二行  ";
  const rows = [annotated[0], { ...profiles[1], remark }];
  const plan = organizationPlan(rows, {
    ...initial,
    groupId: "b",
    removeTagIds: ["t1"],
    remarkMode: "replace",
    remark,
  });
  assert.equal(plan.changed, 1);
  assert.deepEqual(plan.payload, {
    items,
    groupId: "b",
    removeTagIds: ["t1"],
    remark,
  });
  assert.deepEqual(
    plan.preview.map((row) => row.remarkAction),
    ["replace", "keep"],
  );
  assert.doesNotMatch(JSON.stringify(plan.preview), /Existing note|New note/);
  assert.equal(rows[0].remark, "Existing note");
  assert.equal(
    organizationPlan(rows.slice(1), {
      ...initial,
      remarkMode: "replace",
      remark,
    }).payload,
    undefined,
  );
});

test("only an explicit clear sends an empty string and skips empty or absent notes", () => {
  const clear = { ...initial, remarkMode: "clear", remark: "Unused draft" };
  const plan = organizationPlan(annotated, clear);
  assert.equal(plan.changed, 1);
  assert.deepEqual(plan.payload, { items, remark: "" });
  assert.deepEqual(
    plan.preview.map((row) => row.remarkAction),
    ["clear", "keep"],
  );
  assert.equal(
    organizationPlan([{ ...profiles[0], remark: "" }, profiles[1]], clear)
      .payload,
    undefined,
  );
});

test("blank or malformed replacement blocks the whole batch without clearing notes", () => {
  for (const remark of [
    undefined,
    "",
    " \n\t\u3000",
    "\u0085",
    "\u001c",
    "\ud800",
    "\udfff",
  ]) {
    const result = organizationPlan(annotated, {
      ...initial,
      groupId: "b",
      remarkMode: "replace",
      remark,
    });
    assert.ok(result.remarkError);
    assert.equal(result.payload, undefined);
    assert.ok(result.preview.every((row) => row.remarkAction === "keep"));
  }
});

test("4096 Unicode code points fit, one more blocks without truncating", () => {
  const remark = "😀".repeat(4096);
  const draft = { ...initial, remarkMode: "replace", remark };
  const plan = organizationPlan(annotated, draft);
  assert.equal(plan.remarkLength, 4096);
  assert.equal(plan.changed, 2);
  assert.deepEqual(plan.payload, { items, remark });
  const overflow = organizationPlan(annotated, {
    ...draft,
    remark: remark + "界",
  });
  assert.equal(overflow.remarkLength, 4097);
  assert.equal(overflow.remarkError, "long");
  assert.equal(overflow.payload, undefined);
});

test("remark changes never bypass revision, activity or tag guards", () => {
  const draft = { ...initial, remarkMode: "clear" };
  for (const delta of [
    { revision: undefined },
    { instance: { state: "starting" } },
  ]) {
    assert.equal(
      organizationPlan([annotated[0], { ...profiles[1], ...delta }], draft)
        .payload,
      undefined,
    );
  }
  assert.equal(
    organizationPlan(annotated, { ...draft, addTagIds: ["t4"] }).payload,
    undefined,
  );
});
