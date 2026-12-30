// SPDX-License-Identifier: GPL-3.0-only
import type { Env } from "./api";

export interface Changes {
  groupId?: string;
  addTagIds: string[];
  removeTagIds: string[];
}

// Additions apply after removals. Keep the original order and any imported
// labels, even if an older profile already exceeds the editor's tag limit.
export function organizationPlan(
  rows: Pick<Env, "id" | "groupId" | "tags" | "revision" | "instance">[],
  changes: Changes,
) {
  const { groupId, addTagIds, removeTagIds } = changes;
  const remove = new Set(removeTagIds);
  const add = [...new Set(addTagIds)];
  const overlapping = add.some((id) => remove.has(id));
  const preview = rows.map(({ groupId: original, tags = [] }) => {
    const moved = !!groupId && original !== groupId;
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
      overflow: added.length > 0 && count > 3,
      changed: moved || added.length > 0 || removed.length > 0,
    };
  });
  const changed = preview.filter((row) => row.changed).length;
  const invalid = preview.findIndex((row) => row.overflow);
  const stale = rows.some((row) => !row.revision || row.instance);
  const payload =
    changed && !stale && !overlapping && invalid < 0
      ? {
          items: rows.map(({ id, revision }) => ({ id, revision })),
          ...(groupId ? { groupId } : {}),
          ...(add.length ? { addTagIds: add } : {}),
          ...(remove.size ? { removeTagIds: [...remove] } : {}),
        }
      : undefined;
  return { preview, changed, invalid, stale, payload };
}
