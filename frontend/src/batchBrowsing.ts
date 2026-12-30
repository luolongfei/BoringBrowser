// SPDX-License-Identifier: GPL-3.0-only
import type { Browsing, Env } from "./api";

export const flags = [
  "blockMedia",
  "limitAutoplay",
  "muteAudio",
  "blockNotifications",
  "memorySaver",
  "blockTranslation",
  "blockPasswordPrompt",
  "disableGpu",
] as const;
export type Flag = (typeof flags)[number];
export type Choice = "keep" | "on" | "off";
export type Setting = Flag | "blockImages" | "diskCacheMiB";
export type BatchDraft = Partial<Record<Setting, Choice>> & {
  imageLimitKiB?: string;
  diskCacheValue?: number;
};

const switches = [...flags, "blockImages"] as const;
const fields = [...switches, "diskCacheMiB"] as const;
const maxImageKiB = 2_097_151;

function validCache(size: unknown): size is number {
  return (
    typeof size === "number" &&
    Number.isInteger(size) &&
    size >= 1 &&
    size <= 2047
  );
}

function validSettings(saved: Browsing | undefined) {
  if (saved === undefined) return true;
  if (!saved || typeof saved !== "object" || Array.isArray(saved)) return false;
  const size = saved.imageLimitKiB;
  return (
    switches.every(
      (key) => saved[key] === undefined || typeof saved[key] === "boolean",
    ) &&
    (saved.diskCacheMiB === undefined ||
      saved.diskCacheMiB === 0 ||
      validCache(saved.diskCacheMiB)) &&
    (size === undefined ||
      size === 0 ||
      (saved.blockImages === true &&
        Number.isInteger(size) &&
        size > 0 &&
        size <= maxImageKiB))
  );
}

export function browsingPlan(
  rows: readonly Pick<Env, "id" | "revision" | "instance" | "browsing">[],
  draft: BatchDraft,
) {
  const browsing: Browsing = {};
  const selected: Setting[] = [];
  let invalidChoice = false;
  let invalidLimit = false;
  let invalidCache = false;
  for (const key of fields) {
    const choice = draft[key];
    if (choice === undefined || choice === "keep" || !Object.hasOwn(draft, key))
      continue;
    if (choice !== "on" && choice !== "off") {
      invalidChoice = true;
      continue;
    }
    if (key === "diskCacheMiB") {
      // Only the explicit reset choice may send zero, even after a bad draft.
      const value = draft.diskCacheValue;
      if (choice === "off") browsing.diskCacheMiB = 0;
      else if (validCache(value) && Object.hasOwn(draft, "diskCacheValue"))
        browsing.diskCacheMiB = value;
      else {
        invalidCache = true;
        continue;
      }
      selected.push(key);
      continue;
    }
    if (key === "blockImages" && choice === "on") {
      const raw = draft.imageLimitKiB;
      if (
        typeof raw !== "string" ||
        !Object.hasOwn(draft, "imageLimitKiB") ||
        !/^\d+$/.test(raw) ||
        Number(raw) > maxImageKiB
      ) {
        invalidLimit = true;
        continue;
      }
      // Explicit zero resets a saved threshold. Turning blocking off clears it
      // in the driver's merge_browsing without a separate size override.
      browsing.imageLimitKiB = Number(raw);
    }
    browsing[key] = choice === "on";
    selected.push(key);
  }

  let stale = rows.length === 0 || rows.length > 100;
  const seen = new Set<string>();
  const items: { id: string; revision: string }[] = [];
  const preview = Array.from(rows, (row) => {
    const { id, revision, browsing: saved, instance } = row ?? {};
    if (
      typeof id !== "string" ||
      !/^[A-Za-z0-9_-]{1,64}$/.test(id) ||
      seen.has(id) ||
      typeof revision !== "string" ||
      !revision.trim() ||
      instance != null ||
      !validSettings(saved)
    ) {
      stale = true;
    } else {
      seen.add(id);
      items.push({ id, revision });
    }
    const changed = selected.filter(
      (key) =>
        (saved?.[key] ?? (key === "diskCacheMiB" ? 0 : false)) !==
          browsing[key] ||
        (key === "blockImages" &&
          (saved?.imageLimitKiB ?? 0) !== (browsing.imageLimitKiB ?? 0)),
    );
    return { changed };
  });
  const changed = preview.filter((row) => row.changed.length).length;
  // Guard all selected revisions, including rows that are already configured.
  const payload =
    changed && !stale && !invalidChoice && !invalidLimit && !invalidCache
      ? { items, browsing }
      : undefined;
  return { preview, changed, stale, invalidLimit, invalidCache, payload };
}
