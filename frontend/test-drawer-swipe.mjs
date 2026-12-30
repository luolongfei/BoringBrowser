// SPDX-License-Identifier: GPL-3.0-only
// Adapted from ColabOne's drawer swipe tests for the Node test runner.
import assert from "node:assert/strict";
import test from "node:test";
import { attachDrawerSwipe } from "./src/drawerSwipe.ts";

class Box {
  constructor(selector = "", parent = null) {
    this.selector = selector;
    this.parentElement = parent;
  }
  clientWidth = 390;
  style = {
    removeProperty(key) {
      delete this[key.replace(/-([a-z])/g, (_, c) => c.toUpperCase())];
    },
  };
  matches(selectors) {
    return selectors.split(", ").includes(this.selector);
  }
  closest(selectors) {
    return this.matches(selectors)
      ? this
      : this.parentElement?.closest(selectors);
  }
  contains(el) {
    return (
      el === this || !!(el.parentElement && this.contains(el.parentElement))
    );
  }
  getBoundingClientRect() {
    return { left: 0, width: this.clientWidth, height: 720 };
  }
}

function fixture(t) {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"] });
  const listeners = new Map();
  const drawer = new Box(),
    mask = new Box(),
    body = new Box(".body", drawer);
  const ui = { drawer, mask, body, open: true, closed: 0, modals: [] };
  const globals = {
    Element: Box,
    window: {
      innerWidth: 390,
      matchMedia: () => ({ matches: ui.reduced }),
      getComputedStyle: (el) => el.style,
    },
    document: {
      documentElement: { getAttribute: () => ui.motion },
      querySelectorAll: () => ui.modals,
      addEventListener(type, callback, options) {
        assert.equal(options.passive, type !== "touchmove");
        listeners.set(type, callback);
      },
      removeEventListener(type, callback) {
        if (listeners.get(type) === callback) listeners.delete(type);
      },
    },
  };
  Object.assign(globalThis, globals);
  function attach() {
    ui.detach = attachDrawerSwipe({
      getDrawerElement: () => drawer,
      getMaskElement: () => mask,
      isOpen: () => ui.open,
      onClose: () => ui.closed++,
    });
  }
  attach();
  t.after(() => {
    ui.detach();
    for (const key of Object.keys(globals)) delete globalThis[key];
    assert.equal(listeners.size, 0);
  });
  function fire(type, x = 0, y = 0, extra = {}) {
    let prevented = false;
    listeners.get("touch" + type)?.({
      target: body,
      touches:
        type === "end" ? [] : [{ clientX: x, clientY: y, identifier: 1 }],
      cancelable: true,
      preventDefault: () => {
        prevented = true;
      },
      ...extra,
    });
    return prevented;
  }
  const tick = (ms) => t.mock.timers.tick(ms);
  function swipe(distance, elapsed = 100, held = 0) {
    fire("start", 16);
    tick(elapsed);
    assert(fire("move", 16 + distance));
    tick(held);
    fire("end");
  }
  return Object.assign(ui, {
    fire,
    swipe,
    tick,
    attach,
    tracking: () => listeners.has("touchmove"),
  });
}

test("distance clamps and fresh flicks use the ColabOne thresholds", (t) => {
  const ui = fixture(t);
  ui.reduced = true;
  for (const [width, dx, ms, held, closes] of [
    [240, 71, 100, 0, 0],
    [240, 72, 100, 0, 1],
    [390, 109, 100, 0, 0],
    [390, 110, 100, 0, 1],
    [750, 112, 100, 0, 1],
    [390, 35, 20, 0, 0],
    [390, 36, 80, 90, 1],
    [390, 36, 80, 91, 0],
    [390, 44, 81, 0, 0],
  ]) {
    ui.drawer.clientWidth = width;
    const before = ui.closed;
    ui.swipe(dx, ms, held);
    assert.equal(ui.closed - before, closes);
    assert(!ui.drawer.style.transform && !ui.mask.style.opacity);
  }
});

test("controls, remote frames, other overlays and horizontal scrolling keep their touches", (t) => {
  const ui = fixture(t);
  for (const selector of [
    "input",
    "textarea",
    "select",
    "button",
    ".ant-slider",
    ".ant-segmented",
    ".segmented",
    ".ant-tabs-nav",
    "[role='separator']",
    "canvas",
    ".screen",
    "[contenteditable]:not([contenteditable='false'])",
    "[data-co-no-drawer-swipe='true']",
  ]) {
    ui.fire("start", 12, 0, {
      target: new Box("span", new Box(selector, ui.body)),
    });
    assert.equal(ui.tracking(), false, selector);
  }
  ui.modals = [new Box(".ant-modal-content")];
  ui.fire("start", 12);
  assert(!ui.tracking());
  ui.modals[0].style.display = "none";
  ui.body.scrollWidth = 600;
  ui.body.scrollLeft = 20;
  ui.fire("start", 45);
  assert(!ui.tracking());
  ui.fire("start", 44);
  assert(ui.tracking());
  ui.fire("end");
  ui.fire("start", 80, 0, { target: new Box(".ant-drawer-header", ui.body) });
  assert(ui.tracking());
});

test("only a cancelable rightward drag locks the gesture", (t) => {
  const ui = fixture(t);
  window.innerWidth = 769;
  ui.fire("start", 10);
  assert(!ui.tracking());
  window.innerWidth = 768;
  ui.fire("start", 10);
  assert(!ui.fire("move", 80, 0, { cancelable: false }));
  assert(!ui.tracking());
  ui.fire("start", 80);
  assert(!ui.fire("move", 98, 12));
  assert(!ui.fire("move", 94, 18));
  assert(!ui.tracking());
  ui.fire("start", 20);
  assert(!ui.fire("move", 31));
  assert(ui.fire("move", 32));
  ui.fire("cancel");
  assert.match(ui.drawer.style.transition, /180ms/);
  ui.tick(190);
  assert(!ui.drawer.style.transform && !ui.mask.style.opacity);
  ui.fire("start", 90);
  assert(!ui.fire("move", 107));
  assert(ui.fire("move", 108));
  ui.fire("start", 0, 0, { touches: [{}, {}] });
  assert(!ui.tracking());
  ui.tick(500);
  assert.equal(ui.closed, 0);
});

test("detaching or becoming busy before dismissal cancels onClose", (t) => {
  const ui = fixture(t);
  ui.swipe(160);
  assert.equal(ui.drawer.style.transform, "translate3d(390px, 0, 0)");
  assert.equal(ui.mask.style.opacity, "0");
  ui.tick(50);
  ui.detach();
  assert(!ui.drawer.style.transform && !ui.mask.style.opacity);
  ui.tick(500);
  ui.attach();
  ui.swipe(160);
  ui.open = false;
  ui.tick(150);
  assert.equal(ui.closed, 0);
  assert(!ui.drawer.style.transform);
});

test("leave styles survive close, but never a rapid reopen or a veto", (t) => {
  const ui = fixture(t);
  ui.swipe(160);
  ui.tick(149);
  assert.equal(ui.closed, 0);
  ui.tick(1);
  assert.equal(ui.closed, 1);
  ui.detach();
  assert.equal(ui.mask.style.opacity, "0");
  ui.attach();
  assert(!ui.drawer.style.transform && !ui.mask.style.opacity);
  ui.swipe(160);
  ui.tick(150);
  ui.tick(319);
  assert.equal(ui.mask.style.opacity, "0");
  ui.tick(1);
  assert(!ui.drawer.style.transform && !ui.mask.style.opacity);
  ui.motion = "reduce";
  ui.swipe(160);
  assert.equal(ui.closed, 3);
  assert(!ui.drawer.style.transform);
});
