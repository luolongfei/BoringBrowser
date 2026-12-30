<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import { computed } from "vue";
import {
  Flex as AFlex,
  Input as AInput,
  InputNumber as AInputNumber,
  Switch as ASwitch,
  Select as ASelect,
} from "ant-design-vue";
import { PhCaretDown } from "@phosphor-icons/vue";
import { policies, type Browsing, type Startup } from "./api";
import { t } from "./i18n";
import { parseDiskCacheMiB, parseWindowDimension } from "./editorNumbers";

const props = defineProps<{
  draft: {
    browsing: Browsing;
    invalidImageLimit?: string;
    diskCacheDraft?: string;
    desktopDraft?: [string, string];
    startup: Startup;
    mode: string;
    policy: string;
  };
  savedWindow?: Startup["windowSize"];
  invalid: string;
  disabled: boolean;
}>();
const rememberedWindow = defineModel<[string, string]>("rememberedWindow");
const emit = defineEmits<{ clearError: [] }>();
const temporary = computed(() => props.draft.mode === "temporary");
const desktopSizes: [number, number][] = [
  [1024, 768],
  [1280, 720],
  [1366, 768],
  [1440, 900],
  [1536, 864],
  [1600, 900],
  [1920, 1080],
  [2560, 1440],
  [3840, 2160],
];
// Keep an existing custom size selectable while the draft is open.
const savedWindow = props.savedWindow;
if (
  savedWindow &&
  !desktopSizes.some(([w, h]) => w === savedWindow[0] && h === savedWindow[1])
)
  desktopSizes.unshift([...savedWindow]);
const desktopOptions = computed(() => [
  { value: "system", label: t("跟随系统") },
  ...desktopSizes.map((size) => ({
    value: size.join("x"),
    label: size.join(" × "),
  })),
  { value: "custom", label: t("自定义") },
]);
const desktopSize = computed({
  get: () =>
    props.draft.desktopDraft
      ? "custom"
      : (props.draft.startup.windowSize?.join("x") ?? "system"),
  set(value: string) {
    if (props.disabled) return;
    if (value === "custom") {
      const [w, h] = props.draft.startup.windowSize ?? [1280, 720];
      props.draft.desktopDraft ??= rememberedWindow.value ?? [
        String(w),
        String(h),
      ];
      emit("clearError");
      return;
    }
    delete props.draft.desktopDraft;
    if (value === "system") delete props.draft.startup.windowSize;
    else {
      const size = desktopSizes.find((pair) => pair.join("x") === value);
      if (!size) return;
      props.draft.startup.windowSize = [...size];
    }
    emit("clearError");
  },
});
function editDimension(index: number, value: string) {
  const pair = props.draft.desktopDraft;
  if (props.disabled || !pair) return;
  pair[index] = value;
  rememberedWindow.value = pair;
  emit("clearError");
}
const cache = computed({
  get: () => (temporary.value ? "keep" : (props.draft.startup.cache ?? "keep")),
  set(value: NonNullable<Startup["cache"]>) {
    if (props.disabled || temporary.value) return;
    if (value === "keep") delete props.draft.startup.cache;
    else props.draft.startup.cache = value;
    emit("clearError");
  },
});
const diskCache = computed({
  get: () =>
    props.draft.diskCacheDraft ??
    String(props.draft.browsing.diskCacheMiB ?? ""),
  set(raw: string) {
    if (props.disabled) return;
    if (raw === String(props.draft.browsing.diskCacheMiB ?? ""))
      delete props.draft.diskCacheDraft;
    else props.draft.diskCacheDraft = raw;
    emit("clearError");
  },
});
const invalidCache = computed(
  () =>
    diskCache.value !== "" && parseDiskCacheMiB(diskCache.value) === undefined,
);
const deletesData = computed(
  () =>
    props.draft.startup.clearCookies ||
    cache.value !== "keep" ||
    (!temporary.value && props.draft.startup.clearHistory),
);
const more = computed(() => [
  {
    key: "blockMedia",
    label: t("禁止音视频请求"),
    hint: t("保留其他资源的 HTTP 缓存。"),
  },
  {
    key: "limitAutoplay",
    label: t("限制有声自动播放"),
    hint: t("静音视频仍可自动播放，预加载不受影响。"),
  },
  { key: "muteAudio", label: t("静音") },
  { key: "blockTranslation", label: t("禁止翻译提示"), full: true },
  { key: "blockPasswordPrompt", label: t("禁止保存密码弹窗"), full: true },
  { key: "blockNotifications", label: t("禁止消息通知") },
]);
const clipboard = computed({
  get: () =>
    props.draft.browsing.blockClipboard
      ? "all"
      : props.draft.browsing.blockClipboardRead
        ? "read"
        : "default",
  set(value: string) {
    browsing("blockClipboard", value === "all");
    browsing("blockClipboardRead", value === "read");
  },
});

const maxImageLimit = 2097151;
function parseImageLimit(raw = "") {
  // Ant's default parser strips full-width digits. An empty result means
  // "block all", so accept only an explicit whole number in KiB.
  const text = raw
    .trim()
    .replace(/[！-～]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0));
  const digits = /^(\d+|[1-9]\d{0,2}(?:,\d{3})+)(?:\s*KiB)?$/i.exec(text)?.[1];
  const n = Number(digits?.replaceAll(",", ""));
  return n <= maxImageLimit ? n : NaN;
}
function imageInput(raw: string) {
  if (props.disabled || !props.draft.browsing.blockImages) return;
  props.draft.invalidImageLimit = Number.isNaN(parseImageLimit(raw))
    ? raw
    : undefined;
}
const imageLimit = computed({
  get: () => props.draft.browsing.imageLimitKiB ?? 0,
  set(value: number | null) {
    if (props.disabled || !props.draft.browsing.blockImages) return;
    props.draft.invalidImageLimit = undefined;
    if (value) props.draft.browsing.imageLimitKiB = value;
    else delete props.draft.browsing.imageLimitKiB;
    emit("clearError");
  },
});
function browsing(key: string, on: boolean) {
  if (props.disabled) return;
  if (on) props.draft.browsing[key] = true;
  else {
    delete props.draft.browsing[key];
    if (key === "blockImages") {
      delete props.draft.browsing.imageLimitKiB;
      props.draft.invalidImageLimit = undefined;
    }
  }
  emit("clearError");
}

function startup(
  key: "showHome" | "restoreTabs" | "clearHistory" | "clearCookies",
  on: boolean,
) {
  if (
    props.disabled ||
    (temporary.value && (key === "restoreTabs" || key === "clearHistory"))
  )
    return;
  const settings = props.draft.startup;
  if (on) {
    if (key === "restoreTabs") delete settings.clearHistory;
    if (key === "clearHistory") delete settings.restoreTabs;
    settings[key] = true;
  } else delete settings[key];
  emit("clearError");
}
</script>

<template>
  <div class="common-fields">
    <section class="settings-card">
      <h4>{{ t("浏览与加载") }}</h4>
      <label class="setting">
        <span
          >{{ t("显示本地工作台")
          }}<small>{{ t("无启动网址和可恢复标签页时显示。") }}</small></span
        >
        <ASwitch
          :checked="!!draft.startup.showHome"
          :disabled="disabled"
          @change="startup('showHome', $event === true)"
        />
      </label>
      <label class="setting">
        <span>{{ t("禁止加载图片") }}</span>
        <ASwitch
          :checked="!!draft.browsing.blockImages"
          :disabled="disabled"
          @change="browsing('blockImages', $event === true)"
        />
      </label>
      <template v-if="draft.browsing.blockImages">
        <div class="setting choice">
          <label for="image-limit">{{ t("拦截阈值（KiB）") }}</label>
          <AInputNumber
            id="image-limit"
            v-model:value="imageLimit"
            inputmode="numeric"
            :aria-describedby="
              invalid === 'image-limit'
                ? 'editor-error image-help'
                : 'image-help'
            "
            :aria-invalid="draft.invalidImageLimit !== undefined"
            :status="
              draft.invalidImageLimit !== undefined ? 'error' : undefined
            "
            :parser="parseImageLimit"
            :formatter="
              (value, info) =>
                draft.invalidImageLimit ??
                (info.userTyping ? info.input : String(value))
            "
            :min="0"
            :max="maxImageLimit"
            :precision="0"
            :disabled="disabled"
            @input="imageInput"
          />
        </div>
        <p id="image-help">
          {{ t("0 拦截全部。大于 0 时，拦截声明大小达到阈值的图片。") }}
        </p>
      </template>
      <details class="more">
        <summary>
          <span>{{ t("媒体、提示与剪贴板") }}</span>
          <PhCaretDown aria-hidden="true" :size="14" />
        </summary>
        <label v-for="item in more" :key="item.key" class="setting">
          <span>
            {{ item.label }}
            <small v-if="item.full" class="scope">{{
              t("完整 Chromium")
            }}</small>
            <small v-else-if="item.hint">{{ item.hint }}</small>
          </span>
          <ASwitch
            :checked="!!draft.browsing[item.key]"
            :disabled="disabled"
            @change="browsing(item.key, $event === true)"
          />
        </label>
        <label class="setting choice">
          <span>{{ t("剪贴板权限") }}</span>
          <ASelect
            v-model:value="clipboard"
            :disabled="disabled"
            :aria-label="t('剪贴板权限')"
            :options="[
              { value: 'default', label: t('跟随浏览器') },
              { value: 'read', label: t('禁止读取剪贴板') },
              { value: 'all', label: t('禁止读写剪贴板') },
            ]"
          />
        </label>
      </details>
    </section>

    <AFlex vertical :gap="12" class="settings-stack">
      <section class="settings-card">
        <h4>{{ t("本地数据") }}</h4>
        <p>{{ t("各环境独立存储，不进行云同步。") }}</p>
        <label class="setting">
          <span>
            {{ t("恢复上次标签页") }}
            <small v-if="temporary">{{ t("临时环境不恢复标签页。") }}</small>
            <small v-else>{{
              t(
                "本机仅保存 HTTP(S) 来源和路径，去掉查询参数和片段。启动网址优先，共限 12 页。",
              )
            }}</small>
          </span>
          <ASwitch
            :checked="!temporary && !!draft.startup.restoreTabs"
            :disabled="disabled || temporary"
            @change="startup('restoreTabs', $event === true)"
          />
        </label>
        <p v-if="draft.startup.clearHistory && !temporary">
          {{ t("恢复标签页会关闭历史清理。") }}
        </p>
      </section>

      <details class="settings-card">
        <summary>
          <span>
            {{ t("启动与清理") }}
            <small class="overview">{{ t("缓存、历史与窗口尺寸") }}</small>
          </span>
          <small v-if="deletesData" class="warning">{{
            t("将删除数据")
          }}</small>
          <PhCaretDown aria-hidden="true" :size="15" />
        </summary>
        <p v-if="temporary">
          {{ t("临时环境使用全新目录，无需清理缓存或历史。") }}
        </p>
        <label class="setting choice">
          <span>{{ t("启动时清理缓存") }}</span>
          <ASelect
            v-model:value="cache"
            :aria-label="t('启动时清理缓存')"
            :disabled="disabled || temporary"
            :options="[
              { value: 'keep', label: t('保留缓存') },
              { value: 'resources', label: t('仅资源缓存') },
              { value: 'all', label: t('资源及扩展包缓存') },
            ]"
          />
        </label>
        <label class="setting">
          <span
            >{{ t("清除 Cookie")
            }}<small>{{
              t("启动时删除已有 Cookie，可能需要重新登录。")
            }}</small></span
          >
          <ASwitch
            :checked="!!draft.startup.clearCookies"
            :disabled="disabled"
            @change="startup('clearCookies', $event === true)"
          />
        </label>
        <label class="setting">
          <span>
            {{ t("清除浏览历史") }}
            <small>{{
              t("关闭标签恢复，保存时移除已存标签地址，启动时删除浏览历史。")
            }}</small>
          </span>
          <ASwitch
            :checked="!temporary && !!draft.startup.clearHistory"
            :disabled="disabled || temporary"
            @change="startup('clearHistory', $event === true)"
          />
        </label>
        <label class="setting choice">
          <span>
            {{ t("测试视口") }}
            <small v-if="draft.policy === 'auto'">{{
              t("仅临时环境在每次启动时随机选择尺寸。")
            }}</small>
          </span>
          <ASelect
            v-model:value="draft.policy"
            :disabled="disabled"
            :aria-label="t('测试视口')"
            :options="
              Object.entries(policies).map(([value, key]) => ({
                value,
                label: t(key),
              }))
            "
            @change="emit('clearError')"
          />
        </label>
        <div class="setting choice">
          <label for="desktop-window-size">
            {{ t("桌面窗口尺寸") }}
            <small id="desktop-window-help">{{
              t("仅设置本机桌面窗口的初始大小，不影响测试视口。")
            }}</small>
          </label>
          <ASelect
            id="desktop-window-size"
            v-model:value="desktopSize"
            :aria-label="t('桌面窗口尺寸')"
            aria-describedby="desktop-window-help"
            :disabled="disabled"
            :virtual="false"
            :options="desktopOptions"
          />
        </div>
        <div v-if="draft.desktopDraft" class="window-pair">
          <label
            v-for="(field, i) in ['width', 'height']"
            :key="field"
            :for="'desktop-' + field"
          >
            {{ i === 0 ? t("窗口宽度（px）") : t("窗口高度（px）") }}
            <AInput
              :id="'desktop-' + field"
              :value="draft.desktopDraft[i]"
              :disabled="disabled"
              inputmode="numeric"
              :placeholder="i === 0 ? '500–8192' : '200–8192'"
              :aria-invalid="
                Number.isNaN(parseWindowDimension(draft.desktopDraft[i], i))
              "
              :status="
                Number.isNaN(parseWindowDimension(draft.desktopDraft[i], i))
                  ? 'error'
                  : undefined
              "
              :aria-describedby="
                invalid === 'desktop-' + field
                  ? 'editor-error desktop-window-help'
                  : 'desktop-window-help'
              "
              @update:value="editDimension(i, $event)"
            />
          </label>
        </div>
      </details>

      <details class="settings-card">
        <summary>
          <span>
            {{ t("性能与兼容") }}
            <small class="overview">{{
              t("硬件加速、省内存与磁盘缓存")
            }}</small>
          </span>
          <PhCaretDown aria-hidden="true" :size="15" />
        </summary>
        <label class="setting">
          <span
            >{{ t("使用硬件加速")
            }}<small>{{ t("允许浏览器使用可用的 GPU。") }}</small></span
          >
          <ASwitch
            :checked="!draft.browsing.disableGpu"
            :disabled="disabled"
            @change="browsing('disableGpu', $event !== true)"
          />
        </label>
        <label class="setting">
          <span>
            {{ t("省内存模式") }}
            <small class="scope">{{ t("完整 Chromium") }}</small>
            <small>{{ t("释放闲置标签页占用的内存。") }}</small>
          </span>
          <ASwitch
            :checked="!!draft.browsing.memorySaver"
            :disabled="disabled"
            @change="browsing('memorySaver', $event === true)"
          />
        </label>
        <div class="setting cache-size">
          <label for="disk-cache-mib">{{ t("磁盘缓存建议值") }}</label>
          <AInput
            id="disk-cache-mib"
            v-model:value="diskCache"
            :disabled="disabled"
            inputmode="numeric"
            :placeholder="t('默认设置')"
            addon-after="MiB"
            allow-clear
            :aria-describedby="
              invalid === 'disk-cache-mib' ? 'editor-error' : 'disk-cache-help'
            "
            :aria-invalid="invalidCache"
            :status="invalidCache ? 'error' : undefined"
          />
          <small id="disk-cache-help" :class="{ warning: invalidCache }">
            {{
              invalidCache
                ? t("请输入 1–2047 的整数。")
                : t("仅适用于完整 Chromium，实际占用可能更高。")
            }}
          </small>
        </div>
      </details>
    </AFlex>
  </div>
</template>

<style scoped>
.setting.cache-size {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 4px;
}
.cache-size .warning {
  color: var(--co-danger-text);
}
.window-pair {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  padding-bottom: 10px;
}
.window-pair label {
  display: grid;
  align-content: space-between;
  gap: 4px;
  color: var(--co-secondary-text);
  font-size: 12px;
}
@container (max-width: 222px) {
  .window-pair {
    grid-template-columns: 1fr;
  }
}

.common-fields {
  display: grid;
  grid-template-columns: repeat(
    auto-fit,
    minmax(min(100%, max(292px, 48%)), 1fr)
  );
  align-items: start;
  gap: 12px;
}
.settings-stack {
  min-width: 0;
}
.settings-card {
  container-type: inline-size;
  padding: 0 14px 4px;
  border: 1px solid var(--co-border);
  border-radius: var(--co-radius-md);
  background: var(--co-surface);
  min-width: 0;
  overflow-wrap: anywhere;
}
.settings-card > h4,
.settings-card > summary {
  margin: 0;
  padding: 12px 0 8px;
  font-size: 14px;
  font-weight: 600;
  color: var(--co-text);
}
summary,
.setting {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
summary {
  cursor: pointer;
  list-style: none;
  min-height: 36px;
}
summary::-webkit-details-marker {
  display: none;
}
summary:focus-visible,
.setting :deep(.ant-switch:focus-visible) {
  outline: 2px solid var(--co-focus);
  outline-offset: 2px;
}
summary svg {
  flex: none;
  color: var(--co-muted);
  transition: transform 0.16s;
}
details[open] > summary svg {
  transform: rotate(180deg);
}
.more > summary {
  justify-content: center;
  color: var(--co-accent-strong);
  font-size: 13px;
  border-top: 1px solid var(--co-border-secondary);
}
details[open] > summary .overview {
  display: none;
}
.setting {
  min-height: 44px;
  padding-block: 9px;
  color: var(--co-text);
  line-height: 1.45;
  font-size: 13px;
}
.setting + .setting {
  border-top: 1px solid var(--co-border-secondary);
}
.setting :deep(.ant-switch) {
  flex: none;
}
.setting small,
.overview,
.settings-card p,
.warning {
  display: block;
  margin: 3px 0 0;
  color: var(--co-muted);
  font-size: 12px;
  font-weight: 400;
  line-height: 1.5;
}
.settings-card p {
  margin-block: 0 7px;
}
.setting .scope {
  color: var(--co-accent-strong);
}
.warning {
  margin: 0 0 0 auto;
  color: var(--co-warning-text);
}
.choice .ant-input-number {
  width: 116px;
  max-width: 100%;
}
.choice .ant-select {
  flex: 0 0 54%;
  width: 54%;
  font-size: 13px;
  min-width: 0;
  text-overflow: ellipsis;
}
.setting:has(:disabled) {
  color: var(--co-muted);
}
@container (max-width: 360px) {
  .choice {
    align-items: stretch;
    flex-direction: column;
    gap: 6px;
  }
  .choice .ant-select,
  .choice .ant-input-number {
    width: 100%;
    flex: none;
  }
}
</style>
