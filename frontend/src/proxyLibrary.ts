// SPDX-License-Identifier: GPL-3.0-only
import type { NamedProxy } from "./api";
import type { proxySelection } from "./proxyFields";

export type LibraryChange = {
  kind: "rename" | "replace";
  item: NamedProxy;
};

type Source =
  | ReturnType<typeof proxySelection>
  | {
      profileId: string;
      revision?: string;
    };

// A missing replacement source must never degrade into a rename.
export function libraryWrite(
  change: LibraryChange | undefined,
  input: string,
  source?: Source,
) {
  const name = change?.kind === "replace" ? change.item.name : input.trim();
  if (!name || [...name].length > 80) return;
  if (change?.kind === "rename") {
    if (name === change.item.name) return;
    return { id: change.item.id, name };
  }
  if (!source || "proxyId" in source) return;
  const target = change ? { id: change.item.id, name } : { name };
  if ("profileId" in source) {
    const { profileId, revision } = source;
    if (!profileId || !revision || "proxy" in source) return;
    return { ...target, profileId, revision };
  }
  if (!source.proxy?.server) return;
  return { ...target, proxy: source.proxy };
}

export function recordIndex(records: NamedProxy[], item: NamedProxy) {
  return records.findIndex(
    (r) =>
      r.id === item.id &&
      r.name === item.name &&
      r.server === item.server &&
      r.authenticated === item.authenticated,
  );
}

// Never append on a stale response or transfer a draft to a different route.
export function applyLibraryChange(
  records: NamedProxy[],
  change: LibraryChange,
  updated: NamedProxy,
  selectedId: string,
) {
  const index = recordIndex(records, change.item);
  const { id, name, server, authenticated } = updated;
  if (
    index < 0 ||
    typeof id !== "string" ||
    !/^[a-f0-9]{32}$/.test(id) ||
    records.some((r) => r.id === id) ||
    typeof authenticated !== "boolean" ||
    typeof name !== "string" ||
    !name ||
    typeof server !== "string" ||
    !server
  )
    return;
  if (change.kind === "rename") {
    if (
      server !== change.item.server ||
      authenticated !== change.item.authenticated
    )
      return;
  } else if (name !== change.item.name || selectedId === change.item.id) return;
  const next = records.slice();
  const entry = { id, name, server, authenticated };
  next[index] = entry;
  return {
    records: next,
    migrate: selectedId === change.item.id ? entry : undefined,
  };
}
