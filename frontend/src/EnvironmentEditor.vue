<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  useId,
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
  type Mode,
  type Policy,
  type Tag,
  type Startup,
  type WebPreferences,
} from "./api";
import type { ReusableSettings } from "./reusableSettings";
import { themeOptions } from "./appearance";
import { t } from "./i18n";
import { submitOnEnter } from "./keyboard";
import { notify } from "./toasts";
import PanelDrawer from "./PanelDrawer.vue";
import Modal from "./Modal.vue";
import EditorConflict, { type EditorCatalog } from "./EditorConflict.vue";
import AccountFields from "./AccountFields.vue";
import ProfileTags from "./ProfileTags.vue";
import ProxyFields from "./ProxyFields.vue";
import CookieFields from "./CookieFields.vue";
import StartUrlFields from "./StartUrlFields.vue";
import CommonFields from "./CommonFields.vue";
import {
  newProxyDraft,
  editProxyDraft,
  proxySelection,
  selectedProxyId,
  validateProxyDraft,
} from "./proxyFields";
import { cookiePayload } from "./cookieFields";
import {
  maxStartUrls,
  pasteUrlLines,
  previewUrlPaste,
  startUrls,
} from "./startUrls";
import {
  parseDimension,
  parseDiskCacheMiB,
  parseWaitSeconds,
  parseWindowDimension,
} from "./editorNumbers";

const props = defineProps<{
  selected?: Env;
  preset?: ReusableSettings;
  groups: Group[];
  group: string;
  profiles: Env[];
}>();
const masked = defineModel<boolean>("masked", { required: true });
// Keep the opening snapshot independent from list refreshes and later reloads.
const selected = ref(props.selected);
const canReview = ref(false);
const reviewing = ref(false);
const fieldsRevision = ref(0);
const emit = defineEmits<{
  dismiss: [];
  saved: [];
  groupCreated: [item: Group];
  tagCreated: [];
}>();
const operation = ref<"save" | "preview" | "check">();
const loading = computed(() => Boolean(operation.value));
const error = ref("");
const invalid = ref("");
const proxyResult = ref("");
const fallbackId = ref(false);
const urlPaste = ref<ReturnType<typeof previewUrlPaste>>();
const urlListOpen = ref(false);
const newGroup = ref<{ name: string; error: string }>();
const creatingGroup = ref(false);
const proxyFields = ref<InstanceType<typeof ProxyFields>>();
const cookieFields = ref<InstanceType<typeof CookieFields>>();
const accountFields = ref<InstanceType<typeof AccountFields>>();
const cookiePrefix = useId();
const metaReady = ref(false);
const saveBlocked = ref(false);
let createToken: string | undefined;
const meta = ref<EditorCatalog>({
  tags: [],
  proxies: [],
  system: "",
  arch: "",
  canCheckProxy: false,
});
function tagCreated(tag: Tag) {
  meta.value.tags.push(tag);
  emit("tagCreated");
}
const controller = new AbortController();

// A stalled request must not lock the drawer or outlive it.
async function editorRequest<T>(
  path: string,
  body: unknown,
  owner = controller.signal,
) {
  const request = new AbortController();
  const abort = () => request.abort();
  const timeout = window.setTimeout(abort, 15000);
  owner.addEventListener("abort", abort);
  try {
    return await api<T>(path, body, request.signal);
  } finally {
    clearTimeout(timeout);
    owner.removeEventListener("abort", abort);
  }
}
const metaError = ref("");
let catalogRequest = 0;
async function loadMeta() {
  const ticket = ++catalogRequest;
  metaError.value = "";
  try {
    const data = await editorRequest<typeof meta.value>(
      "v1/editor",
      selected.value || createToken ? {} : { newProfile: true },
    );
    if (ticket !== catalogRequest || controller.signal.aborted) return;
    // Missing metadata cannot tell us which saved tag IDs are unregistered.
    if (
      !Array.isArray(data?.tags) ||
      data.tags.some(
        (tag) => typeof tag?.id !== "string" || typeof tag.tagName !== "string",
      )
    )
      throw new Error(t("请求失败"));
    if (
      !selected.value &&
      !createToken &&
      typeof data.createToken === "string" &&
      data.createToken
    )
      createToken = data.createToken;
    meta.value = { ...data, proxies: data.proxies ?? [] };
    metaReady.value = true;
  } catch (e) {
    if (ticket === catalogRequest && !controller.signal.aborted)
      metaError.value =
        (e as Error).name === "AbortError"
          ? t("连接超时，请重试。")
          : (e as Error).message;
  }
}
onMounted(loadMeta);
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

type NumberField = "wait" | "width" | "height";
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
    checkUsername: false,
    accountMode: "keep" as "keep" | "replace" | "clear",
    startup: { ...(e?.startup ?? {}) } as Startup,
    browsing: { ...(e?.browsing ?? {}) } as Browsing,
    invalidImageLimit: undefined as string | undefined,
    diskCacheDraft: undefined as string | undefined,
    desktopDraft: undefined as [string, string] | undefined,
    invalidNumbers: {} as Partial<Record<NumberField, string>>,
    cookieRows: [{ text: "", hostname: "" }],
    clearCookies: false,
    replaceCookies: false,
  };
}
const draft = ref(makeDraft(selected.value));
if (props.preset && !selected.value) {
  const { protocol, fields } = props.preset;
  // Start in create mode. Keep the original profile and draft independent.
  Object.assign(draft.value, structuredClone(fields));
  if (protocol !== "direct")
    Object.assign(
      draft.value,
      editProxyDraft({ protocol, host: "", port: "" }),
    );
}
// Privacy mode remounts CommonFields. Retain inactive edits only in this drawer.
const rememberedWindow = ref<[string, string]>();
function groupLabel({ id, groupName }: Group) {
  return id === "default" && groupName === "未分组" ? t("未分组") : groupName;
}
// A list refresh after a conflict must leave the reviewed names intact.
const editorGroups = ref(
  props.groups.map(({ id, groupName }) => ({ id, groupName })),
);
const selectedTags = computed(() => {
  const names = new Map(
    meta.value.tags.map(({ id, tagName }) => [id, tagName]),
  );
  return draft.value.tags.map((id) => ({ id, tagName: names.get(id) ?? null }));
});
const unlisted = computed(() =>
  metaReady.value
    ? selectedTags.value
        .filter((tag) => tag.tagName === null)
        .map((tag) => tag.id)
    : [],
);
const saveDisabled = computed(
  () =>
    saveBlocked.value ||
    reviewing.value ||
    loading.value ||
    ((!selected.value || draft.value.tags.length > 0) && !metaReady.value),
);
const groupOptions = computed(() =>
  editorGroups.value.map((g) => ({ value: g.id, label: groupLabel(g) })),
);
const groupKey = (value: string) => value.trim().normalize().toLowerCase();
const duplicateGroup = computed(() => {
  const name = groupKey(newGroup.value?.name ?? "");
  return (
    !!name &&
    editorGroups.value.some(
      (g) =>
        groupKey(g.groupName) === name ||
        (g.id === "default" && groupKey(groupLabel(g)) === name),
    )
  );
});
const groupError = computed(() =>
  duplicateGroup.value ? t("分组名称已存在。") : newGroup.value?.error,
);
const original = ref(JSON.stringify(draft.value));
const dirty = computed(() => JSON.stringify(draft.value) !== original.value);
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
const sizeRevision = ref(0);
const quick = computed(() => {
  const { width, height } = draft.value.invalidNumbers;
  return width === undefined && height === undefined
    ? draft.value.size.join("x")
    : "";
});

const sites = computed(() => [
  ...new Set(props.profiles.map((e) => e.platform).filter(Boolean)),
]);
const seconds = computed({
  get: () => (draft.value.startup.waitMs ?? 0) / 1000,
  set: (value: number | null) => {
    if (value === 0) delete draft.value.startup.waitMs;
    else if (value !== null)
      draft.value.startup.waitMs = Math.round(value * 1000);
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
function section(index: number) {
  return scroller.value?.querySelector<HTMLElement>(
    `[data-section="${index}"]`,
  );
}
function activeTab() {
  return scroller.value
    ?.closest("form")
    ?.querySelector<HTMLElement>('.tabs [aria-pressed="true"]');
}
function controls(area: HTMLElement) {
  return [
    ...area.querySelectorAll<HTMLElement>(
      "button, input, textarea, select, summary, [tabindex]",
    ),
  ].filter(
    (el) =>
      el.tabIndex >= 0 &&
      !el.matches(":disabled") &&
      !el.closest("dialog") &&
      el.getClientRects().length,
  );
}
// A mobile keyboard can shrink just the visual viewport, leaving the drawer
// unchanged. Only move the focused error, never a page the user has zoomed.
function fitError() {
  const viewport = window.visualViewport;
  const root = scroller.value;
  const field = document.activeElement;
  if (
    !viewport ||
    viewport.scale !== 1 ||
    !invalid.value ||
    !root ||
    !field ||
    field.id !== invalid.value ||
    !root.contains(field)
  )
    return;
  const area = root.getBoundingClientRect(),
    input = field.getBoundingClientRect();
  const top = Math.max(area.top, viewport.offsetTop);
  const bottom = Math.min(area.bottom, viewport.offsetTop + viewport.height);
  if (bottom <= top) return;
  if (input.top < top) root.scrollTop += input.top - top;
  else if (input.bottom > bottom)
    root.scrollTop += Math.min(input.bottom - bottom, input.top - top);
}
// Ant can finish resizing the drawer after the form returns from privacy mode.
watch(scroller, (root, _, cleanup) => {
  if (!root) return;
  const observer = new ResizeObserver(() => {
    const active = document.activeElement;
    if (
      active &&
      section(tab.value)?.contains(active) &&
      !active.closest("dialog")
    )
      active.scrollIntoView({ block: "nearest" });
    fitError();
    navigateOnScroll();
  });
  observer.observe(root);
  window.visualViewport?.addEventListener("resize", fitError);
  cleanup(() => {
    observer.disconnect();
    window.visualViewport?.removeEventListener("resize", fitError);
  });
});
// Unlocked account fields will be gone when the form returns. Exclude them
// from both position counts, never storing detached inputs or their values.
function restorableControls(root: HTMLElement) {
  return controls(root).filter((el) => !el.closest("[data-account-reveal]"));
}
let position:
  | { width: number; offset: number; field: number; expanded: boolean[] }
  | undefined;
watch(masked, async (hidden) => {
  fallbackId.value = false;
  if (hidden) {
    reviewing.value = false;
    const focused = newGroup.value
      ? document.getElementById("new-group")
      : urlPaste.value
        ? document.getElementById("urls")
        : document.activeElement;
    urlPaste.value = undefined;
    const root = scroller.value;
    const area = section(tab.value);
    if (root && area) {
      // A visible field can belong to the next section after a resize.
      const fields = restorableControls(root);
      const active = fields.indexOf(focused as HTMLElement);
      const rect = fields[active]?.getBoundingClientRect();
      const bounds = root.getBoundingClientRect();
      const visible =
        rect && rect.top < bounds.bottom && rect.bottom > bounds.top;
      position = {
        width: window.innerWidth,
        offset: area.getBoundingClientRect().top - bounds.top,
        field: visible ? active : -1,
        expanded: [...root.querySelectorAll("details")].map((el) => el.open),
      };
    }
    return;
  }
  await nextTick();
  if (masked.value) return;
  const saved = position;
  position = undefined;
  const root = scroller.value;
  const area = section(tab.value);
  if (!root || !area) return;
  root.querySelectorAll("details").forEach((el, i) => {
    el.open = saved?.expanded[i] ?? false;
  });
  const focused = document.activeElement;
  if (
    focused &&
    focused !== document.body &&
    focused !== root.closest(".ant-drawer")
  )
    return;
  const field = restorableControls(root)[saved?.field ?? -1];
  jump(tab.value, saved?.width === window.innerWidth ? saved.offset : 4);
  (field ?? activeTab())?.focus({ preventScroll: true });
});
function replaceSize(size: number[]) {
  draft.value.size = size;
  delete draft.value.invalidNumbers.width;
  delete draft.value.invalidNumbers.height;
  // A preset can match the old numbers even when the visible text is invalid.
  sizeRevision.value++;
}
function setPreset(value: unknown) {
  const size = String(value);
  if (size) replaceSize(size.split("x").map(Number));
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
  const end =
    root.scrollTop > 0 &&
    Math.abs(root.scrollHeight - root.scrollTop - root.clientHeight) < 2;
  const index = end ? tabs.length - 1 : current;
  if (index === tab.value) return;
  const focused = document.activeElement === activeTab();
  tab.value = index;
  if (focused) nextTick(() => activeTab()?.focus({ preventScroll: true }));
}
function jump(index: number, offset = 4) {
  tab.value = index;
  const root = scroller.value;
  const area = section(index);
  if (root && area)
    root.scrollTop +=
      area.getBoundingClientRect().top -
      root.getBoundingClientRect().top -
      offset;
}
function tabKey(e: KeyboardEvent) {
  if (
    e.defaultPrevented ||
    e.altKey ||
    e.ctrlKey ||
    e.metaKey ||
    e.isComposing ||
    e.keyCode === 229
  )
    return;
  if (e.key === "Tab") {
    const area = section(tab.value);
    const first = area && controls(area)[0];
    if (e.shiftKey && e.target !== first) return;
    const target = e.shiftKey ? activeTab() : first;
    if (target) {
      e.preventDefault();
      target.focus();
    }
    return;
  }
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

function numberField(id: NumberField) {
  const parser = id === "wait" ? parseWaitSeconds : parseDimension;
  const raw = draft.value.invalidNumbers;
  const bad = raw[id] !== undefined || invalid.value === id;
  return {
    ...fieldState(id, id === "wait" ? "wait-help" : undefined),
    "aria-invalid": bad,
    status: bad ? ("error" as const) : undefined,
    parser,
    formatter: (
      value: string | number,
      info: { userTyping: boolean; input: string },
    ) => raw[id] ?? (info.userTyping ? info.input : String(value)),
    onInput(text: string) {
      if (Number.isNaN(parser(text))) raw[id] = text;
      else delete raw[id];
    },
    onChange() {
      // The arrow keys and step buttons change the value without an input event.
      delete raw[id];
      clearError();
    },
  };
}

async function report(message: string, index?: number, field?: string) {
  error.value = message;
  invalid.value = field || "";
  await nextTick();
  if (
    masked.value ||
    controller.signal.aborted ||
    error.value !== message ||
    invalid.value !== (field || "") ||
    newGroup.value ||
    urlPaste.value
  )
    return;
  // The parent owns both operations: jumping after a child focuses a late
  // Cookie row would scroll the invalid input out of the viewport again.
  if (index !== undefined) jump(index);
  const control = field && document.getElementById(field);
  if (
    !control ||
    !scroller.value?.contains(control) ||
    control.matches(":disabled")
  ) {
    document.getElementById("editor-error")?.focus({ preventScroll: true });
    return;
  }
  for (
    let fold = control.closest("details");
    fold;
    fold = fold.parentElement?.closest("details") ?? null
  )
    fold.open = true;
  control.focus();
  control.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  fitError();
}
function clearError() {
  if (!saveBlocked.value) error.value = "";
  invalid.value = proxyResult.value = "";
}
// Project only the fields shown in the review. Unsubmitted credentials, URLs,
// free-text notes and Cookie payloads stay in the editor.
const reviewDraft = computed(() => {
  const d = draft.value;
  const group = editorGroups.value.find((g) => g.id === d.groupId);
  return {
    name: d.name.trim(),
    groupId: d.groupId,
    groupName: group?.groupName ?? "",
    tagNames: selectedTags.value.map((tag) => tag.tagName ?? tag.id),
    mode: d.mode,
    policy: d.policy,
    size: [
      d.invalidNumbers.width === undefined ? d.size[0] : NaN,
      d.invalidNumbers.height === undefined ? d.size[1] : NaN,
    ],
    startup: {
      waitMs: d.invalidNumbers.wait === undefined ? d.startup.waitMs : NaN,
      windowSize: d.desktopDraft
        ? (d.desktopDraft.map(parseWindowDimension) as [number, number])
        : d.startup.windowSize,
      requireNetwork: d.startup.requireNetwork,
      showHome: d.startup.showHome,
      restoreTabs: d.startup.restoreTabs,
    },
    browsing: {
      memorySaver: d.browsing.memorySaver,
      disableGpu: d.browsing.disableGpu,
      blockImages: d.browsing.blockImages,
      imageLimitKiB:
        d.invalidImageLimit === undefined ? d.browsing.imageLimitKiB : NaN,
      diskCacheMiB:
        d.diskCacheDraft === undefined
          ? d.browsing.diskCacheMiB
          : d.diskCacheDraft === ""
            ? undefined
            : (parseDiskCacheMiB(d.diskCacheDraft) ?? NaN),
    },
  };
});
function reviewIssue(err: ApiError) {
  if (
    !selected.value ||
    !["profile_changed", "not_found", "environment_busy"].includes(err.code)
  )
    return false;
  canReview.value = true;
  if (err.code !== "environment_busy") saveBlocked.value = true;
  return true;
}
function reloadReviewed(item: Env, groups: Group[], catalog: EditorCatalog) {
  if (
    !reviewing.value ||
    masked.value ||
    controller.signal.aborted ||
    item.id !== selected.value?.id ||
    item.seq !== selected.value?.seq ||
    !item.revision ||
    item.instance !== null
  )
    return;
  const next = makeDraft(item);
  cookieFields.value?.cancelBackup();
  catalogRequest++;
  meta.value = catalog;
  metaReady.value = true;
  metaError.value = "";
  editorGroups.value = groups.map(({ id, groupName }) => ({ id, groupName }));
  selected.value = item;
  draft.value = next;
  original.value = JSON.stringify(next);
  // Recreate child controls to close account reveals and discard local inputs.
  fieldsRevision.value++;
  rememberedWindow.value = undefined;
  fallbackId.value = urlListOpen.value = false;
  canReview.value = reviewing.value = saveBlocked.value = false;
  clearError();
  nextTick(() => {
    if (masked.value || controller.signal.aborted) return;
    jump(0);
    document.getElementById("env-name")?.focus({ preventScroll: true });
  });
}
function resetPreferences() {
  Object.assign(draft.value, preferences());
  clearError();
}
function closeGroup() {
  newGroup.value = undefined;
  // Privacy mode may have replaced the button that opened the dialog.
  nextTick(() => document.getElementById("new-group")?.focus());
}
async function createGroup() {
  const form = newGroup.value;
  const groupName = form?.name.trim();
  if (
    !form ||
    !groupName ||
    duplicateGroup.value ||
    creatingGroup.value ||
    masked.value
  )
    return;
  form.error = "";
  creatingGroup.value = true;
  try {
    const result = await editorRequest<{ id: string }>("group/add", {
      groupName,
    });
    if (typeof result?.id !== "string" || !result.id)
      throw new Error(t("请求失败"));
    editorGroups.value.push({ id: result.id, groupName });
    emit("groupCreated", { id: result.id, groupName });
    draft.value.groupId = result.id;
    closeGroup();
    clearError();
  } catch (e) {
    if (!controller.signal.aborted)
      form.error =
        (e as Error).name === "AbortError"
          ? t("连接超时，请重试。")
          : (e as Error).message;
  } finally {
    creatingGroup.value = false;
  }
}
function pasteUrls(event: ClipboardEvent) {
  const field = event.target;
  const text = event.clipboardData?.getData("text/plain");
  if (
    !(field instanceof HTMLTextAreaElement) ||
    !text ||
    loading.value ||
    masked.value
  )
    return;
  const args = [
    field.value,
    field.selectionStart,
    field.selectionEnd,
    text,
  ] as const;
  const preview = previewUrlPaste(...args);
  if (!preview) {
    const lines = pasteUrlLines(...args);
    if (!lines) return;
    event.preventDefault();
    return insertUrls(lines);
  }
  event.preventDefault();
  clearError();
  urlPaste.value = preview;
}
function acceptPaste(choice: "split" | "original") {
  const preview = urlPaste.value;
  if (
    !preview ||
    loading.value ||
    masked.value ||
    (choice === "split" ? preview.tooMany : preview.originalTooLong)
  )
    return;
  urlPaste.value = undefined;
  return insertUrls(preview[choice]);
}
async function insertUrls({ text, caret }: { text: string; caret: number }) {
  clearError();
  draft.value.urls = text;
  await nextTick();
  const field = document.querySelector<HTMLTextAreaElement>("#urls");
  field?.focus();
  field?.setSelectionRange(caret, caret);
}
async function addLine() {
  if (startUrls(draft.value.urls).length >= maxStartUrls)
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
  if (!selected.value) return;
  try {
    await navigator.clipboard.writeText(selected.value.id);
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
    replaceSize(
      (await api<{ size: number[] }>("v1/preview", {}, controller.signal)).size,
    );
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
function proxyIssue() {
  return proxyFields.value
    ? proxyFields.value.validate()
    : validateProxyDraft(draft.value);
}
async function checkProxy() {
  if (loading.value || masked.value) return;
  clearError();
  const issue = proxyIssue();
  if (issue) return report(t(issue.message), 2, issue.field);
  if (!meta.value.canCheckProxy)
    return report(t("需先配置自有检测地址 BB_PROXY_CHECK_URL。"), 2);
  operation.value = "check";
  try {
    const opts =
      selected.value && draft.value.keep
        ? { id: selected.value.id, revision: selected.value.revision }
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
    if (e instanceof ApiError && draft.value.keep && reviewIssue(e))
      return report(
        e.code === "profile_changed"
          ? t("环境已变更，草稿已保留。")
          : e.message,
      );
    if (e instanceof ApiError && e.code === "proxy_missing") {
      dropDeletedRoute();
      operation.value = undefined;
      return report(e.message, 2, "proxy-source");
    }
    await report((e as Error).message, 2);
  } finally {
    operation.value = undefined;
  }
}
async function save(verification?: string) {
  if (saveDisabled.value || masked.value || urlPaste.value || newGroup.value)
    return;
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
  const addresses = startUrls(urls);
  if (!name.trim()) return report(t("请填写环境名称。"), 0, "env-name");
  const checked = draft.value.checkUsername;
  if (verification !== undefined && !checked) return;
  if (checked && !account.username?.trim())
    return report(t("请填写平台用户名。"), 0, "platform-user");
  const hasAccountInput = Object.values(account).some(Boolean);
  if (accountMode === "replace" && !hasAccountInput)
    return report(t("请填写新账号，或选择保留原账号。"), 0, "platform-user");
  const invalidNumbers = draft.value.invalidNumbers;
  const waitMs = startup.waitMs ?? 0;
  if (
    invalidNumbers.wait !== undefined ||
    !Number.isInteger(waitMs) ||
    waitMs < 0 ||
    waitMs > 3_600_000
  )
    return report(
      t("请填写 0 至 3600 秒，用小数点分隔，最多三位小数。"),
      0,
      "wait",
    );
  if (addresses.length > maxStartUrls)
    return report(t("最多填写 12 个启动网址。"), 0, "urls");
  const cookieError = cookieFields.value?.validate();
  if (cookieError) return report(t(cookieError.message), 1, cookieError.field);
  const proxyError = proxyIssue();
  if (proxyError) return report(t(proxyError.message), 2, proxyError.field);
  if (draft.value.invalidImageLimit !== undefined)
    return report(t("拦截阈值须为 0 至 2097151 的整数。"), 3, "image-limit");
  const options = { ...browsing };
  const hint = draft.value.diskCacheDraft;
  if (hint === "") delete options.diskCacheMiB;
  else if (hint !== undefined) {
    const n = parseDiskCacheMiB(hint);
    if (n === undefined)
      return report(t("请输入 1–2047 的整数。"), 3, "disk-cache-mib");
    options.diskCacheMiB = n;
  }
  const settings = { ...startup };
  if (draft.value.desktopDraft) {
    const [width, height] = draft.value.desktopDraft.map(parseWindowDimension);
    if (Number.isNaN(width) || Number.isNaN(height))
      return report(
        t("桌面窗口宽度须为 500–8192，高度须为 200–8192，请填写整数。"),
        3,
        Number.isNaN(width) ? "desktop-width" : "desktop-height",
      );
    settings.windowSize = [width, height];
  }
  const bad = size.findIndex(
    (n, i) =>
      invalidNumbers[i === 0 ? "width" : "height"] !== undefined ||
      !Number.isInteger(n) ||
      n < 320 ||
      n > 4096,
  );
  if (bad >= 0)
    return report(
      new ApiError("invalid_size").message,
      4,
      bad === 0 ? "width" : "height",
    );
  const group = editorGroups.value.find((g) => g.id === groupId);
  if (!group)
    return report(new ApiError("group_missing").message, 0, "env-group");
  const fields: Record<string, unknown> = {
    name: name.trim(),
    groupId,
    tags,
    selectedCatalog: { group, tags: selectedTags.value },
    platform: platform.trim(),
    policy,
    mode,
    size,
    remark,
    urls: addresses,
    browsing: options,
    startup: settings,
  };
  const pending = cookiePayload(cookieRows);
  if (pending.length || clearCookies)
    fields.startupCookies = clearCookies ? [] : pending;
  if (accountMode === "clear") fields.account = {};
  else if (
    accountMode === "replace" ||
    (!selected.value?.hasAccount && hasAccountInput)
  )
    fields.account = account;
  if (selected.value) {
    fields.id = selected.value.id;
    fields.revision = selected.value.revision;
  } else if (createToken) fields.createToken = createToken;
  const saved = preferences(selected.value);
  for (const key of Object.keys(saved) as (keyof WebPreferences)[]) {
    const value = draft.value[key].trim();
    if (!selected.value || value !== saved[key]) fields[key] = value;
  }
  if (!keep || !selected.value)
    Object.assign(fields, proxySelection(draft.value));
  if (checked && !verification) {
    accountFields.value?.verifySave();
    return;
  }
  const action = selected.value ? "edit" : "create";
  operation.value = "save";
  try {
    if (checked) {
      await editorRequest(`v1/console/${action}-checked`, {
        password: verification,
        environment: fields,
      });
    } else {
      await editorRequest("v1/environments/" + action, fields);
    }
    emit("saved");
  } catch (err) {
    operation.value = undefined;
    if (controller.signal.aborted) return;
    if (!(err instanceof ApiError)) {
      saveBlocked.value = !createToken;
      canReview.value = !!selected.value;
      window.dispatchEvent(new Event("profile-changed"));
      return report(
        (err as Error).name === "AbortError"
          ? t("保存超时，请刷新列表确认结果。")
          : t("请刷新列表确认结果。"),
      );
    }
    if (err instanceof ApiError) {
      if (reviewIssue(err))
        return report(
          err.code === "profile_changed"
            ? t("环境已变更，草稿已保留。")
            : err.message,
        );
      if (err.code === "create_conflict" || err.code === "profile_changed") {
        saveBlocked.value = true;
        if (err.code === "create_conflict")
          window.dispatchEvent(new Event("profile-changed"));
        return report(err.message);
      }
      if (preferenceErrors[err.code])
        return report(err.message, 4, preferenceErrors[err.code]);
      if (err.code === "proxy_missing") {
        dropDeletedRoute();
        return report(err.message, 2, "proxy-source");
      }
      if (err.code === "invalid_url") return report(err.message, 0, "urls");
      if (err.code === "invalid_platform")
        return report(err.message, 0, "env-platform");
      if (
        err.code === "account_name_taken" ||
        (checked && err.code === "invalid_account")
      )
        return report(err.message, 0, "platform-user");
      if (err.code === "invalid_account") return report(err.message, 0);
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
    :busy="loading || creatingGroup"
    :dirty="dirty"
    @closing="cookieFields?.cancelBackup()"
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
      @submit.prevent="save()"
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
          v-if="error || canReview"
          role="alert"
          tabindex="-1"
          class="alert"
        >
          <PhWarningCircle />{{ error || t("草稿已保留。") }}
          <AButton
            v-if="canReview"
            id="review-conflict"
            type="link"
            html-type="button"
            size="small"
            :disabled="loading || creatingGroup"
            @click="reviewing = true"
            >{{ t("核对更改") }}</AButton
          >
        </p>
        <div
          ref="scroller"
          class="section-scroller"
          @keydown.shift.tab="tabKey"
          @scroll.passive="navigateOnScroll"
        >
          <fieldset :key="fieldsRevision" :disabled="loading">
            <section id="section-0" data-section="0" aria-labelledby="basic-h">
              <h3 id="basic-h">{{ t("基础设置") }}</h3>
              <div v-if="preset" class="reuse-note" role="status">
                <PhInfo aria-hidden="true" :size="16" />
                <div>
                  {{
                    t(
                      "已沿用分组、标签、窗口和浏览设置。请重新填写名称、网址和账号。",
                    )
                  }}
                  <button
                    v-if="
                      preset.protocol !== 'direct' &&
                      draft.proxyFields.address.protocol !== 'direct' &&
                      !draft.server
                    "
                    type="button"
                    class="reuse-proxy"
                    @click="jump(2)"
                  >
                    {{ t("原代理未复制。请选择代理或手动切换为直连。") }}
                  </button>
                </div>
              </div>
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
                <div class="editor-tags">
                  <ProfileTags
                    v-model="draft.tags"
                    :choices="meta.tags"
                    :disabled="loading || !metaReady"
                    @created="tagCreated"
                  />
                  <p v-if="metaError" role="alert" class="note">
                    {{ metaError }}
                    <AButton
                      type="link"
                      size="small"
                      :disabled="loading"
                      @click="loadMeta"
                      >{{ t("重试") }}</AButton
                    >
                  </p>
                  <p v-else-if="unlisted.length" role="status" class="note">
                    <PhInfo aria-hidden="true" />
                    <span
                      >{{ t("未登记的标签") }} ·
                      <bdi>{{ unlisted.join(", ") }}</bdi></span
                    >
                  </p>
                </div>
                <div class="preference">
                  <label for="env-group">{{ t("分组") }}</label>
                  <div class="field-actions">
                    <ASelect
                      id="env-group"
                      v-model:value="draft.groupId"
                      v-bind="fieldState('env-group')"
                      :disabled="loading"
                      show-search
                      option-filter-prop="label"
                      :options="groupOptions"
                      @change="clearError"
                    />
                    <AButton
                      id="new-group"
                      :aria-label="t('新建分组')"
                      :title="t('新建分组')"
                      aria-haspopup="dialog"
                      :disabled="loading"
                      @click="newGroup = { name: '', error: '' }"
                      ><template #icon><PhPlus aria-hidden="true" /></template
                    ></AButton>
                  </div>
                </div>
                <div class="preference">
                  <label for="env-platform">{{ t("平台") }}</label>
                  <AInput
                    id="env-platform"
                    v-model:value="draft.platform"
                    v-bind="fieldState('env-platform')"
                    :maxlength="128"
                    list="profile-sites"
                    :placeholder="t('平台名称或域名')"
                  />
                  <datalist id="profile-sites">
                    <option v-for="site in sites" :key="site" :value="site" />
                  </datalist>
                </div>
                <AccountFields
                  ref="accountFields"
                  @confirm-check="save"
                  :draft="draft"
                  :selected="selected"
                  :disabled="loading"
                  :invalid="invalid === 'platform-user'"
                  @keep="invalid === 'platform-user' && clearError()"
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
                    v-bind="numberField('wait')"
                    :disabled="loading"
                    :min="0"
                    :max="3600"
                    :step="1"
                    inputmode="decimal"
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
                  <div class="field-actions">
                    <ATextarea
                      id="urls"
                      v-model:value="draft.urls"
                      @paste="pasteUrls"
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
                  <StartUrlFields
                    v-model="draft.urls"
                    v-model:expanded="urlListOpen"
                    :disabled="loading"
                    @change="clearError"
                  />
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
                  :input-prefix="cookiePrefix"
                  :draft="draft"
                  :invalid="invalid"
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
                v-model:remembered-window="rememberedWindow"
                :saved-window="selected?.startup?.windowSize"
                :draft="draft"
                :invalid="invalid"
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
                    :key="'width' + sizeRevision"
                    id="width"
                    v-model:value="draft.size[0]"
                    :disabled="loading"
                    v-bind="numberField('width')"
                    :min="320"
                    :max="4096"
                    :precision="0"
                    inputmode="numeric"
                  />
                </div>
                <div class="preference">
                  <label for="height">{{ t("固定高度（px）") }}</label>
                  <AInputNumber
                    :key="'height' + sizeRevision"
                    id="height"
                    v-model:value="draft.size[1]"
                    :disabled="loading"
                    v-bind="numberField('height')"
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
    <EditorConflict
      v-if="reviewing && selected && !masked"
      :original="selected"
      :draft="reviewDraft"
      :request="editorRequest"
      @dismiss="reviewing = false"
      @reload="reloadReviewed"
    />
    <Modal
      v-if="newGroup"
      :title="t('新建分组')"
      :busy="creatingGroup"
      @dismiss="closeGroup"
    >
      <form @submit.prevent="createGroup" autocomplete="off">
        <section class="dialog-body">
          <label for="group-name">{{ t("分组名称") }}</label>
          <AInput
            id="group-name"
            v-model:value="newGroup.name"
            required
            autofocus
            :readonly="creatingGroup"
            :maxlength="100"
            :aria-invalid="duplicateGroup"
            :status="duplicateGroup ? 'error' : undefined"
            :aria-describedby="
              groupError ? 'group-help group-error' : 'group-help'
            "
            @input="newGroup.error = ''"
            @keydown.enter.stop="submitOnEnter($event, createGroup)"
          />
          <p class="hint" id="group-help">
            {{ t("分组会立即创建，放弃环境更改后仍会保留。") }}
          </p>
          <p v-if="groupError" role="alert" class="alert" id="group-error">
            {{ groupError }}
          </p>
        </section>
        <div class="actions">
          <AButton :disabled="creatingGroup" @click="closeGroup">{{
            t("取消")
          }}</AButton>
          <AButton
            type="primary"
            html-type="submit"
            :loading="creatingGroup"
            :disabled="!newGroup.name.trim() || duplicateGroup"
            >{{ t("创建分组") }}</AButton
          >
        </div>
      </form>
    </Modal>
    <Modal
      v-if="urlPaste"
      :title="t('拆分启动网址？')"
      @dismiss="urlPaste = undefined"
    >
      <section class="dialog-body">
        <p v-if="urlPaste.tooMany" role="alert" class="alert">
          {{ t("最多填写 12 个启动网址。") }}
        </p>
        <p>{{ t("逗号属于网址本身时，请选原样粘贴。") }}</p>
        <ol
          v-if="!urlPaste.tooMany"
          class="url-preview"
          dir="ltr"
          tabindex="0"
          :aria-label="t('启动网址')"
        >
          <li v-for="(url, i) in urlPaste.urls" :key="i">
            <bdi>{{ url }}</bdi>
          </li>
        </ol>
      </section>
      <div class="actions">
        <AButton autofocus @click="urlPaste = undefined">{{
          t("取消")
        }}</AButton>
        <AButton
          :disabled="urlPaste.originalTooLong"
          @click="acceptPaste('original')"
          >{{ t("原样粘贴") }}</AButton
        >
        <AButton
          type="primary"
          :disabled="urlPaste.tooMany"
          @click="acceptPaste('split')"
          >{{ t("拆分粘贴") }}</AButton
        >
      </div>
    </Modal>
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
          :disabled="saveDisabled"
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
.editor-tags {
  min-width: 0;
}
.reuse-note {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  background: var(--co-selected);
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 12px;
  color: var(--co-secondary-text);
  line-height: 1.6;
  font-size: 13px;
}
.reuse-note > svg {
  flex-shrink: 0;
  margin-top: 2px;
  color: var(--co-accent);
}
.reuse-proxy {
  display: block;
  border: 0;
  background: none;
  text-align: start;
  padding: 0;
  line-height: inherit;
  color: var(--co-accent-strong);
  cursor: pointer;
}
.reuse-proxy:hover {
  text-decoration: underline;
}
.editor-tags .note {
  margin-top: 6px;
  overflow-wrap: anywhere;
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

.url-preview {
  margin-block: 12px;
  max-height: min(38dvh, 300px);
  overflow-y: auto;
  overflow-wrap: anywhere;
  padding: 8px 12px 8px 36px;
  background: var(--co-surface);
  border: 1px solid var(--co-border);
  border-radius: var(--co-radius-md);
  line-height: 1.6;
  font-size: 13px;
}
.url-preview li + li {
  margin-top: 6px;
}
@media (max-width: 768px), (pointer: coarse) and (max-height: 540px) {
  .url-preview {
    margin-block-end: 0;
    max-height: none;
    overflow: visible;
  }
}
.field-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.field-actions button {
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
