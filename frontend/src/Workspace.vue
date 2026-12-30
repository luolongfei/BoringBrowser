<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import {
  Badge as ABadge,
  Tag as ATag,
  Tooltip,
  Popconfirm as APopconfirm,
  Layout as ALayout,
  Select as ASelect,
} from "ant-design-vue";
import {
  PhBrowsers,
  PhFolderSimple,
  PhPlay,
  PhArrowsClockwise,
  PhEye,
  PhEyeSlash,
  PhSignOut,
  PhTerminalWindow,
} from "@phosphor-icons/vue";
import markUrl from "./mark.svg?no-inline";
import { t } from "./i18n";
import { useReturnToTop } from "./scroll";
import type { Group } from "./api";
import ThemeButton from "./ThemeButton.vue";
import LanguageSwitcher from "./LanguageSwitcher.vue";
import ActivityPane from "./ActivityPane.vue";
import { version } from "../package.json";

const props = defineProps<{
  section: string;
  group: string;
  groups: Group[];
  counts: Map<string, number>;
  running: number;
  total: number;
  busy: boolean;
  stale: boolean;
  masked: boolean;
  popup: boolean;
}>();
const emit = defineEmits<{
  navigate: [key: string, id?: string];
  refresh: [];
  logout: [];
  privacy: [];
}>();
const pages = [
  ["all", "全部环境", PhBrowsers],
  ["running", "运行中", PhPlay],
  ["groups", "分组管理", PhFolderSimple],
] as const;
const content = ref<HTMLElement>(),
  logs = ref(false),
  confirmLogout = ref(false);
const returnToTop = useReturnToTop(content);
function selectPage(key: string) {
  if (key === props.section) returnToTop();
  else emit("navigate", key);
}
const groupOptions = computed(() => [
  { label: t("全部分组"), value: "" },
  ...props.groups.map((g) => ({
    label: g.groupName + " · " + (props.counts.get(g.id) ?? 0),
    value: g.id,
  })),
]);
const privacyLabel = computed(() =>
  props.masked ? t("显示敏感信息") : t("隐藏敏感信息"),
);
const logLabel = computed(() =>
  logs.value ? t("收起操作日志") : t("查看操作日志"),
);
function shortcut(event: KeyboardEvent) {
  if (
    event.isComposing ||
    event.repeat ||
    event.keyCode === 229 ||
    event.defaultPrevented ||
    confirmLogout.value
  )
    return;
  if (
    (event.ctrlKey || event.metaKey) &&
    !event.altKey &&
    event.shiftKey &&
    (event.code === "KeyM" || event.key.toLowerCase() === "m")
  ) {
    event.preventDefault();
    emit("privacy");
    return;
  }
  if (props.popup) return;
  if (
    event.key === "Escape" &&
    logs.value &&
    !(event.target instanceof HTMLInputElement)
  ) {
    logs.value = false;
    return;
  }
  if ((event.ctrlKey || event.metaKey) && !event.altKey) {
    if (!event.shiftKey && event.code === "KeyJ") {
      event.preventDefault();
      logs.value = !logs.value;
    }
    return;
  }
  if (
    event.altKey &&
    !event.shiftKey &&
    !(
      event.target instanceof HTMLElement &&
      event.target.closest("input,textarea,select,[contenteditable=true]")
    )
  ) {
    const page = pages[Number(event.code.replace("Digit", "")) - 1];
    if (page) {
      event.preventDefault();
      selectPage(page[0]);
    }
  }
}
watch([() => props.group, () => props.section], returnToTop, { flush: "post" });
onMounted(() => window.addEventListener("keydown", shortcut));
onBeforeUnmount(() => window.removeEventListener("keydown", shortcut));
</script>
<template>
  <ALayout
    :inert="popup ? '' : undefined"
    class="co-shell"
    :class="{ 'co-logs-open': logs }"
  >
    <ALayout class="co-workspace">
      <header class="co-navbar">
        <div class="co-navbar-inner">
          <div class="co-nav-left">
            <button
              class="co-brand"
              :aria-label="t('返回全部环境')"
              @click="
                emit('navigate', 'all');
                returnToTop();
              "
            >
              <span class="co-brand-icon"><img :src="markUrl" alt="" /></span>
              <span class="co-brand-text">BoringBrowser</span>
            </button>
            <span class="co-brand-web-meta">
              <span class="co-brand-version is-static"
                ><span class="co-brand-version-text">v{{ version }}</span></span
              >
              <ATag :bordered="false" color="blue" class="co-web-mode-badge"
                >Web</ATag
              >
            </span>
          </div>
          <div class="co-nav-center">
            <nav class="co-nav-pill-track" :aria-label="t('主导航')">
              <button
                v-for="([key, name, icon], index) in pages"
                :key="key"
                class="co-nav-pill-item"
                :class="{ 'is-active': section === key }"
                :aria-current="section === key ? 'page' : undefined"
                :aria-label="t(name)"
                :title="t(name) + ' (Alt+' + (index + 1) + ')'"
                :aria-keyshortcuts="'Alt+' + (index + 1)"
                @click="selectPage(key)"
              >
                <component
                  :is="icon"
                  :size="16"
                  class="co-nav-pill-icon"
                  aria-hidden="true"
                />
                <span class="co-nav-pill-label">{{ t(name) }}</span>
                <span
                  v-if="key === 'running' && running"
                  class="co-nav-live-dot"
                />
              </button>
            </nav>
          </div>
          <div class="co-nav-right">
            <Tooltip
              :title="t('刷新')"
              placement="bottom"
              :destroy-tooltip-on-hide="true"
            >
              <button
                class="co-nav-circle-btn"
                :class="{ 'is-spinning': busy }"
                :aria-label="t('刷新')"
                :disabled="busy"
                @click="emit('refresh')"
              >
                <PhArrowsClockwise :size="17" />
              </button>
            </Tooltip>
            <Tooltip
              :title="privacyLabel + ' (Ctrl / ⌘ + Shift + M)'"
              placement="bottom"
            >
              <button
                class="co-nav-circle-btn co-nav-privacy-btn"
                :class="{ 'is-active': masked }"
                :aria-label="privacyLabel"
                :aria-pressed="masked"
                aria-keyshortcuts="Control+Shift+M Meta+Shift+M"
                @click="emit('privacy')"
              >
                <PhEyeSlash v-if="masked" :size="17" weight="duotone" /><PhEye
                  v-else
                  :size="17"
                />
              </button>
            </Tooltip>
            <ThemeButton
              :light-label="t('切换浅色')"
              :dark-label="t('切换深色')"
              :system-label="t('跟随系统')"
            />
            <LanguageSwitcher />
            <Tooltip :title="logLabel + ' (Ctrl / ⌘ + J)'" placement="bottom">
              <button
                class="co-logs-trigger"
                :class="{ 'is-active': logs }"
                :aria-label="logLabel"
                :aria-expanded="logs"
                aria-keyshortcuts="Control+J Meta+J"
                @click="logs = !logs"
              >
                <PhTerminalWindow :size="16" /><span
                  class="co-logs-trigger-label"
                  >{{ t("日志") }}</span
                >
              </button>
            </Tooltip>
            <APopconfirm
              v-model:open="confirmLogout"
              placement="bottomRight"
              :title="t('确认退出管理后台？')"
              :ok-text="t('退出')"
              :cancel-text="t('取消')"
              @confirm="emit('logout')"
            >
              <button
                class="co-nav-circle-btn co-web-signout-btn"
                :title="t('退出登录')"
                :aria-label="t('退出登录')"
                :disabled="busy"
              >
                <PhSignOut :size="17" />
              </button>
            </APopconfirm>
          </div>
        </div>
      </header>
      <div class="co-status-bar">
        <div class="co-status-bar-inner">
          <div class="co-topbar-left" role="status">
            <ATag :color="stale ? 'error' : 'success'" class="co-runtime-tag"
              ><ABadge :status="stale ? 'error' : 'success'" />{{
                stale ? t("同步失败") : t("已连接")
              }}</ATag
            >
            <span class="bb-summary">{{ t("{n} 个环境", { n: total }) }}</span>
            <button class="bb-runtime" @click="selectPage('running')">
              <ABadge :status="running ? 'success' : 'default'" />{{
                t("{n} 个实例运行中", { n: running })
              }}
            </button>
          </div>
          <div class="co-topbar-right" v-if="section !== 'groups'">
            <ASelect
              :key="Number(masked)"
              class="bb-group-filter"
              size="small"
              show-search
              option-filter-prop="label"
              :aria-label="t('筛选分组')"
              :options="groupOptions"
              :value="group"
              :popup-match-select-width="false"
              :not-found-content="t('没有匹配的分组')"
              @change="(value) => emit('navigate', section, String(value))"
            />
          </div>
        </div>
      </div>
      <main class="co-content" ref="content">
        <div class="co-page-shell body">
          <div :key="section" class="co-page-inner co-page-motion">
            <slot />
          </div>
        </div>
      </main>
      <nav class="co-mobile-bottom-nav" :aria-label="t('主导航')">
        <button
          v-for="[key, name, icon] in pages"
          :key="key"
          class="co-mobile-tab-item"
          :class="{ 'is-active': section === key }"
          :aria-current="section === key ? 'page' : undefined"
          :aria-label="t(name)"
          @click="selectPage(key)"
        >
          <span class="co-mobile-tab-icon-wrap">
            <component
              :is="icon"
              :size="20"
              :weight="section === key ? 'fill' : 'regular'"
            />
            <span
              class="co-mobile-tab-live-dot"
              v-if="key === 'running' && running"
            ></span>
          </span>
          <span class="co-mobile-tab-label">{{ t(name) }}</span>
        </button>
      </nav>
    </ALayout>
    <ActivityPane v-if="logs" :covered="popup" @close="logs = false" />
  </ALayout>
</template>
