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
