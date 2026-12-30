// SPDX-License-Identifier: GPL-3.0-only
export const maxStartUrls = 12;

// A comma can be part of a path or query. Only explicit pastes offer splitting.
export function startUrls(text: string) {
  return text.trim() ? text.trim().split(/\s+/) : [];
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
  const insert = (text: string) => ({
    text: before + text + after,
    caret: start + text.length,
  });
  const split = insert(
    (/\S$/.test(before) ? "\n" : "") +
      startUrls(separated).join("\n") +
      (/^\S/.test(after) ? "\n" : ""),
  );
  const original = insert(raw);
  const urls = startUrls(split.text);
  return {
    original,
    split,
    urls,
    tooMany: urls.length > maxStartUrls,
    originalTooLong: startUrls(original.text).length > maxStartUrls,
  };
}
