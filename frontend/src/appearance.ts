import { computed, ref, watch } from "vue";
import { PhDesktop, PhMoon, PhSun } from "@phosphor-icons/vue";

export const themeOptions = [
  ["system", "跟随系统", PhDesktop],
  ["light", "浅色", PhSun],
  ["dark", "深色", PhMoon],
] as const;
type Theme = (typeof themeOptions)[number][0];
const key = "boringbrowser.appearance";
const sidebarKey = "boringbrowser.sidebar.collapsed";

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
export const collapsed = ref(read(sidebarKey) === "true");
const effective = computed(() =>
  theme.value === "system" ? (dark.value ? "dark" : "light") : theme.value,
);

watch(
  effective,
  (value) => {
    document.documentElement.dataset.theme = value;
  },
  { immediate: true, flush: "sync" },
);
watch(theme, (value) => persist(key, value));
watch(collapsed, (value) => persist(sidebarKey, String(value)));
media.addEventListener("change", (event) => {
  dark.value = event.matches;
});
window.addEventListener("storage", (event) => {
  if (!event.key || event.key === key) theme.value = appearance();
  if (!event.key || event.key === sidebarKey)
    collapsed.value = read(sidebarKey) === "true";
});
