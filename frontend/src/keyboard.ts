// SPDX-License-Identifier: GPL-3.0-only
// Enter can accept a candidate while an IME is still composing text.
export function submitOnEnter(event: KeyboardEvent, submit?: () => void) {
  if (event.isComposing || event.keyCode === 229) return;
  event.preventDefault();
  return submit?.();
}
