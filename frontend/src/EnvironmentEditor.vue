<script setup lang="ts">
import { computed, nextTick, ref } from "vue";
import {
  Button as AButton,
  Input as AInput,
  Textarea as ATextarea,
} from "ant-design-vue";
import {
  PhArrowCounterClockwise,
  PhShuffle,
  PhCheckCircle,
  PhInfo,
  PhWarningCircle,
} from "@phosphor-icons/vue";
import {
  api,
  ApiError,
  modes,
  policies,
  type Env,
  type Group,
  type Mode,
  type Policy,
  type WebPreferences,
} from "./api";
import { themeOptions } from "./appearance";
import { t } from "./i18n";
import PanelDrawer from "./PanelDrawer.vue";

const props = defineProps<{ selected?: Env; groups: Group[]; group: string }>();
const emit = defineEmits<{ dismiss: []; saved: [] }>();
const operation = ref<"save" | "preview">();
const loading = computed(() => Boolean(operation.value));
const error = ref("");
const invalid = ref("");
function preferences(e?: Env): WebPreferences {
  return {
    locale: e?.locale ?? "",
    timezoneId: e?.timezoneId ?? "",
    colorScheme: e?.colorScheme ?? "system",
    reducedMotion: e?.reducedMotion ?? "system",
  };
}
const preferenceErrors: Record<string, keyof WebPreferences> = {
  invalid_locale: "locale",
  invalid_timezone: "timezoneId",
  invalid_color_scheme: "colorScheme",
  invalid_reduced_motion: "reducedMotion",
  invalid_preferences: "locale",
};

function makeDraft(e?: Env) {
  return {
    ...preferences(e),
    name: e?.name || "",
    groupId: e?.groupId || props.group || "default",
    mode: e?.mode ?? ("persistent" as Mode),
    policy: e?.policy ?? ("auto" as Policy),
    remark: e?.remark || "",
    urls: e?.urls.join("\n") || "",
    server: e?.proxy?.server || "",
    user: "",
    pass: "",
    size: e ? [...e.size] : [1280, 720],
    keep: true,
  };
}
const draft = ref(makeDraft(props.selected));
const tabs = ["基础设置", "代理设置", "窗口尺寸", "网页偏好"] as const;
const shortTabs = ["基础", "代理", "尺寸", "偏好"] as const;
const tab = ref<(typeof tabs)[number]>("基础设置");
const tabBar = ref<HTMLElement>();
const languages = {
  "zh-CN": "简体中文",
  "zh-TW": "繁体中文",
  "en-US": "英语（美国）",
  "en-GB": "英语（英国）",
  "ja-JP": "日语",
  "ko-KR": "韩语",
  "fr-FR": "法语",
  "de-DE": "德语",
};
const commonZones = [
  "UTC",
  "Asia/Shanghai",
  "Asia/Tokyo",
  "Europe/London",
  "America/New_York",
];
const allZones = computed(() =>
  Intl.supportedValuesOf
    ? ["UTC", ...Intl.supportedValuesOf("timeZone")]
    : commonZones,
);
const timeZones = computed(() => {
  const query = draft.value.timezoneId.trim().toLowerCase();
  if (!query) return commonZones;
  return allZones.value
    .filter((zone) => zone.toLowerCase().includes(query))
    .slice(0, 20);
});
const effective = computed(() =>
  draft.value.policy === "auto"
    ? draft.value.mode === "temporary"
      ? "random"
      : "fixed"
    : draft.value.policy,
);

function tabKey(event: KeyboardEvent) {
  if (
    event.altKey ||
    event.ctrlKey ||
    event.metaKey ||
    event.shiftKey ||
    loading.value
  )
    return;
  const buttons = [
    ...(event.currentTarget as HTMLElement).querySelectorAll("button"),
  ];
  const current = buttons.indexOf(event.target as HTMLButtonElement);
  if (current < 0) return;
  const destinations: Record<string, number | undefined> = {
    ArrowLeft: (current + tabs.length - 1) % tabs.length,
    ArrowRight: (current + 1) % tabs.length,
    Home: 0,
    End: tabs.length - 1,
  };
  const target = destinations[event.key];
  if (target === undefined) return;
  event.preventDefault();
  tab.value = tabs[target];
  buttons[target].focus();
}
function fieldState(id: string, hint?: string) {
  const bad = invalid.value === id;
  return {
    "aria-invalid": bad,
    "aria-describedby": bad ? "editor-error" : hint,
  };
}
async function report(message: string, index?: number, field?: string) {
  if (index !== undefined) tab.value = tabs[index];
  error.value = message;
  invalid.value = field || "";
  await nextTick();
  tabBar.value
    ?.querySelector('[aria-pressed="true"]')
    ?.scrollIntoView({ block: "nearest", inline: "nearest" });
  document.getElementById(field || "editor-error")?.focus();
}
function clearError() {
  error.value = invalid.value = "";
}
function resetPreferences() {
  Object.assign(draft.value, preferences());
  clearError();
}
function resetProxy(restore: boolean) {
  Object.assign(draft.value, {
    server: restore ? (props.selected?.proxy?.server ?? "") : "",
    user: "",
    pass: "",
    keep: restore,
  });
  clearError();
}
async function randomize() {
  if (loading.value) return;
  clearError();
  operation.value = "preview";
  try {
    draft.value.size = (await api<{ size: number[] }>("v1/preview")).size;
  } catch (err) {
    await report((err as Error).message);
  } finally {
    operation.value = undefined;
  }
}
async function save() {
  if (loading.value) return;
  clearError();
  const {
    name,
    groupId,
    policy,
    mode,
    size,
    remark,
    urls,
    server,
    user,
    pass,
    keep,
  } = draft.value;
  const addresses = urls.trim() ? urls.trim().split(/\s+/) : [];
  if (!name.trim()) return report(t("请填写环境名称。"), 0, "env-name");
  if (addresses.length > 12)
    return report(t("最多填写 12 个启动网址。"), 0, "urls");
  if (!server.trim() && (user || pass))
    return report(t("请填写代理地址，或移除用户名和密码。"), 1, "server");
  if (Boolean(user) !== Boolean(pass))
    return report(
      new ApiError("invalid_proxy_credentials").message,
      1,
      user ? "pass" : "user",
    );
  const bad = size.findIndex(
    (n) => !Number.isInteger(n) || n < 320 || n > 4096,
  );
  if (bad >= 0)
    return report(
      new ApiError("invalid_size").message,
      2,
      bad === 0 ? "width" : "height",
    );
  const fields: Record<string, unknown> = {
    name: name.trim(),
    groupId,
    policy,
    mode,
    size,
    remark,
    urls: addresses,
  };
  if (props.selected) fields.id = props.selected.id;
  // Omit untouched preferences, including defaults absent on older profiles.
  const saved = preferences(props.selected);
  for (const key of Object.keys(saved) as (keyof WebPreferences)[]) {
    const value = draft.value[key].trim();
    if (!props.selected || value !== saved[key]) fields[key] = value;
  }
  if (!keep || !props.selected?.proxy)
    fields.proxy = server.trim()
      ? { server: server.trim(), username: user, password: pass }
      : null;

  operation.value = "save";
  try {
    await api(
      "v1/environments/" + (props.selected ? "edit" : "create"),
      fields,
    );
    emit("saved");
  } catch (err) {
    if (err instanceof ApiError) {
      if (preferenceErrors[err.code])
        return report(err.message, 3, preferenceErrors[err.code]);
      if (err.code === "invalid_url") return report(err.message, 0, "urls");
      if (
        err.code === "invalid_proxy" ||
        err.code === "invalid_proxy_credentials"
      )
        return report(
          err.message,
          1,
          err.code === "invalid_proxy" ? "server" : "user",
        );
      if (err.code === "group_forbidden")
        return report(err.message, 0, "env-group");
    }
    await report((err as Error).message);
  } finally {
    operation.value = undefined;
  }
}
</script>
<template>
  <PanelDrawer
    kind="edit"
    :title="selected ? t('编辑环境') : t('新建环境')"
    :busy="loading"
    @dismiss="emit('dismiss')"
  >
    <form
      id="bb-editor"
      class="editor-form"
      @submit.prevent="save"
      @input="clearError"
      novalidate
    >
      <nav
        ref="tabBar"
        class="tabs segmented"
        data-co-no-drawer-swipe="true"
        :aria-label="t('环境设置')"
        @keydown="tabKey"
      >
        <AButton
          v-for="(name, index) in tabs"
          :key="name"
          type="text"
          html-type="button"
          :disabled="loading"
          :aria-pressed="tab === name"
          :aria-label="t(name)"
          @click="tab = name"
        >
          <span class="tab-full">{{ t(name) }}</span>
          <span class="tab-short">{{ t(shortTabs[index]) }}</span>
        </AButton>
      </nav>
      <p
        v-if="error"
        id="editor-error"
        tabindex="-1"
        class="alert"
        role="alert"
      >
        <PhWarningCircle aria-hidden="true" />{{ error }}
      </p>
      <fieldset :disabled="loading">
        <div v-if="tab === '基础设置'" class="fields">
          <div class="preference">
            <label for="env-name">{{ t("环境名称") }}</label>
            <AInput
              id="env-name"
              v-model:value="draft.name"
              v-bind="fieldState('env-name')"
              :placeholder="t('例如，网页回归测试')"
              :maxlength="100"
              required
              autofocus
            />
          </div>
          <div class="preference">
            <label for="env-group">{{ t("分组") }}</label>
            <select
              id="env-group"
              v-model="draft.groupId"
              v-bind="fieldState('env-group')"
            >
              <option v-for="g in groups" :key="g.id" :value="g.id">
                {{
                  g.id === "default" && g.groupName === "未分组"
                    ? t("未分组")
                    : g.groupName
                }}
              </option>
            </select>
          </div>
          <div class="preference full">
            <label for="env-mode">{{ t("生命周期") }}</label>
            <select id="env-mode" v-model="draft.mode">
              <option v-for="(name, key) in modes" :key="key" :value="key">
                {{ t(name) }}
              </option>
            </select>
          </div>
          <div class="preference full">
            <label for="urls">{{ t("启动网址") }}</label>
            <ATextarea
              id="urls"
              v-model:value="draft.urls"
              v-bind="fieldState('urls')"
              :rows="3"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="t('每行一个 HTTP 或 HTTPS 网址，最多 12 个')"
            />
          </div>
          <div class="preference full">
            <label for="env-remark">{{ t("备注") }}</label>
            <ATextarea
              id="env-remark"
              v-model:value="draft.remark"
              :maxlength="4096"
              :rows="2"
            />
          </div>
        </div>

        <div v-else-if="tab === '代理设置'" class="fields">
          <div class="preference full">
            <label for="server">{{ t("代理地址") }}</label>
            <AInput
              id="server"
              v-model:value="draft.server"
              v-bind="fieldState('server', 'proxy-help')"
              autocomplete="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="t('http://host:port 或 socks5://host:port')"
              @input="draft.keep = false"
            />
          </div>
          <div class="preference">
            <label for="user">{{ t("代理用户名") }}</label>
            <AInput
              id="user"
              v-model:value="draft.user"
              v-bind="fieldState('user', 'proxy-help')"
              autocomplete="off"
              autocapitalize="none"
              spellcheck="false"
              @input="draft.keep = false"
            />
          </div>
          <div class="preference">
            <label for="pass">{{ t("代理密码") }}</label>
            <AInput
              id="pass"
              v-model:value="draft.pass"
              v-bind="fieldState('pass', 'proxy-help')"
              type="password"
              autocomplete="new-password"
              @input="draft.keep = false"
            />
          </div>
          <p id="proxy-help" class="note full">
            <PhInfo aria-hidden="true" />
            {{
              selected?.proxy?.authenticated && draft.keep
                ? t("已保存认证信息。更换代理时请重新输入用户名和密码。")
                : t("代理地址留空时直连。用户名和密码需同时填写。")
            }}
          </p>
          <div class="proxy-actions full">
            <AButton
              v-if="selected?.proxy && !draft.keep"
              type="link"
              size="small"
              html-type="button"
              @click="resetProxy(true)"
            >
              <template #icon
                ><PhArrowCounterClockwise aria-hidden="true"
              /></template>
              {{ t("恢复已保存的代理") }}
            </AButton>
            <AButton
              v-if="draft.server || draft.user || draft.pass"
              type="link"
              size="small"
              html-type="button"
              danger
              @click="resetProxy(false)"
            >
              {{ t("清空代理") }}
            </AButton>
          </div>
        </div>

        <div v-else-if="tab === '窗口尺寸'" class="fields">
          <div class="preference full">
            <label for="env-policy">{{ t("启动策略") }}</label>
            <select id="env-policy" v-model="draft.policy">
              <option v-for="(name, key) in policies" :key="key" :value="key">
                {{ t(name) }}
              </option>
            </select>
          </div>
          <p class="note full" aria-live="polite">
            <PhCheckCircle aria-hidden="true" />
            <span
              >{{ t(modes[draft.mode]) }} · {{ t(policies[effective]) }} ·
              {{ t("只调整测试视口。") }}</span
            >
          </p>
          <div class="preference">
            <label for="width">{{ t("固定宽度（px）") }}</label>
            <input
              id="width"
              v-model.number="draft.size[0]"
              v-bind="fieldState('width')"
              type="number"
              inputmode="numeric"
              min="320"
              max="4096"
            />
          </div>
          <div class="preference">
            <label for="height">{{ t("固定高度（px）") }}</label>
            <input
              id="height"
              v-model.number="draft.size[1]"
              v-bind="fieldState('height')"
              type="number"
              inputmode="numeric"
              min="320"
              max="4096"
            />
          </div>
          <AButton
            class="full editor-action"
            html-type="button"
            :loading="operation === 'preview'"
            @click="randomize"
          >
            <template #icon><PhShuffle aria-hidden="true" /></template>
            {{ t("一键随机生成窗口尺寸") }}
          </AButton>
          <p class="full size-info">
            {{
              t(
                "固定模式使用此尺寸。随机模式在启动时选择尺寸，重连时保持不变。",
              )
            }}
          </p>
        </div>

        <div v-else class="fields">
          <div class="preference">
            <label for="locale">{{ t("语言和地区") }}</label>
            <AInput
              id="locale"
              v-model:value="draft.locale"
              v-bind="fieldState('locale', 'region-help')"
              list="locales"
              autocomplete="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="t('如 zh-CN 或 en-US')"
            />
            <datalist id="locales">
              <option
                v-for="(name, value) in languages"
                :key="value"
                :value="value"
              >
                {{ t(name) }}
              </option>
            </datalist>
          </div>
          <div class="preference">
            <label for="timezoneId">{{ t("时区（IANA）") }}</label>
            <AInput
              id="timezoneId"
              v-model:value="draft.timezoneId"
              v-bind="fieldState('timezoneId', 'region-help')"
              list="time-zones"
              :maxlength="128"
              autocomplete="off"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="t('如 Asia/Shanghai')"
            />
            <datalist id="time-zones">
              <option v-for="zone in timeZones" :key="zone" :value="zone" />
            </datalist>
          </div>
          <div class="preference">
            <label for="colorScheme">{{ t("网页配色") }}</label>
            <select
              id="colorScheme"
              v-model="draft.colorScheme"
              v-bind="fieldState('colorScheme')"
            >
              <option
                v-for="[value, label] in themeOptions"
                :key="value"
                :value="value"
              >
                {{ t(label) }}
              </option>
            </select>
          </div>
          <div class="preference">
            <label for="reducedMotion">{{ t("动态效果") }}</label>
            <select
              id="reducedMotion"
              v-model="draft.reducedMotion"
              v-bind="fieldState('reducedMotion')"
            >
              <option value="system">{{ t("跟随系统") }}</option>
              <option value="reduce">{{ t("减少动态效果") }}</option>
              <option value="no-preference">{{ t("无偏好") }}</option>
            </select>
          </div>
          <p id="region-help" class="note full">
            <PhInfo aria-hidden="true" />{{
              t("留空时跟随浏览器所在系统，下次启动生效。")
            }}
          </p>
          <AButton
            class="full editor-action"
            html-type="button"
            @click="resetPreferences"
          >
            <template #icon
              ><PhArrowCounterClockwise aria-hidden="true"
            /></template>
            {{ t("恢复网页偏好默认值") }}
          </AButton>
        </div>
      </fieldset>
    </form>
    <template #footer="{ dismiss }">
      <div class="actions">
        <AButton html-type="button" :disabled="loading" @click="dismiss">
          {{ t("取消") }}
        </AButton>
        <AButton
          type="primary"
          html-type="submit"
          form="bb-editor"
          :disabled="operation === 'preview'"
          :loading="operation === 'save'"
        >
          {{ t("保存环境") }}
        </AButton>
      </div>
    </template>
  </PanelDrawer>
</template>

<style scoped>
.editor-form fieldset {
  margin: 0;
  padding: 0;
  min-inline-size: 0;
  border: 0;
}
.editor-form .tabs {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 4px;
  padding: 4px;
  margin-block-end: 20px;
  background: var(--co-subpill-track);
  border: 1px solid var(--co-border-secondary);
  border-radius: var(--co-radius-pill);
}
.editor-form .tabs button {
  height: auto;
  min-height: 34px;
  border: 0;
  padding: 6px 4px;
  border-radius: var(--co-radius-pill);
  color: var(--co-secondary-text);
  background: transparent;
  font-size: 13.5px;
  font-weight: 500;
  line-height: 1.2;
  white-space: normal;
}
.editor-form .tabs .tab-short {
  display: none;
}
.editor-form .tabs button:hover {
  background: var(--co-hover);
  color: var(--co-text);
}
.editor-form .tabs button[aria-pressed="true"] {
  color: var(--co-subpill-active-text);
  background: var(--co-subpill-active-bg);
  box-shadow:
    0 0 0 1px var(--co-subpill-active-border),
    var(--co-subpill-active-shadow);
  font-weight: 600;
}
.editor-form .fields {
  gap: 16px 14px;
}
.editor-form .preference {
  align-content: start;
  gap: 6px;
}
.preference label {
  color: var(--co-secondary-text);
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1.4;
}
.preference :is(input, textarea, select) {
  min-width: 0;
  width: 100%;
  color: var(--co-text);
  background: var(--co-input-bg);
  border: 1px solid var(--co-border);
  border-radius: var(--co-radius);
  padding: 7px 11px;
  line-height: 1.5;
  font-size: 14px;
}
.preference :is(input, select) {
  height: 38px;
}
.preference :is(input, textarea, select):hover {
  border-color: var(--co-accent);
}
.preference :is(input, textarea, select):focus {
  background: var(--co-surface);
  border-color: var(--co-focus);
  box-shadow: 0 0 0 3px var(--co-focus-ring);
  outline: none;
}
.preference [aria-invalid="true"] {
  border-color: var(--co-danger);
}
.preference [aria-invalid="true"]:focus {
  border-color: var(--co-danger);
  box-shadow: 0 0 0 3px var(--co-danger-bg);
}
.editor-action {
  justify-self: start;
  height: auto;
  min-height: 36px;
  white-space: normal;
}
.proxy-actions {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  justify-content: space-between;
  border-top: 1px dashed var(--co-border-secondary);
  padding-top: 10px;
}
.proxy-actions:empty {
  display: none;
}
.proxy-actions button {
  padding-inline: 0;
}
.proxy-actions .ant-btn-dangerous {
  margin-inline-start: auto;
}
.editor-form .size-info {
  color: var(--co-muted);
  font-size: 12.5px;
}
@media (max-width: 540px) {
  .editor-form .tabs {
    display: flex;
    gap: 2px;
    padding: 3px;
    overflow-x: auto;
    scrollbar-width: none;
    margin-block-end: 16px;
  }
  .editor-form .tabs button {
    flex: 1 0 auto;
    min-height: 38px;
    padding: 5px clamp(5px, 2.4vw, 11px);
    font-size: 13px;
    white-space: nowrap;
  }
  .editor-form .fields {
    gap: 14px;
  }
  .editor-action {
    justify-self: stretch;
  }
}
@media (max-width: 440px) {
  .editor-form .tabs {
    display: grid;
  }
  .editor-form .tabs button {
    padding-inline: 2px;
    min-width: 0;
  }
  .editor-form .tabs .tab-full {
    display: none;
  }
  .editor-form .tabs .tab-short {
    display: inline;
  }
}
</style>
