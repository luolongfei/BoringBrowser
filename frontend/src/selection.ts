// SPDX-License-Identifier: GPL-3.0-only
import type { Env } from "./api";

export const batchLimit = 100;
export type Selection = Map<string, string>;

export function selectable(row: Env) {
  return !row.instance && !!row.revision;
}

// Select all applies only to the current page. A full page never silently
// degenerates into a partial selection when a previous page used the budget.
export function pageState(visible: Env[], picked: Selection) {
  const eligible = visible.filter(selectable);
  const n = eligible.filter((row) => picked.has(row.id)).length;
  const all = eligible.length > 0 && eligible.length === n;
  return {
    eligible,
    all,
    elsewhere: picked.size - n,
    indeterminate: n > 0 && !all,
    disabled:
      !eligible.length ||
      (!all && picked.size + eligible.length - n > batchLimit),
  };
}

export function changeSelection(picked: Selection, rows: Env[], add: boolean) {
  if (add && rows.some((row) => !selectable(row))) return picked;
  const next = new Map(picked);
  for (const row of rows) {
    if (add) next.set(row.id, row.revision!);
    else next.delete(row.id);
  }
  return next.size <= batchLimit ? next : picked;
}

export function resolveSelection(rows: Env[], picked: Selection) {
  if (!picked.size) return [];
  const current = rows.filter(
    (row) => selectable(row) && picked.get(row.id) === row.revision,
  );
  return current.length === picked.size ? current : [];
}
