// SPDX-License-Identifier: GPL-3.0-only
export const maxStartUrls = 12;

// A comma can be part of a path or query. Only explicit pastes offer splitting.
export function startUrls(text: string) {
  return text.trim() ? text.trim().split(/\s+/) : [];
}

// Never split commas, canonicalize paths or silently remove intentional repeats.
export function uniqueStartUrls(urls: readonly string[]) {
  return [...new Set(urls)];
}

export type UrlAction = "up" | "down" | "remove";

export function editStartUrl(
  urls: readonly string[],
  index: number,
  action: UrlAction,
) {
  if (!Number.isInteger(index) || index < 0 || index >= urls.length) return;
  const next = [...urls];
  if (action === "remove") {
    next.splice(index, 1);
    return { text: next.join("\n"), focus: Math.min(index, next.length - 1) };
  }
  const target = index + (action === "up" ? -1 : 1);
  if (target < 0 || target >= urls.length) return;
  [next[index], next[target]] = [next[target], next[index]];
  return { text: next.join("\n"), focus: target };
}

// Use source offsets so duplicate rows and whitespace select the right text.
export function startUrlRange(text: string, index: number) {
  for (const match of text.matchAll(/\S+/g)) {
    if (index-- === 0)
      return { start: match.index, end: match.index + match[0].length };
  }
}

function insertLines(before: string, after: string, entries: string[]) {
  const added =
    (/\S$/.test(before) ? "\n" : "") +
    entries.join("\n") +
    (/^\S/.test(after) ? "\n" : "");
  return { text: before + added + after, caret: before.length + added.length };
}

// Native paste joins an adjacent line to the first or last pasted URL.
// Intervene only for a complete list at a token boundary. Leave ordinary
// edits (such as appending one URL inside a query) to the browser.
export function pasteUrlLines(
  value: string,
  start: number,
  end: number,
  pasted: string,
) {
  const atBoundary = (i: number) =>
    !i || i === value.length || /\s/.test(value[i - 1] + value[i]);
  if (!atBoundary(start) || !atBoundary(end)) return;
  const before = value.slice(0, start);
  const after = value.slice(end);
  if (!/\S$/.test(before) && !/^\S/.test(after)) return;
  const entries = startUrls(pasted);
  if (entries.length < 2 || !entries.every((url) => /^https?:\/\//i.test(url)))
    return;
  return insertLines(before, after, entries);
}

export function previewUrlPaste(
  value: string,
  start: number,
  end: number,
  pasted: string,
) {
  const raw = pasted.replace(/\r\n?/g, "\n");
  const separated = raw.replace(/,\s*(?=https?:\/\/)/gi, "\n");
  if (separated === raw || !/^\s*(?:,\s*)?https?:\/\//i.test(raw)) return;
  const before = value.slice(0, start);
  const after = value.slice(end);
  const split = insertLines(before, after, startUrls(separated));
  const original = { text: before + raw + after, caret: start + raw.length };
  const urls = startUrls(split.text);
  return {
    original,
    split,
    urls,
    tooMany: urls.length > maxStartUrls,
    originalTooLong: startUrls(original.text).length > maxStartUrls,
  };
}
