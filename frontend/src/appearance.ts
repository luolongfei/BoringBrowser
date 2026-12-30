import { computed, nextTick, ref, watch } from "vue";
import { PhDesktop, PhMoon, PhSun } from "@phosphor-icons/vue";

export const themeOptions = [
  ["system", "跟随系统", PhDesktop],
  ["light", "浅色", PhSun],
  ["dark", "深色", PhMoon],
] as const;
type Theme = (typeof themeOptions)[number][0];
const key = "boringbrowser.appearance";

function read(name: string) {
  try {
    return localStorage.getItem(name);
  } catch {
    return null;
  }
}
function persist(name: string, value: string) {
  try {
    localStorage.setItem(name, value);
  } catch {
    /* Keep the session choice. */
  }
}
function appearance(): Theme {
  const saved = read(key) ?? read("theme");
  return saved === "light" || saved === "dark" ? saved : "system";
}

const media = matchMedia("(prefers-color-scheme: dark)");
const dark = ref(media.matches);
export const theme = ref(appearance());
function resolve(mode: Theme): "light" | "dark" {
  return mode === "system" ? (dark.value ? "dark" : "light") : mode;
}
export const effectiveTheme = computed(() => resolve(theme.value));

watch(
  effectiveTheme,
  (value) => {
    document.documentElement.dataset.theme = value;
  },
  { immediate: true, flush: "sync" },
);
watch(theme, (value) => persist(key, value));
media.addEventListener("change", (event) => {
  dark.value = event.matches;
});
window.addEventListener("storage", (event) => {
  if (!event.key || event.key === key) theme.value = appearance();
});

function reveal(x: number, y: number) {
  const width = window.innerWidth;
  const height = window.innerHeight;
  const diagonal = Math.hypot(width, height);
  const distance = Math.hypot(width - x, y);
  const corner = y <= 110 && x >= width * 0.45 && distance < diagonal * 0.44;
  const radius =
    (corner
      ? diagonal
      : Math.hypot(Math.max(x, width - x), Math.max(y, height - y))) + 2;
  // Move the origin toward the toolbar corner slower than the circle expands.
  const steps = corner ? 28 : 1;
  return Array.from({ length: steps + 1 }, (_, i) => {
    const r = (radius * i) / steps;
    const u = corner && distance ? Math.min(1, (0.46 * r) / distance) : 0;
    const remaining = (1 - u) ** 2;
    const cx = 100 - (100 * (width - x) * remaining) / width;
    const cy = (100 * y * remaining) / height;
    const size = (100 * Math.SQRT2 * r) / diagonal;
    return { clipPath: `circle(${size}% at ${cx}% ${cy}%)` };
  });
}

let active: ViewTransition | undefined;
let animation: Animation | undefined;
let pending: Theme | undefined;

export function changeTheme(action: "toggle" | "system", x: number, y: number) {
  const root = document.documentElement;
  const current = resolve(pending ?? theme.value);
  const next =
    action === "system" ? "system" : current === "dark" ? "light" : "dark";
  const clear = () => {
    animation?.cancel();
    animation = undefined;
    active = undefined;
    pending = undefined;
    root.classList.remove("co-theme-transitioning", "co-vt-hide-tooltips");
  };
  if (active) {
    active.skipTransition();
    clear();
  }
  if (
    effectiveTheme.value === resolve(next) ||
    document.hidden ||
    !document.startViewTransition ||
    !root.animate ||
    root.dataset.motion === "reduce" ||
    matchMedia("(prefers-reduced-motion: reduce)").matches
  ) {
    theme.value = next;
    return;
  }
  // Keep fading Ant tooltips out of the old snapshot.
  root.classList.add("co-vt-hide-tooltips");
  pending = next;
  try {
    const transition = document.startViewTransition(async () => {
      if (active !== transition) return;
      root.classList.add("co-theme-transitioning");
      theme.value = next;
      await nextTick();
    });
    active = transition;
    const finish = () => {
      if (active === transition) clear();
    };
    transition.finished.then(finish, finish);
    transition.ready
      .then(() => {
        if (active !== transition) return;
        animation = root.animate(reveal(x, y), {
          duration: 1000,
          easing: "cubic-bezier(0.3, 0.08, 0.5, 1)",
          fill: "both",
          pseudoElement: "::view-transition-new(root)",
        });
      })
      .catch(() => transition.skipTransition());
  } catch {
    clear();
    theme.value = next;
  }
}
