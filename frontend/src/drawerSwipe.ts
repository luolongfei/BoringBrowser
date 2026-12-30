// SPDX-License-Identifier: GPL-3.0-only
// Adapted from ColabOne's colabOneDrawerSwipe.ts.

interface DrawerSwipe {
  getDrawerElement(): HTMLElement | null;
  getMaskElement(): HTMLElement | null;
  isOpen(): boolean;
  beforeClose?(): boolean;
  onClose(): void;
}

const controls = [
  "input",
  "textarea",
  "select",
  "button",
  "label",
  "a[href]",
  "[contenteditable]:not([contenteditable='false'])",
  "[role='slider']",
  "[role='scrollbar']",
  "[role='separator']",
  "[role='tablist']",
  ".ant-input",
  ".ant-input-number",
  ".ant-select",
  ".ant-slider",
  ".ant-segmented",
  ".ant-tabs-nav",
  ".segmented",
  ".tabs",
  "video",
  "audio",
  "canvas",
  ".screen",
  ".viewer-controls",
  "[data-co-no-drawer-swipe='true']",
].join(", ");

function scrolled(target: Element, drawer: HTMLElement) {
  for (
    let el: Element | null = target;
    el && el !== drawer;
    el = el.parentElement
  ) {
    if (el.scrollWidth > el.clientWidth + 2 && el.scrollLeft > 1) return true;
  }
  return false;
}

function visible(el: HTMLElement, checkPointer = true) {
  const style = window.getComputedStyle(el);
  const rect = el.getBoundingClientRect();
  return (
    rect.width > 0 &&
    rect.height > 0 &&
    style.display !== "none" &&
    style.visibility !== "hidden" &&
    Number(style.opacity || 1) > 0.01 &&
    (!checkPointer || style.pointerEvents !== "none")
  );
}

function modalAbove(drawer: HTMLElement) {
  const modals = document.querySelectorAll<HTMLElement>(
    ".ant-modal-content, dialog[open], [role='dialog'][aria-modal='true']",
  );
  for (const el of modals) {
    if (el.contains(drawer) || el.matches(".ant-drawer-content")) continue;
    if (
      el.closest(
        ".ant-modal-leave, [class*='-leave-active'], [class*='-leave-to']",
      )
    )
      continue;
    const wrap = el.closest<HTMLElement>(".ant-modal-wrap");
    if (visible(el) && (!wrap || visible(wrap, false))) return true;
  }
  return false;
}

// The drawer can be detached synchronously by onClose while Ant is still leaving.
const pending = new WeakMap<HTMLElement, () => void>();

export function attachDrawerSwipe(options: DrawerSwipe): () => void {
  if (typeof document === "undefined" || typeof window === "undefined")
    return () => {};
  const { getDrawerElement, getMaskElement, isOpen, onClose } = options;
  let active:
    | {
        drawer: HTMLElement;
        mask: HTMLElement | null;
        origin: Touch;
        edge: boolean;
        width: number;
        offset: number;
        velocity: number;
        prevX: number;
        prevTime: number;
        locked: boolean;
      }
    | undefined;
  let settle: (() => void) | undefined;
  const mobile = () => window.innerWidth <= 768 && isOpen();

  function flush() {
    const drawer = getDrawerElement();
    if (drawer) pending.get(drawer)?.();
  }
  flush();
  const frame = window.requestAnimationFrame?.(() => {
    if (!active && !settle) flush();
  });

  function start(event: TouchEvent) {
    if (event.touches.length !== 1 || !mobile()) return cancel();
    const drawer = getDrawerElement();
    const target = event.target;
    if (!drawer || !(target instanceof Element) || !drawer.contains(target))
      return;
    if (target.closest(controls) || modalAbove(drawer)) return;
    pending.get(drawer)?.();
    const { left, width, height } = drawer.getBoundingClientRect();
    if (!(width > 0 && height > 0)) return;
    const origin = event.touches[0];
    const edge =
      origin.clientX - left <= 44 ||
      !!target.closest(
        ".ant-drawer-header, .dialog-heading, .co-log-mobile-bar, .co-log-drawer .bar",
      );
    if (!edge && scrolled(target, drawer)) return;
    active = {
      drawer,
      mask: getMaskElement(),
      origin,
      edge,
      width,
      offset: 0,
      velocity: 0,
      prevX: origin.clientX,
      prevTime: Date.now(),
      locked: false,
    };
    document.addEventListener("touchmove", move, { passive: false });
  }

  function move(event: TouchEvent) {
    const g = active;
    if (!g) return;
    const point = event.touches[0];
    if (
      event.touches.length !== 1 ||
      point.identifier !== g.origin.identifier ||
      !event.cancelable ||
      !mobile() ||
      getDrawerElement() !== g.drawer
    )
      return cancel();
    const dx = point.clientX - g.origin.clientX;
    const dy = Math.abs(point.clientY - g.origin.clientY);
    if (!g.locked) {
      if (dy > 12 && dy >= Math.abs(dx)) return cancel();
      if (dx < (g.edge ? 12 : 18) || dx <= dy * (g.edge ? 1.35 : 1.6)) return;
      g.locked = true;
      g.drawer.style.transition = "none";
      g.drawer.style.willChange = "transform";
      if (g.mask) g.mask.style.transition = "none";
    }
    event.preventDefault();
    const now = Date.now();
    const dt = Math.max(1, now - g.prevTime);
    g.velocity = dt <= 80 ? (point.clientX - g.prevX) / dt : 0;
    g.prevX = point.clientX;
    g.prevTime = now;
    g.offset = Math.max(0, Math.min(g.width, dx));
    g.drawer.style.transform = `translate3d(${g.offset}px, 0, 0)`;
    if (g.mask) g.mask.style.opacity = String(1 - (0.85 * g.offset) / g.width);
  }

  function end(event: TouchEvent) {
    const g = active;
    if (
      !g ||
      event.touches?.length ||
      !mobile() ||
      getDrawerElement() !== g.drawer ||
      modalAbove(g.drawer)
    )
      return cancel();
    const threshold = Math.min(112, Math.max(72, g.width * 0.28));
    const flick =
      g.offset >= 36 && g.velocity >= 0.45 && Date.now() - g.prevTime <= 90;
    finish(g.offset >= threshold || flick);
  }

  function cancel() {
    finish(false);
  }
  function finish(close: boolean) {
    const g = active;
    active = undefined;
    document.removeEventListener("touchmove", move);
    if (!g?.locked) return;
    if (close && options.beforeClose?.() === false) close = false;
    const { drawer, mask, width } = g;
    let timer: ReturnType<typeof setTimeout>;

    function restore() {
      clearTimeout(timer);
      if (settle === restore) settle = undefined;
      pending.delete(drawer);
      drawer.style.removeProperty("transform");
      drawer.style.removeProperty("transition");
      drawer.style.removeProperty("will-change");
      mask?.style.removeProperty("opacity");
      mask?.style.removeProperty("transition");
    }

    if (
      document.documentElement.getAttribute("data-motion") === "reduce" ||
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
    ) {
      restore();
      if (close) onClose();
      return;
    }

    settle = restore;
    pending.set(drawer, restore);
    drawer.style.transition = close
      ? "transform 150ms cubic-bezier(0.32, 0.72, 0, 1)"
      : "transform 180ms cubic-bezier(0.16, 1, 0.3, 1)";
    drawer.style.transform = `translate3d(${close ? Math.round(width) : 0}px, 0, 0)`;
    if (mask) {
      mask.style.transition = close
        ? "opacity 150ms ease"
        : "opacity 180ms ease";
      mask.style.opacity = close ? "0" : "1";
    }
    if (!close) {
      timer = setTimeout(restore, 190);
      return;
    }
    timer = setTimeout(() => {
      if (!mobile() || getDrawerElement() !== drawer || modalAbove(drawer))
        return restore();
      settle = undefined;
      timer = setTimeout(restore, 320);
      onClose();
    }, 150);
  }

  document.addEventListener("touchstart", start, { passive: true });
  document.addEventListener("touchend", end, { passive: true });
  document.addEventListener("touchcancel", cancel, { passive: true });
  return () => {
    if (frame != null) window.cancelAnimationFrame(frame);
    document.removeEventListener("touchstart", start);
    document.removeEventListener("touchend", end);
    document.removeEventListener("touchcancel", cancel);
    cancel();
    settle?.();
  };
}
