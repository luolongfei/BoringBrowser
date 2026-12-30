// SPDX-License-Identifier: GPL-3.0-only
// Adapted from ColabOne's web overlay history behavior. See NOTICE.
type Handler = () => boolean | void;
type Register = (onBack: Handler) => () => void;
type Navigation = {
  currentEntry?: { index: number; key: string };
  entries(): { key: string }[];
};

const marker = "__bbOverlay";
const noop = () => {};
let nextId = Date.now();
const guardStorageKey = "boringbrowser.firstOverlay";
let firstGuard: string | undefined;
function previousGuard(win: Window) {
  // A reload loses the in-memory key, but keeps forward history for this tab.
  try {
    return firstGuard ?? win.sessionStorage.getItem(guardStorageKey);
  } catch {
    return firstGuard;
  }
}
function rememberGuard(win: Window, key: string | undefined) {
  firstGuard = key;
  if (key) {
    try {
      win.sessionStorage.setItem(guardStorageKey, key);
    } catch {
      /* In-memory only. */
    }
  }
}
let register: Register | undefined;

function bind(win: Window): Register {
  const { history, location } = win;
  const url = location.href;
  const navigation = (win as Window & { navigation?: Navigation }).navigation;
  const stack: { onBack: Handler }[] = [];
  // A guard belongs to a depth, so a same-tick replacement can reuse it.
  const guards: { id: number; key?: string }[] = [];
  let pending: ReturnType<typeof setTimeout> | undefined;
  let handling = false;
  let disposed = false;

  function depth() {
    const id = history.state?.[marker];
    const key = navigation?.currentEntry?.key;
    return guards.findIndex((g) => g.id === id && g.key === key) + 1;
  }

  function dispose() {
    clearTimeout(pending);
    win.removeEventListener("popstate", pop);
    stack.length = 0;
    disposed = true;
    register = undefined;
  }

  function sync() {
    if (disposed || handling || pending !== undefined) return;
    try {
      if (location.href !== url) return dispose();
      if (guards.length !== depth()) return dispose();
      if (guards.length > stack.length) {
        // history.go is asynchronous. Hold newly opened drawers until it settles.
        pending = setTimeout(() => {
          try {
            if (guards.length !== depth()) pop();
            else dispose();
          } catch {
            dispose();
          }
        }, 1000);
        history.go(stack.length - guards.length);
        return;
      }
      if (!stack.length) return dispose();
      if (!guards.length && navigation?.currentEntry) {
        // pushState truncates forward entries. Never replace an unrelated one.
        const forward = navigation.entries()[navigation.currentEntry.index + 1];
        if (forward && forward.key !== previousGuard(win)) return dispose();
      }
      while (guards.length < stack.length) {
        const saved = history.state;
        const state =
          typeof saved === "object" && !Array.isArray(saved) ? saved : {};
        const id = ++nextId;
        history.pushState({ ...state, [marker]: id }, "");
        const key = navigation?.currentEntry?.key;
        if (!guards.length) rememberGuard(win, key);
        guards.push({ id, key });
      }
    } catch {
      dispose();
    }
  }

  function pop() {
    const internal = pending !== undefined;
    clearTimeout(pending);
    pending = undefined;
    try {
      if (location.href !== url) return dispose();
      guards.length = depth();
    } catch {
      return dispose();
    }
    if (!internal) {
      handling = true;
      // A vetoing handler can open a child. Only visit the original entries.
      for (const entry of stack.slice(guards.length).reverse()) {
        if (!stack.includes(entry)) continue;
        try {
          if (entry.onBack() === false) continue;
        } catch {
          // A failed handler must not trap further navigation.
        }
        const index = stack.indexOf(entry);
        if (index >= 0) stack.splice(index, 1);
      }
      handling = false;
    }
    sync();
  }

  win.addEventListener("popstate", pop);
  return (onBack) => {
    const entry = { onBack };
    stack.push(entry);
    sync();
    return () => {
      const index = stack.indexOf(entry);
      if (index < 0) return;
      stack.splice(index, 1);
      queueMicrotask(sync);
    };
  };
}

export function registerOverlayBack(onBack: Handler): () => void {
  if (typeof window === "undefined") return noop;
  try {
    if (!window.history?.pushState || !window.history.go) return noop;
    register ??= bind(window);
    return register(onBack);
  } catch {
    return noop;
  }
}
