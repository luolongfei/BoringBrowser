// SPDX-License-Identifier: GPL-3.0-only
import { reactive } from "vue";

type Kind = "success" | "info" | "warning" | "error";
type Toast = {
  id: number;
  message: string;
  kind: Kind;
  duration: number;
  paused: boolean;
  hold(reason: "pointer" | "focus", active: boolean): void;
  dismiss(): void;
};

export const toasts = reactive<Toast[]>([]);
let nextId = 0;

/** Pass a localized status, never profile data, credentials or raw errors. */
export function notify(message: string, type: Kind = "success") {
  if (!message.trim()) return;
  const id = ++nextId;
  const duration = type === "error" || type === "warning" ? 5000 : 3500;
  const holds = new Set<string>();
  let remaining = duration;
  let deadline = 0;
  let timer = 0;

  function resume() {
    deadline = performance.now() + remaining;
    timer = window.setTimeout(dismiss, remaining);
  }
  function dismiss() {
    window.clearTimeout(timer);
    const index = toasts.findIndex((toast) => toast.id === id);
    if (index >= 0) toasts.splice(index, 1);
  }

  if (toasts.length === 3) toasts[0].dismiss();
  toasts.push({
    id,
    kind: type,
    message: message.trim(),
    duration,
    paused: false,
    dismiss,
    hold(reason, active) {
      if (!toasts.includes(this)) return;
      if (active) holds.add(reason);
      else holds.delete(reason);
      const paused = holds.size > 0;
      if (this.paused === paused) return;
      this.paused = paused;
      if (paused) {
        window.clearTimeout(timer);
        remaining = Math.max(0, deadline - performance.now());
      } else resume();
    },
  });
  resume();
}

export function clearToasts() {
  for (const item of toasts.slice()) item.dismiss();
}
