<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from "vue";
import {
  Button as AButton,
  Input as AInput,
  InputNumber as AInputNumber,
  Select as ASelect,
  Textarea as ATextarea,
  Switch as ASwitch,
} from "ant-design-vue";
import {
  PhArrowCounterClockwise,
  PhCheckCircle,
  PhCopy,
  PhInfo,
  PhPlus,
  PhShuffle,
  PhWarningCircle,
} from "@phosphor-icons/vue";
import {
  api,
  ApiError,
  modes,
  policies,
  type Account,
  type Browsing,
  type Env,
  type Group,
  type NamedProxy,
  type Mode,
  type Policy,
  type Tag,
  type Startup,
  type WebPreferences,
} from "./api";
import { themeOptions } from "./appearance";
import { t } from "./i18n";
import { notify } from "./toasts";
import PanelDrawer from "./PanelDrawer.vue";
import AccountFields from "./AccountFields.vue";
import ProfileTags from "./ProfileTags.vue";
import ProxyFields from "./ProxyFields.vue";
import CookieFields from "./CookieFields.vue";
import CommonFields from "./CommonFields.vue";
import {
  newProxyDraft,
  proxySelection,
  selectedProxyId,
  validateProxyDraft,
} from "./proxyFields";
import { cookiePayload } from "./cookieFields";

const props = defineProps<{
  selected?: Env;
  groups: Group[];
  group: string;
  profiles: Env[];
}>();
const masked = defineModel<boolean>("masked", { required: true });
const emit = defineEmits<{ dismiss: []; saved: [] }>();
const operation = ref<"save" | "preview" | "check">();
const loading = computed(() => Boolean(operation.value));
const error = ref("");
const invalid = ref("");
const proxyResult = ref("");
const fallbackId = ref(false);
const proxyFields = ref<InstanceType<typeof ProxyFields>>();
const cookieFields = ref<InstanceType<typeof CookieFields>>();
const metaReady = ref(false);
const meta = ref<{
  tags: Tag[];
  proxies: NamedProxy[];
  system: string;
  arch: string;
  canCheckProxy: boolean;
}>({ tags: [], proxies: [], system: "", arch: "", canCheckProxy: false });
const controller = new AbortController();
onMounted(async () => {
  try {
    const data = await api<typeof meta.value>(
      "v1/editor",
      {},
      controller.signal,
    );
    meta.value = { ...data, proxies: data.proxies ?? [] };
    metaReady.value = true;
  } catch (e) {
    if (!controller.signal.aborted) error.value = (e as Error).message;
  }
});
onBeforeUnmount(() => controller.abort());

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
    tags: [...(e?.tags || [])],
    mode: e?.mode ?? ("persistent" as Mode),
    policy: e?.policy ?? ("auto" as Policy),
    remark: e?.remark || "",
    urls: e?.urls.join("\n") || "",
    ...newProxyDraft(e?.proxy?.server),
    size: e ? [...e.size] : [1280, 720],
    platform: e?.platform ?? "",
    account: {} as Account,
    accountMode: "keep" as "keep" | "replace" | "clear",
    startup: { ...(e?.startup ?? {}) } as Startup,
    browsing: { ...(e?.browsing ?? {}) } as Browsing,
    invalidImageLimit: undefined as string | undefined,
    cookieRows: [{ text: "", hostname: "" }],
    clearCookies: false,
  };
}
const draft = ref(makeDraft(props.selected));
const original = JSON.stringify(draft.value);
const dirty = computed(() => JSON.stringify(draft.value) !== original);
const tabs = [
  "基础设置",
  "Cookie",
  "代理设置",
  "常用设置",
  "指纹设置",
] as const;
const shortTabs = ["基础", "Cookie", "代理", "常用", "偏好"] as const;
const tab = ref(0);
const scroller = ref<HTMLElement>();
const presetSizes = [
  [1280, 720],
  [1366, 768],
  [1440, 900],
  [1536, 864],
  [1600, 900],
  [1920, 1080],
  [768, 1024],
  [390, 844],
  [412, 915],
];
const quick = computed(() => draft.value.size.join("x"));

const sites = computed(() => [
  ...new Set(props.profiles.map((e) => e.platform).filter(Boolean)),
]);
const seconds = computed({
  get: () => (draft.value.startup.waitMs ?? 0) / 1000,
  set: (value: number) => {
    if (value == null || !value) delete draft.value.startup.waitMs;
    else draft.value.startup.waitMs = Math.round(Number(value) * 1000);
  },
});
const permissions = computed(() => [
  ["blockLocation", t("禁止获取位置")],
  ["blockCamera", t("禁止使用摄像头")],
  ["blockMicrophone", t("禁止使用麦克风")],
  ["doNotTrack", t("发送 Do Not Track 请求")],
]);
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
watch(masked, async (value) => {
  fallbackId.value = false;
  if (!value) {
    await nextTick();
    jump(tab.value);
  }
});
function setPreset(value: unknown) {
  const size = String(value);
  if (size) draft.value.size = size.split("x").map(Number);
  clearError();
}
function navigateOnScroll() {
  const root = scroller.value;
  if (!root) return;
  const top = root.getBoundingClientRect().top;
  const sections = [...root.querySelectorAll<HTMLElement>("[data-section]")];
  const current = sections.reduce(
    (active, s, i) => (s.getBoundingClientRect().top <= top + 42 ? i : active),
    0,
  );
  if (
    root.scrollTop > 0 &&
    Math.abs(root.scrollHeight - root.scrollTop - root.clientHeight) < 2
  )
    tab.value = tabs.length - 1;
  else if (current !== tab.value) tab.value = current;
}
function jump(index: number) {
  tab.value = index;
  const root = scroller.value;
  const area = root?.querySelector<HTMLElement>(
    '[data-section="' + index + '"]',
  );
  if (root && area)
    root.scrollTop +=
      area.getBoundingClientRect().top - root.getBoundingClientRect().top - 4;
}
function tabKey(e: KeyboardEvent) {
  if (e.altKey || e.ctrlKey || e.metaKey || e.isComposing) return;
  const nodes = [
    ...(e.currentTarget as HTMLElement).querySelectorAll("button"),
  ];
  const i = nodes.indexOf(e.target as HTMLButtonElement);
  const next = (i + 1) % tabs.length,
    prev = (i + tabs.length - 1) % tabs.length;
  const map: Record<string, number> = {
    Home: 0,
    End: tabs.length - 1,
    ArrowLeft: prev,
    ArrowUp: prev,
    ArrowDown: next,
    ArrowRight: next,
  };
  if (map[e.key] === undefined || i < 0) return;
  e.preventDefault();
  jump(map[e.key]);
  nodes[map[e.key]].focus();
}
function fieldState(id: string, hint?: string) {
  const bad = invalid.value === id;
  return {
    "aria-invalid": bad,
    "aria-describedby": bad ? "editor-error" : hint,
  };
}

async function report(message: string, index?: number, field?: string) {
  error.value = message;
  invalid.value = field || "";
  await nextTick();
  if (index !== undefined) jump(index);
  if (field) document.getElementById(field)?.focus();
  else if (index === undefined)
    document.getElementById("editor-error")?.focus();
}
function clearError() {
  error.value = invalid.value = proxyResult.value = "";
}
function resetPreferences() {
  Object.assign(draft.value, preferences());
  clearError();
}
async function addLine() {
  if (draft.value.urls.trim().split(/\s+/).length >= 12)
    return report(t("最多填写 12 个启动网址。"), 0, "urls");
  if (draft.value.urls && !draft.value.urls.endsWith("\n"))
    draft.value.urls += "\n";
  await nextTick();
  const field = document.querySelector<HTMLTextAreaElement>("#urls");
  if (!field) return;
  field.focus();
  field.selectionStart = field.selectionEnd = field.value.length;
  field.scrollTop = field.scrollHeight;
}
async function copyId() {
  if (!props.selected) return;
  try {
    await navigator.clipboard.writeText(props.selected.id);
    notify(t("已复制环境 ID"));
  } catch {
    fallbackId.value = true;
    await nextTick();
    document.querySelector<HTMLInputElement>("#editor-id")?.select();
  }
}
async function randomize() {
  if (loading.value || masked.value) return;
  clearError();
  operation.value = "preview";
  try {
    draft.value.size = (
      await api<{ size: number[] }>("v1/preview", {}, controller.signal)
    ).size;
    draft.value.policy = "fixed";
    await nextTick();
    jump(4);
    document.querySelector("#width")?.scrollIntoView({ block: "center" });
  } catch (err) {
    await report((err as Error).message);
  } finally {
    operation.value = undefined;
  }
}
function dropDeletedRoute() {
  const id = selectedProxyId(draft.value);
  meta.value.proxies = meta.value.proxies.filter((item) => item.id !== id);
}
async function checkProxy() {
  if (loading.value || masked.value) return;
  clearError();
  const issue =
    proxyFields.value?.validate() ?? validateProxyDraft(draft.value)?.message;
  if (issue) return report(t(issue), 2);
  if (!meta.value.canCheckProxy)
    return report(t("需先配置自有检测地址 BB_PROXY_CHECK_URL。"), 2);
  operation.value = "check";
  try {
    const opts =
      props.selected && draft.value.keep
        ? { id: props.selected.id, revision: props.selected.revision }
        : proxySelection(draft.value);
    const { elapsedMs } = await api<{ elapsedMs: number }>(
      "v1/proxy/check",
      opts,
      controller.signal,
    );
    proxyResult.value = t("连接成功，耗时 {n} 毫秒。", {
      n: Math.round(elapsedMs),
    });
  } catch (e) {
    if (e instanceof ApiError && e.code === "proxy_missing") dropDeletedRoute();
    await report((e as Error).message, 2);
  } finally {
    operation.value = undefined;
  }
}
async function save() {
  if (loading.value || masked.value) return;
  clearError();
  const {
    name,
    groupId,
    tags,
    policy,
    mode,
    size,
    remark,
    urls,
    keep,
    platform,
    account,
    accountMode,
    clearCookies,
    cookieRows,
    browsing,
    startup,
  } = draft.value;
  const addresses = urls.trim() ? urls.trim().split(/\s+/) : [];
  if (!name.trim()) return report(t("请填写环境名称。"), 0, "env-name");
  if (
    !Number.isFinite(seconds.value) ||
    seconds.value < 0 ||
    seconds.value > 3600
  )
    return report(new ApiError("invalid_wait").message, 0, "wait");
  if (addresses.length > 12)
    return report(t("最多填写 12 个启动网址。"), 0, "urls");
  const cookieError = cookieFields.value?.validate();
  if (cookieError) return report(t(cookieError), 1);
  const proxyError =
    proxyFields.value?.validate() ?? validateProxyDraft(draft.value)?.message;
  if (proxyError) return report(t(proxyError), 2);
  if (draft.value.invalidImageLimit !== undefined)
    return report(t("拦截阈值须为 0 至 2097151 的整数。"), 3, "image-limit");
  const bad = size.findIndex(
    (n) => !Number.isInteger(n) || n < 320 || n > 4096,
  );
  if (bad >= 0)
    return report(
      new ApiError("invalid_size").message,
      4,
      bad === 0 ? "width" : "height",
    );
  const fields: Record<string, unknown> = {
    name: name.trim(),
    groupId,
    tags,
    platform: platform.trim(),
    policy,
    mode,
    size,
    remark,
    urls: addresses,
    browsing,
    startup,
  };
  const pending = cookiePayload(cookieRows);
  if (pending.length || clearCookies)
    fields.startupCookies = clearCookies ? [] : pending;
  if (accountMode === "clear") fields.account = {};
  else if (
    accountMode === "replace" ||
    (!props.selected?.hasAccount && Object.values(account).some(Boolean))
  )
    fields.account = account;
  if (props.selected) {
    fields.id = props.selected.id;
    fields.revision = props.selected.revision;
  }
  const saved = preferences(props.selected);
  for (const key of Object.keys(saved) as (keyof WebPreferences)[]) {
    const value = draft.value[key].trim();
    if (!props.selected || value !== saved[key]) fields[key] = value;
  }
  if (!keep || !props.selected)
    Object.assign(fields, proxySelection(draft.value));
  operation.value = "save";
  try {
    await api(
      "v1/environments/" + (props.selected ? "edit" : "create"),
      fields,
      controller.signal,
    );
    emit("saved");
  } catch (err) {
    operation.value = undefined;
    if (err instanceof ApiError) {
      if (preferenceErrors[err.code])
        return report(err.message, 4, preferenceErrors[err.code]);
      if (err.code === "proxy_missing") {
        dropDeletedRoute();
        return report(err.message, 2, "proxy-source");
      }
      if (err.code === "invalid_url") return report(err.message, 0, "urls");
      if (err.code === "invalid_cookies") return report(err.message, 1);
      if (
        err.code === "invalid_proxy" ||
        err.code === "invalid_proxy_credentials"
      )
        return report(
          err.message,
          2,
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
    v-model:masked="masked"
    :title="selected ? t('编辑环境') : t('新建环境')"
    :busy="loading"
    :dirty="dirty"
    @dismiss="emit('dismiss')"
  >
    <template v-if="selected" #titleActions>
      <span class="profile-number">#{{ selected.seq }}</span>
      <button
        type="button"
        class="inline-copy"
        :aria-label="t('复制环境 ID')"
        :title="t('复制环境 ID')"
        @click="copyId"
      >
        <PhCopy aria-hidden="true" :size="15" /><span>{{ t("复制 ID") }}</span>
      </button>
    </template>
    <form
      id="bb-editor"
      class="editor-form"
      @submit.prevent="save"
      @input="clearError"
      novalidate
      autocomplete="off"
    >
      <nav
        class="tabs segmented"
        data-co-no-drawer-swipe="true"
        :aria-label="t('环境设置')"
        @keydown="tabKey"
      >
        <AButton
          v-for="(item, i) in tabs"
          :key="item"
          type="text"
          html-type="button"
          :disabled="loading"
          :title="t(item)"
          :aria-label="t(item)"
          :aria-controls="'section-' + i"
          :aria-pressed="tab === i"
          :tabindex="tab === i ? 0 : -1"
          @click="jump(i)"
        >
          <span class="tab-full">{{ t(item) }}</span>
          <span class="tab-short">{{ t(shortTabs[i]) }}</span>
        </AButton>
      </nav>
      <div class="section-column">
        <input
          id="editor-id"
          v-if="fallbackId"
          :aria-label="t('环境 ID')"
          :value="selected?.id"
          readonly
        />
        <p
          id="editor-error"
          v-if="error"
          role="alert"
          tabindex="-1"
          class="alert"
        >
          <PhWarningCircle />{{ error }}
        </p>
        <div
          ref="scroller"
          class="section-scroller"
          @scroll.passive="navigateOnScroll"
        >
          <fieldset :disabled="loading">
            <section id="section-0" data-section="0" aria-labelledby="basic-h">
              <h3 id="basic-h">{{ t("基础设置") }}</h3>
              <div class="editor-card fields">
                <div class="preference">
                  <label for="env-name"
                    >{{ t("环境名称") }} <span class="required">*</span></label
                  >
                  <AInput
                    id="env-name"
                    v-model:value="draft.name"
                    v-bind="fieldState('env-name')"
                    :placeholder="t('例如，网页回归测试')"
                    :maxlength="100"
                    required
                    autofocus
                    allow-clear
                    show-count
                  />
                </div>
                <ProfileTags
                  v-model="draft.tags"
                  :choices="meta.tags"
                  :disabled="loading || !metaReady"
                  @created="(item) => meta.tags.push(item)"
                />
                <div class="preference">
                  <label for="env-group">{{ t("分组") }}</label>
                  <ASelect
                    id="env-group"
                    v-model:value="draft.groupId"
                    v-bind="fieldState('env-group')"
                    :disabled="loading"
                    show-search
                    option-filter-prop="label"
                    :options="
                      groups.map((g) => ({
                        value: g.id,
                        label:
                          g.id === 'default' && g.groupName === '未分组'
                            ? t('未分组')
                            : g.groupName,
                      }))
                    "
                    @change="clearError"
                  />
                </div>
                <div class="preference">
                  <label for="env-platform">{{ t("平台") }}</label>
                  <AInput
                    id="env-platform"
                    v-model:value="draft.platform"
                    :maxlength="128"
                    list="profile-sites"
                    :placeholder="t('平台名称或域名')"
                  />
                  <datalist id="profile-sites">
                    <option v-for="site in sites" :key="site" :value="site" />
                  </datalist>
                </div>
                <AccountFields
                  :draft="draft"
                  :selected="selected"
                  :disabled="loading"
                />
                <div class="preference">
                  <label for="env-mode">{{ t("生命周期") }}</label>
                  <ASelect
                    id="env-mode"
                    v-model:value="draft.mode"
                    :disabled="loading"
                    :options="
                      Object.entries(modes).map(([value, key]) => ({
                        value,
                        label: t(key),
                      }))
                    "
                    @change="clearError"
                  />
                </div>
                <div class="preference">
                  <label for="wait">{{ t("占用时等待（秒）") }}</label>
                  <AInputNumber
                    id="wait"
                    v-model:value="seconds"
                    :disabled="loading"
                    :min="0"
                    :max="3600"
                    :step="1"
                    inputmode="decimal"
                    aria-describedby="wait-help"
                  />
                  <small id="wait-help">{{
                    t("独占运行，0 表示立即返回占用提示。")
                  }}</small>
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
                <div class="preference full">
                  <label for="urls">{{ t("启动网址") }}</label>
                  <div class="url-box">
                    <ATextarea
                      id="urls"
                      v-model:value="draft.urls"
                      v-bind="fieldState('urls')"
                      :rows="3"
                      autocapitalize="none"
                      spellcheck="false"
                      :placeholder="
                        t('每行一个 HTTP 或 HTTPS 网址，最多 12 个')
                      "
                    />
                    <AButton
                      type="text"
                      :aria-label="t('添加网址')"
                      :title="t('添加网址')"
                      @click="addLine"
                      ><template #icon><PhPlus :size="17" /></template
                    ></AButton>
                  </div>
                </div>
              </div>
            </section>
            <section
              id="section-1"
              data-section="1"
              aria-labelledby="cookies-h"
            >
              <h3 id="cookies-h">Cookie</h3>
              <div class="editor-card">
                <CookieFields
                  ref="cookieFields"
                  :draft="draft"
                  :saved-count="selected?.pendingCookieCount ?? 0"
                  :disabled="loading"
                  @clear-error="clearError"
                />
              </div>
            </section>
            <section id="section-2" data-section="2" aria-labelledby="proxy-h">
              <h3 id="proxy-h">{{ t("代理设置") }}</h3>
              <div class="editor-card">
                <ProxyFields
                  ref="proxyFields"
                  v-model:library="meta.proxies"
                  :library-ready="metaReady"
                  :draft="draft"
                  :selected="selected"
                  :profiles="profiles"
                  :disabled="loading"
                  :invalid="invalid"
                  @clear-error="clearError"
                >
                  <template #check>
                    <AButton
                      :disabled="!draft.server || loading"
                      :loading="operation === 'check'"
                      @click="checkProxy"
                      >{{ t("代理检测") }}</AButton
                    >
                  </template>
                </ProxyFields>
                <p v-if="proxyResult" class="note" role="status">
                  <PhCheckCircle />{{ proxyResult }}
                </p>
                <div class="network-check">
                  <div>
                    <label for="require-network">{{
                      t("网络不通时停止启动")
                    }}</label>
                    <small id="network-check-help">{{
                      meta.canCheckProxy
                        ? t("使用本次连接检测自有地址，最长等待 12 秒。")
                        : t("需先配置自有检测地址 BB_PROXY_CHECK_URL。")
                    }}</small>
                  </div>
                  <ASwitch
                    id="require-network"
                    :checked="!!draft.startup.requireNetwork"
                    :disabled="
                      loading ||
                      !metaReady ||
                      (!meta.canCheckProxy && !draft.startup.requireNetwork)
                    "
                    aria-describedby="network-check-help"
                    :aria-label="t('网络不通时停止启动')"
                    @change="
                      (on) => {
                        if (on) draft.startup.requireNetwork = true;
                        else delete draft.startup.requireNetwork;
                        clearError();
                      }
                    "
                  />
                </div>
              </div>
            </section>
            <section id="section-3" data-section="3" aria-labelledby="common-h">
              <h3 id="common-h">{{ t("常用设置") }}</h3>
              <CommonFields
                :draft="draft"
                :disabled="loading"
                @clear-error="clearError"
              />
            </section>
            <section id="section-4" data-section="4" aria-labelledby="test-h">
              <h3 id="test-h">{{ t("指纹设置") }}</h3>
              <div class="editor-card environment-summary">
                <h4>{{ t("浏览器与系统") }}</h4>
                <span
                  >Chromium<span v-if="meta.system">
                    · {{ meta.system }} {{ meta.arch }}</span
                  ></span
                >
                <p class="full">
                  {{ t("保留浏览器原生标识、图形和硬件信息。") }}
                </p>
              </div>
              <div class="editor-card fields">
                <h4 class="full">{{ t("窗口尺寸") }}</h4>
                <div class="preference">
                  <label for="env-policy">{{ t("启动策略") }}</label>
                  <ASelect
                    id="env-policy"
                    v-model:value="draft.policy"
                    :disabled="loading"
                    :options="
                      Object.entries(policies).map(([value, key]) => ({
                        value,
                        label: t(key),
                      }))
                    "
                    @change="clearError"
                  />
                </div>
                <div class="preference">
                  <label for="preset">{{ t("快捷选择") }}</label>
                  <ASelect
                    id="preset"
                    :value="
                      presetSizes.some((v) => v.join('x') === quick)
                        ? quick
                        : undefined
                    "
                    :placeholder="t('自定义')"
                    :disabled="loading"
                    :options="
                      presetSizes.map((pair) => ({
                        value: pair.join('x'),
                        label: pair.join(' × '),
                      }))
                    "
                    @change="setPreset"
                  />
                </div>
                <div class="preference">
                  <label for="width">{{ t("固定宽度（px）") }}</label>
                  <AInputNumber
                    id="width"
                    v-model:value="draft.size[0]"
                    :disabled="loading"
                    v-bind="fieldState('width')"
                    :min="320"
                    :max="4096"
                    :precision="0"
                    inputmode="numeric"
                  />
                </div>
                <div class="preference">
                  <label for="height">{{ t("固定高度（px）") }}</label>
                  <AInputNumber
                    id="height"
                    v-model:value="draft.size[1]"
                    :disabled="loading"
                    v-bind="fieldState('height')"
                    :min="320"
                    :max="4096"
                    :precision="0"
                    inputmode="numeric"
                  />
                </div>

                <p class="note full" aria-live="polite">
                  <PhInfo aria-hidden="true" />
                  <span
                    >{{ t(modes[draft.mode]) }} · {{ t(policies[effective]) }} ·
                    {{ t("只调整测试视口。") }}</span
                  >
                </p>
              </div>
              <div class="editor-card fields">
                <h4 class="full">{{ t("网页偏好") }}</h4>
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
                    <option
                      v-for="zone in timeZones"
                      :key="zone"
                      :value="zone"
                    />
                  </datalist>
                </div>
                <div class="preference">
                  <label for="colorScheme">{{ t("网页配色") }}</label>
                  <ASelect
                    id="colorScheme"
                    v-model:value="draft.colorScheme"
                    :disabled="loading"
                    v-bind="fieldState('colorScheme')"
                    :options="
                      themeOptions.map(([value, key]) => ({
                        value,
                        label: t(key),
                      }))
                    "
                    @change="clearError"
                  />
                </div>
                <div class="preference">
                  <label for="reducedMotion">{{ t("动态效果") }}</label>
                  <ASelect
                    id="reducedMotion"
                    v-model:value="draft.reducedMotion"
                    :disabled="loading"
                    v-bind="fieldState('reducedMotion')"
                    :options="[
                      { value: 'system', label: t('跟随系统') },
                      { value: 'reduce', label: t('减少动态效果') },
                      { value: 'no-preference', label: t('无偏好') },
                    ]"
                    @change="clearError"
                  />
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
              <div class="editor-card permission-list">
                <h4>{{ t("安全与隐私") }}</h4>
                <label v-for="[key, label] in permissions" :key="key">
                  <span>{{ label }}</span>
                  <ASwitch
                    :checked="!!draft.browsing[key]"
                    :disabled="loading"
                    size="small"
                    :aria-label="label"
                    @change="
                      (v) => {
                        if (v) draft.browsing[key] = true;
                        else delete draft.browsing[key];
                        clearError();
                      }
                    "
                  />
                </label>
              </div>
            </section>
          </fieldset>
        </div>
      </div>
    </form>
    <template #footer="{ dismiss }">
      <div class="editor-footer actions">
        <AButton
          type="default"
          :title="t('一键随机生成窗口尺寸')"
          :aria-label="t('一键随机生成窗口尺寸')"
          :disabled="loading"
          :loading="operation === 'preview'"
          @click="randomize"
        >
          <template #icon><PhShuffle :size="17" aria-hidden="true" /></template>
          <span class="shuffle-text">{{ t("随机窗口尺寸") }}</span>
        </AButton>
        <AButton :disabled="loading" @click="dismiss">{{ t("取消") }}</AButton>
        <AButton
          html-type="submit"
          type="primary"
          form="bb-editor"
          :disabled="loading"
          :loading="operation === 'save'"
          >{{ t("保存环境") }}</AButton
        >
      </div>
    </template>
  </PanelDrawer>
</template>
<style scoped>
.editor-form {
  height: 100%;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  grid-template-rows: auto minmax(0, 1fr);
  gap: 13px;
}
.editor-form fieldset {
  padding: 0;
  margin: 0;
  border: 0;
  min-inline-size: 0;
}
.editor-form .tabs {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 4px;
  padding: 4px;
  margin-inline: 0 12px;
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
  min-width: 0;
  white-space: normal;
  overflow-wrap: anywhere;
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
.section-column {
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.section-scroller {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  scrollbar-color: var(--co-border) transparent;
  padding: 4px 12px 22px 0;
}
.section-scroller section[data-section] + section[data-section] {
  margin-top: 26px;
}
.section-scroller h3,
.section-scroller h4 {
  color: var(--co-text);
  font-weight: 600;
}
.section-scroller h3 {
  display: flex;
  gap: 10px;
  align-items: center;
  line-height: 23px;
  font-size: 16px;
  margin: 0 0 12px;
}
.section-scroller h4 {
  font-size: 14px;
  margin: 0;
  line-height: 1.5;
}
.editor-card {
  min-width: 0;
  padding: 16px;
  border: 1px solid var(--co-border);
  border-radius: var(--co-radius-lg, 12px);
  background: var(--co-elevated);
}
.editor-card + .editor-card {
  margin-top: 13px;
}
.editor-card.fields {
  gap: 16px 18px;
}
.environment-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 7px 18px;
}
.environment-summary p {
  flex-basis: 100%;
  margin: 0;
}
.environment-summary > span {
  margin-left: auto;
}
.environment-summary > span,
.environment-summary > p,
.editor-form small,
.note,
.profile-number {
  color: var(--co-secondary-text);
  font-size: 12px;
  line-height: 1.5;
}
.network-check {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding-top: 14px;
  margin-top: 16px;
  border-top: 1px solid var(--co-border-secondary);
  font-weight: 500;
  overflow-wrap: anywhere;
}
.network-check small {
  display: block;
  margin-top: 4px;
  font-weight: 400;
}
.permission-list label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 11px 0;
  font-size: 14px;
  color: var(--co-text);
}
.permission-list h4 {
  margin-bottom: 5px;
}
.permission-list label + label {
  border-top: 1px solid var(--co-border-secondary);
}
.editor-form .required {
  color: var(--co-danger);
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
.preference
  :is(.ant-select, .ant-input-number, .ant-input-affix-wrapper, .ant-input) {
  min-width: 0;
  width: 100%;
}
.preference [aria-invalid="true"] {
  border-color: var(--co-danger);
}
.preference [aria-invalid="true"]:focus {
  border-color: var(--co-danger);
  box-shadow: 0 0 0 3px var(--co-danger-bg);
}

.preference textarea {
  height: auto;
  resize: vertical;
}

.url-box {
  display: flex;
  align-items: center;
  gap: 8px;
}
.url-box button {
  display: grid;
  place-items: center;
  flex: none;
}
.note {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
}
.note :deep(svg) {
  width: 16px;
  height: 16px;
  color: var(--co-accent);
  flex: none;
}
.editor-action {
  justify-self: start;
  height: auto;
  min-height: 36px;
  white-space: normal;
}
.editor-footer.actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: nowrap;
}
.editor-footer button:first-child {
  margin-right: auto;
  min-width: 36px;
}
.editor-footer.actions > button {
  max-width: 100%;
  height: auto;
  min-height: 36px;
  line-height: 1.35;
  white-space: normal;
}
.inline-copy {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  background: transparent;
  border: 0;
  padding: 4px 6px;
  border-radius: 6px;
  font-size: 13px;
  color: var(--co-accent);
  white-space: nowrap;
}
.inline-copy:hover {
  background: var(--co-hover);
}
@media (max-width: 680px) {
  .editor-form {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto minmax(0, 1fr);
    gap: 8px;
  }
  .editor-form .tabs {
    margin: 0 4px;
    gap: 2px;
    padding: 3px;
  }
  .editor-form .tabs button {
    min-height: 36px;
    padding: 5px 1px;
    font-size: 12px;
  }
  .editor-form .tabs .tab-full {
    display: none;
  }
  .editor-form .tabs .tab-short {
    display: inline;
  }
  .section-scroller {
    padding: 0 4px 14px;
  }
  .editor-card {
    padding: 13px;
  }
  .editor-card.fields {
    gap: 14px;
    grid-template-columns: minmax(0, 1fr);
  }
  .section-scroller h3 {
    font-size: 15px;
    margin: 8px 0 10px;
  }
  .editor-footer.actions button {
    padding-inline: 9px;
    font-size: 13px;
  }
  .inline-copy span {
    display: none;
  }
}
@media (max-width: 530px) {
  .editor-footer .shuffle-text {
    display: none;
  }
  .editor-footer.actions > button:first-child {
    padding: 0 9px;
  }
}
@media (max-height: 470px) and (max-width: 680px) {
  .editor-form .tabs button {
    min-height: 28px;
    padding: 3px;
  }
}
</style>
