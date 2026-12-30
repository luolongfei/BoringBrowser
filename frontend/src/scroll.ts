// SPDX-License-Identifier: GPL-3.0-only
// ColabOne scrollTransition.ts, adapted to a single browser workspace.
import { onBeforeUnmount, type Ref } from "vue";

export function useReturnToTop(content: Ref<HTMLElement | undefined>) {
  let frame = 0;
  let listeners: AbortController | undefined;
  function cancel() {
    listeners?.abort();
    listeners = undefined;
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
  }
  onBeforeUnmount(cancel);
  return () => {
    cancel();
    const el = content.value;
    if (!el || el.scrollTop <= 0) return;
    const offset = el.scrollTop;
    if (offset < 1 || matchMedia("(prefers-reduced-motion: reduce)").matches) {
      el.scrollTop = 0;
      return;
    }
    listeners = new AbortController();
    const options = { signal: listeners.signal, passive: true };
    for (const event of ["wheel", "pointerdown", "touchstart"]) {
      el.addEventListener(event, cancel, options);
    }
    window.addEventListener(
      "keydown",
      (event) => {
        if (
          !event.metaKey &&
          !event.ctrlKey &&
          !event.altKey &&
          [
            "Home",
            "End",
            " ",
            "PageDown",
            "PageUp",
            "ArrowDown",
            "ArrowUp",
          ].includes(event.key)
        )
          cancel();
      },
      options,
    );
    const duration = Math.round(
      Math.min(340, Math.max(180, 160 + Math.sqrt(offset) * 7)),
    );
    let start: number | undefined;
    const step = (now: number) => {
      start ??= now;
      const progress = Math.min(1, (now - start) / duration);
      el.scrollTop = offset * (1 - progress) ** 3;
      if (progress >= 1 || el.scrollTop < 1) {
        el.scrollTop = 0;
        cancel();
      } else frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
  };
}
