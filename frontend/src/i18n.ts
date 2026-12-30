// SPDX-License-Identifier: GPL-3.0-only
import { computed, ref, watch } from "vue";
import zhCN from "ant-design-vue/es/locale/zh_CN";
import enUS from "ant-design-vue/es/locale/en_US";
import zhTW from "ant-design-vue/es/locale/zh_TW";
import zhHK from "ant-design-vue/es/locale/zh_HK";
import jaJP from "ant-design-vue/es/locale/ja_JP";
import koKR from "ant-design-vue/es/locale/ko_KR";
import { appText } from "./appText";
import { editorText } from "./editorText";
import { viewText } from "./viewText";
import { resourceText } from "./resourceText";
import { conflictText } from "./conflictText";
import { tagFilterText } from "./tagFilterText";
import { tagManagerText } from "./tagManagerText";
import { organizeText } from "./organizeText";
import { profileText } from "./profileText";
import { apiText } from "./apiText";
import { cookieText } from "./cookieText";
import { proxyText } from "./proxyText";
import { commonText } from "./commonText";

// The first entry uses the source text. The other five follow the dictionary order.
export const languages = [
  { code: "zh-CN", label: "简体中文", ant: zhCN },
  { code: "en-US", label: "English", ant: enUS },
  { code: "zh-TW", label: "繁體中文（台灣）", ant: zhTW },
  { code: "zh-HK", label: "繁體中文（香港）", ant: zhHK },
  { code: "ja-JP", label: "日本語", ant: jaJP },
  { code: "ko-KR", label: "한국어", ant: koKR },
] as const;
export type Locale = (typeof languages)[number]["code"];
const text: Record<string, string[]> = {
  ...appText,
  ...profileText,
  ...organizeText,
  ...tagManagerText,
  ...tagFilterText,
  ...conflictText,
  ...resourceText,
  ...commonText,
  ...proxyText,
  ...cookieText,
  ...editorText,
  ...viewText,
  ...apiText,
};
const storageKey = "boringbrowser.locale";

function systemLocale(): Locale {
  try {
    const { language, script, region } = new Intl.Locale(
      navigator.language.replaceAll("_", "-"),
    );
    if (language === "ja") return "ja-JP";
    if (language === "ko") return "ko-KR";
    if (language === "yue") return "zh-HK";
    if (language === "zh") {
      if (script === "Hans") return "zh-CN";
      if (region === "HK" || region === "MO") return "zh-HK";
      if (script === "Hant" || region === "TW") return "zh-TW";
      return "zh-CN";
    }
  } catch {
    // Ignore invalid platform language tags.
  }
  return "en-US";
}

function storedLocale() {
  try {
    const value = localStorage.getItem(storageKey);
    return languages.find(({ code }) => code === value)?.code;
  } catch {
    return undefined;
  }
}

const preferred = ref(storedLocale());
const system = ref(systemLocale());
export const locale = computed<Locale>({
  get: () => preferred.value ?? system.value,
  set(value) {
    if (!languages.some(({ code }) => code === value)) return;
    preferred.value = value;
    try {
      localStorage.setItem(storageKey, value);
    } catch {
      // Keep the choice in memory when storage is blocked.
    }
  },
});
const index = computed(() =>
  languages.findIndex(({ code }) => code === locale.value),
);
export const currentLanguage = computed(() => languages[index.value]);
export const antLocale = computed(() => currentLanguage.value.ant);

watch(
  locale,
  (value) => {
    document.documentElement.lang = value;
  },
  { immediate: true, flush: "sync" },
);
window.addEventListener("languagechange", () => {
  system.value = systemLocale();
});
window.addEventListener("storage", (event) => {
  if (event.key === storageKey || event.key === null)
    preferred.value = storedLocale();
});

export function t(
  key: string,
  params?: Record<string, string | number>,
): string {
  const column = index.value - 1;
  const translated =
    column >= 0 && Object.hasOwn(text, key) ? text[key][column] || key : key;
  if (!params) return translated;
  return translated.replace(/\{(\w+)\}/g, (token, name: string) =>
    Object.hasOwn(params, name) ? String(params[name]) : token,
  );
}
