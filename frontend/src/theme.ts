/* SPDX-License-Identifier: GPL-3.0-only
   Adapted from ColabOne 7a14625 for BoringBrowser. See public/assets/NOTICE.txt. */
import { theme } from "ant-design-vue";
import type { ThemeConfig } from "ant-design-vue/es/config-provider/context";

export type ConsoleThemeMode = "light" | "dark";

const BB_BUTTON_RADIUS = 10;
const BB_PILL_RADIUS = 9999;
const BB_CARD_RADIUS = 16;
const BB_Z_INDEX_POPOVER = 1175;
const BB_Z_INDEX_POPUP = 1180;
const BB_Z_INDEX_POPCONFIRM = 1185;
const BB_Z_INDEX_TOOLTIP = 1190;
const BB_Z_INDEX_IMAGE_PREVIEW = 1195;
const BB_UI_FONT_FAMILY =
  '"Boring Console", "Sarasa UI SC", -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Segoe UI", "Microsoft YaHei", sans-serif';

const BB_LOCALE_FONT_FAMILIES: Record<string, string> = {
  "zh-CN": BB_UI_FONT_FAMILY,
  "en-US":
    '-apple-system, BlinkMacSystemFont, "Segoe UI", "Inter", "Helvetica Neue", Arial, "PingFang SC", "Microsoft YaHei", "Sarasa UI SC", sans-serif',
  "zh-TW":
    '-apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei UI", "Microsoft JhengHei", "Noto Sans TC", "Segoe UI", "Sarasa UI SC", sans-serif',
  "zh-HK":
    '-apple-system, BlinkMacSystemFont, "PingFang HK", "PingFang TC", "Microsoft JhengHei UI", "Microsoft JhengHei", "Noto Sans HK", "Segoe UI", "Sarasa UI SC", sans-serif',
  "ja-JP":
    '-apple-system, BlinkMacSystemFont, "Hiragino Sans", "Hiragino Kaku Gothic ProN", "Yu Gothic UI", "Meiryo", "Noto Sans JP", "Segoe UI", sans-serif',
  "ko-KR":
    '-apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR", "Segoe UI", sans-serif',
};

export function getConsoleFontFamily(locale?: string): string {
  return (locale && BB_LOCALE_FONT_FAMILIES[locale]) || BB_UI_FONT_FAMILY;
}

export function buildConsoleTheme(
  mode: ConsoleThemeMode,
  locale?: string,
): ThemeConfig {
  const isDark = mode === "dark";
  const fontFamily = getConsoleFontFamily(locale);

  return {
    algorithm: isDark ? theme.darkAlgorithm : theme.defaultAlgorithm,
    token: {
      colorPrimary: "#3b82f6",
      colorInfo: "#3b82f6",
      colorSuccess: "#10b981",
      colorWarning: "#f59e0b",
      colorError: "#ef4444",
      colorBgLayout: isDark ? "#0b0c0e" : "#fafbfc",
      colorBgContainer: isDark ? "#15161b" : "#ffffff",
      colorBgElevated: isDark ? "#1c1e26" : "#ffffff",
      colorBgContainerDisabled: isDark ? "#111318" : "#f3f4f6",
      colorFillAlter: isDark ? "#111318" : "#f8fafc",
      colorFillQuaternary: isDark ? "#181a20" : "#f3f4f6",
      colorFillTertiary: isDark ? "#1e2028" : "#f3f4f6",
      colorBorder: isDark ? "#2a2c36" : "#e5e7eb",
      colorBorderSecondary: isDark ? "#232630" : "#eef0f4",
      colorText: isDark ? "#f4f4f5" : "#111827",
      colorTextSecondary: isDark ? "#a1a1aa" : "#4b5563",
      colorTextTertiary: isDark ? "#9499a6" : "#6b7280",
      borderRadius: BB_BUTTON_RADIUS,
      borderRadiusLG: BB_CARD_RADIUS,
      borderRadiusSM: 8,
      fontSize: 14,
      fontSizeSM: 13,
      fontSizeLG: 16,
      fontSizeXL: 20,
      fontSizeHeading1: 24,
      fontSizeHeading2: 18,
      fontSizeHeading3: 16,
      fontSizeHeading4: 15,
      controlHeight: 36,
      controlHeightSM: 30,
      controlHeightLG: 40,
      fontFamily,
      wireframe: false,
    },
    components: {
      Button: {
        borderRadius: BB_BUTTON_RADIUS,
        borderRadiusSM: 8,
        borderRadiusLG: 12,
        borderRadiusXS: 6,
        controlOutline: isDark
          ? "rgba(59, 130, 246, 0.3)"
          : "rgba(59, 130, 246, 0.22)",
      },
      Segmented: {
        borderRadius: BB_PILL_RADIUS,
        borderRadiusSM: BB_PILL_RADIUS,
        borderRadiusLG: BB_PILL_RADIUS,
        borderRadiusXS: BB_PILL_RADIUS,
      },
      Tag: {
        borderRadiusSM: BB_PILL_RADIUS,
      },
      Card: {
        borderRadiusLG: BB_CARD_RADIUS,
        paddingLG: 22,
      },
      Modal: {
        borderRadiusLG: BB_CARD_RADIUS,
      },
      Drawer: {
        paddingLG: 22,
      },
      Input: {
        borderRadius: BB_BUTTON_RADIUS,
        borderRadiusSM: 8,
      },
      InputNumber: {
        borderRadius: BB_BUTTON_RADIUS,
        borderRadiusSM: 8,
      },
      Select: {
        borderRadius: BB_BUTTON_RADIUS,
        borderRadiusSM: 8,
        zIndexPopup: BB_Z_INDEX_POPUP,
      },
      Dropdown: {
        zIndexPopup: BB_Z_INDEX_POPUP,
      },
      DatePicker: {
        borderRadius: BB_BUTTON_RADIUS,
        borderRadiusSM: 8,
        borderRadiusLG: 12,
        zIndexPopup: BB_Z_INDEX_POPUP,
      },
      Mentions: {
        zIndexPopup: BB_Z_INDEX_POPUP,
      },
      Tabs: {
        zIndexPopup: BB_Z_INDEX_POPUP,
      },
      Popover: {
        zIndexPopup: BB_Z_INDEX_POPOVER,
      },
      Popconfirm: {
        zIndexPopup: BB_Z_INDEX_POPCONFIRM,
      },
      Tooltip: {
        zIndexPopup: BB_Z_INDEX_TOOLTIP,
      },
      Image: {
        zIndexPopup: BB_Z_INDEX_IMAGE_PREVIEW,
      },
      Layout: {
        colorBgHeader: isDark ? "#0b0c0e" : "#fafbfc",
        colorBgContainer: isDark ? "#15161b" : "#ffffff",
        colorBgBody: isDark ? "#0b0c0e" : "#fafbfc",
        colorBgTrigger: isDark ? "#1c1e26" : "#ffffff",
      },
      Menu: {
        radiusItem: BB_PILL_RADIUS,
        radiusSubMenuItem: BB_PILL_RADIUS,
        controlHeightLG: 40,
        itemMarginInline: 10,
        colorItemBg: "transparent",
        colorSubItemBg: "transparent",
        colorActiveBarBorderSize: 0,
        zIndexPopup: BB_Z_INDEX_POPUP,
      },
    },
  };
}
