// SPDX-License-Identifier: GPL-3.0-only
// Ant's default parser strips punctuation, then clamps values on blur.
// Return NaN for an invalid draft so it cannot replace the last valid value.
function numericText(raw: string) {
  return raw
    .trim()
    .replace(/[０-９．]/g, (c) =>
      String.fromCharCode(c.charCodeAt(0) - 0xfee0),
    );
}

export function parseWaitSeconds(raw = "") {
  const text = numericText(raw);
  if (!/^(?:\d+|\d*\.\d{1,3})$/.test(text)) return NaN;
  const seconds = Number(text);
  return seconds <= 3600 ? seconds : NaN;
}

export function parseDimension(raw = "") {
  const text = numericText(raw);
  if (!/^\d+$/.test(text)) return NaN;
  const pixels = Number(text);
  return pixels >= 320 && pixels <= 4096 ? pixels : NaN;
}

export function parseWindowDimension(raw: string, index: number) {
  const text = numericText(raw);
  const value = Number(text);
  const min = index === 0 ? 500 : 200;
  return /^\d+$/.test(text) && value >= min && value <= 8192 ? value : NaN;
}

export function parseDiskCacheMiB(raw: string): number | undefined {
  const text = numericText(raw);
  if (!/^\d+$/.test(text)) return undefined;
  const value = Number(text);
  return value >= 1 && value <= 2047 ? value : undefined;
}
