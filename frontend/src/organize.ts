// SPDX-License-Identifier: GPL-3.0-only
import type { Env } from "./api";

export const remarkLimit = 4096;
export type RemarkMode = "keep" | "replace" | "clear";
export interface Changes {
  groupId?: string;
  addTagIds: string[];
  removeTagIds: string[];
  remarkMode?: RemarkMode;
  remark?: string;
}

type Row = Pick<Env, "id" | "groupId" | "tags" | "revision" | "instance"> &
  Partial<Pick<Env, "remark">>;

// Additions apply after removals. Keep the original order and any imported
// labels, even if an older profile already exceeds the editor's tag limit.
export function organizationPlan(rows: Row[], changes: Changes) {
  const { groupId, addTagIds, removeTagIds, remarkMode = "keep" } = changes;
  let remark: string | undefined;
  let remarkError: "blank" | "invalid" | "long" | undefined;
  let remarkLength = 0;
  if (remarkMode === "clear") remark = "";
  if (remarkMode === "replace") {
    const replacement = changes.remark ?? "";
    // Match the driver's Unicode code point count, including astral characters.
    for (const _ of replacement) remarkLength++;
    if (remarkLength > remarkLimit) remarkError = "long";
    else if (/[\ud800-\udfff]/u.test(replacement)) remarkError = "invalid";
    else if (!/[^\s\u001c-\u001f\u0085]/u.test(replacement))
      remarkError = "blank";
    else remark = replacement;
  }
  const remove = new Set(removeTagIds);
  const add = [...new Set(addTagIds)];
  const overlapping = add.some((id) => remove.has(id));
  const preview = rows.map(
    ({ groupId: original, tags = [], remark: current = "" }) => {
      const moved = !!groupId && original !== groupId;
      const remarkAction =
        remark === undefined || remark === current ? "keep" : remarkMode;
      const kept = tags.filter((tag) => !remove.has(tag));
      const added = add.filter((tag) => !tags.includes(tag));
      const removed = tags.filter((tag) => remove.has(tag));
      const count = kept.length + added.length;
      return {
        moved,
        kept,
        added,
        removed,
        count,
        remarkAction,
        overflow: added.length > 0 && count > 3,
        changed:
          moved ||
          added.length > 0 ||
          removed.length > 0 ||
          remarkAction !== "keep",
      };
    },
  );
  const changed = preview.filter((row) => row.changed).length;
  const invalid = preview.findIndex((row) => row.overflow);
  const stale = rows.some((row) => !row.revision || row.instance);
  const payload =
    changed && !stale && !overlapping && invalid < 0 && !remarkError
      ? {
          items: rows.map(({ id, revision }) => ({ id, revision })),
          ...(groupId ? { groupId } : {}),
          ...(add.length ? { addTagIds: add } : {}),
          ...(remove.size ? { removeTagIds: [...remove] } : {}),
          ...(remark !== undefined ? { remark } : {}),
        }
      : undefined;
  return {
    preview,
    changed,
    invalid,
    stale,
    payload,
    remarkLength,
    remarkError,
  };
}
