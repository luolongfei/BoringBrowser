import { createApp } from "vue";
import App from "./App.vue";
import "./style.css";

// Touch devices already have an overlay scrollbar.
const touchOnly = matchMedia("(hover: none) and (pointer: coarse)");
const scrollTimers = new WeakMap<HTMLElement, number>();
document.addEventListener(
  "scroll",
  ({ target }) => {
    if (touchOnly.matches || !(target instanceof HTMLElement)) return;
    if (!target.dataset.scrolling) target.dataset.scrolling = "true";
    window.clearTimeout(scrollTimers.get(target));
    scrollTimers.set(
      target,
      window.setTimeout(() => {
        delete target.dataset.scrolling;
        scrollTimers.delete(target);
      }, 900),
    );
  },
  { capture: true, passive: true },
);

createApp(App).mount("#app");
