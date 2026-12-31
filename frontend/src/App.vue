<script setup lang="ts">
import {
  computed,
  ref,
  shallowRef,
  onMounted,
  onBeforeUnmount,
  nextTick,
  watch,
  defineAsyncComponent,
} from "vue";
import {
  ConfigProvider as AConfigProvider,
  Select as ASelect,
  Button as AButton,
  Input as AInput,
  InputPassword as AInputPassword,
  Textarea as ATextarea,
} from "ant-design-vue";
import {
  PhMagnifyingGlass,
  PhPlus,
  PhTag,
  PhChartBar,
  PhBrowsers,
  PhFolderSimple,
  PhX,
  PhPencilSimple,
  PhTrash,
  PhArrowRight,
  PhWarningCircle,
  PhEyeSlash,
} from "@phosphor-icons/vue";
import { api, ApiError, type Env, type Group, type Tag } from "./api";
import { effectiveTheme } from "./appearance";
import { t, locale, antLocale } from "./i18n";
import { buildConsoleTheme } from "./theme";
import { notify, clearToasts } from "./toasts";
import { record, activity } from "./activity";
import markUrl from "./mark.svg?no-inline";

import Modal from "./Modal.vue";
import CacheReview from "./CacheReview.vue";
import PrivacyNotice from "./PrivacyNotice.vue";
import { beginControlSync, clearControlTickets } from "./controlTickets";
import PanelDrawer from "./PanelDrawer.vue";
import ToastHost from "./ToastHost.vue";
import ThemeButton from "./ThemeButton.vue";
import LanguageSwitcher from "./LanguageSwitcher.vue";
import EnvironmentList from "./EnvironmentList.vue";
import { reusableSettings, type ReusableSettings } from "./reusableSettings";
const Workspace = defineAsyncComponent(() => import("./Workspace.vue"));
const ResourceDrawer = defineAsyncComponent(
  () => import("./ResourceDrawer.vue"),
);
const TagManager = defineAsyncComponent(() => import("./TagManager.vue"));
const BrowsingDrawer = defineAsyncComponent(
  () => import("./BrowsingDrawer.vue"),
);
const OrganizeDrawer = defineAsyncComponent(
  () => import("./OrganizeDrawer.vue"),
);
const envList = ref<InstanceType<typeof EnvironmentList>>();
const selection = ref<Env[]>([]);
const EnvironmentEditor = defineAsyncComponent(
  () => import("./EnvironmentEditor.vue"),
);
const ProfileDetails = defineAsyncComponent(
  () => import("./ProfileDetails.vue"),
);
const Viewer = defineAsyncComponent(() => import("./Viewer.vue"));
const config = computed(() =>
  buildConsoleTheme(effectiveTheme.value, locale.value),
);
watch(
  locale,
  () => {
    document.title = t("控制台") + " · BoringBrowser";
  },
  { immediate: true },
);
const auth = ref(false),
  checking = ref(true),
  password = ref(""),
  loading = ref(false),
  starting = ref("");
const maskKey = "boringbrowser.masked";
function readMask() {
  try {
    return sessionStorage.getItem(maskKey) === "yes";
  } catch {
    return false;
  }
}
const error = ref(""),
  stale = ref(false),
  masked = ref(readMask());
watch(
  masked,
  (value) => {
    // Drawers and keyboard shortcuts share the same privacy boundary.
    confirmClear.value = false;
    nextContext.value = query.value = "";
    tagFilter.value = undefined;
    try {
      if (value) sessionStorage.setItem(maskKey, "yes");
      else sessionStorage.removeItem(maskKey);
    } catch {
      /* Do not persist when storage is blocked. */
    }
  },
  { flush: "sync" },
);
const groups = ref<Group[]>([]),
  // Sync replaces the whole snapshot. Editors work on separate drafts.
  envs = shallowRef<Env[]>([]),
  section = ref("all"),
  group = ref(""),
  query = ref("");

const search = ref<HTMLInputElement>();
const tagFilter = ref<Pick<Tag, "id" | "tagName">>();
const clearTagButton = ref<HTMLButtonElement>();
// Page, sort and selection belong to one exact filter scope.
const listKey = computed(() =>
  JSON.stringify([section.value, group.value, tagFilter.value?.id]),
);
const preset = shallowRef<ReusableSettings>();
type DetailsOrigin = { id: string; action: "edit" | "reuse"; top: number };
let editorOrigin: DetailsOrigin | undefined;
let returning: DetailsOrigin | undefined;
const detailsActions = ref<HTMLElement>();
watch(
  [query, masked, section, group, tagFilter],
  () => {
    returning = undefined;
  },
  { flush: "sync" },
);
// Ant mounts the footer while it is still hidden. Restore only after the
// panel opens, before the generic drawer chooses its default focus target.
function restoreDetails() {
  const back = returning;
  const actions = detailsActions.value;
  if (
    !actions ||
    !back ||
    modal.value !== "details" ||
    selected.value?.id !== back.id ||
    masked.value
  )
    return;
  returning = undefined;
  const panel = actions.closest(".ant-drawer-content");
  const body = panel?.querySelector<HTMLElement>(".ant-drawer-body");
  if (body) body.scrollTop = back.top;
  const focused = document.activeElement;
  if (
    focused &&
    panel?.contains(focused) &&
    focused !== panel &&
    !focused.matches(".ant-drawer-close")
  )
    return;
  actions
    .querySelector<HTMLElement>('[data-detail-action="' + back.action + '"]')
    ?.focus({ preventScroll: true });
}
type Action =
  "details" | "view" | "cookies" | "stop" | "cache" | "delete" | "edit" | "id";
const modal = ref<
    | Action
    | "resources"
    | "tags"
    | "browsing"
    | "organize"
    | "group"
    | "deleteGroup"
    | ""
  >(""),
  selected = ref<Env>(),
  groupName = ref(""),
  groupSort = ref(""),
  groupEdit = ref("");
const cookies = ref(""),
  context = ref("default"),
  confirmClear = ref(false),
  nextContext = ref(""),
  cleared = ref<number>(),
  cacheBlocked = ref(false);

const displayGroups = computed(() =>
  groups.value.map((g, i) => ({
    ...g,
    groupName: masked.value
      ? t("分组 {n}", { n: i + 1 })
      : g.id === "default" && g.groupName === "未分组"
        ? t("未分组")
        : g.groupName,
  })),
);
const groupNames = computed(
  () => new Map(displayGroups.value.map((g) => [g.id, g.groupName])),
);
let opener: HTMLElement | null = null;
watch(
  modal,
  (value, previous) => {
    if (
      value &&
      !previous &&
      !opener &&
      document.activeElement instanceof HTMLElement
    )
      opener = document.activeElement;
  },
  { flush: "sync" },
);
watch(
  [modal, loading],
  async ([panel, busy]) => {
    if (panel || busy || !opener) return;
    const last = opener;
    opener = null;
    await nextTick();
    if (!auth.value || modal.value || document.activeElement !== document.body)
      return;
    const target =
      last.isConnected && !last.matches(":disabled") && last !== document.body
        ? last
        : document.querySelector<HTMLElement>(".co-page-header button.ant-btn");
    target?.focus({ preventScroll: true });
  },
  { flush: "post" },
);
function toggleMask() {
  masked.value = !masked.value;
}
function present(e: Env): Env {
  const groupName = groupNames.value.get(e.groupId) ?? t("未分组");
  if (!masked.value) return groupName === e.groupName ? e : { ...e, groupName };
  const hidden = t("已隐藏");
  return {
    ...e,
    groupName,
    name: t("环境 #{n}", { n: e.seq }),
    remark: "",
    platform: "",
    tagNames: [],
    urls: [],
    proxy: e.proxy ? { ...e.proxy, server: hidden } : null,
    instance: e.instance
      ? { ...e.instance, proxyServer: e.instance.proxyServer ? hidden : null }
      : null,
  };
}
const presented = computed(() => envs.value.map(present));
// Imported tags can share a name. Losing the last reference must leave an
// empty result, never silently expand the scope of a batch operation.
const tagged = computed(() => {
  const tag = tagFilter.value;
  return tag
    ? presented.value.filter((e) => e.tags?.includes(tag.id))
    : presented.value;
});
function updateTagLabel() {
  const tag = tagFilter.value;
  if (!tag) return;
  const first = tagged.value[0];
  const name = first?.tagNames?.[first.tags?.indexOf(tag.id) ?? -1];
  if (name) tag.tagName = name;
}
const rows = computed(() => {
  const q = query.value.trim().toLowerCase();
  const active = section.value === "running";
  const groupId = group.value;
  if (!q && !active && !groupId) return tagged.value;
  return tagged.value.filter(
    (e) =>
      (!active || e.instance) &&
      (!groupId || groupId === e.groupId) &&
      (!q ||
        [
          e.name,
          e.groupName,
          e.remark,
          e.platform || "",
          ...(e.tagNames || []),
          e.id,
          String(e.seq),
          "#" + e.seq,
        ].some((v) => v.toLowerCase().includes(q))),
  );
});
const counts = computed(() => {
  const totals = new Map<string, number>();
  for (const e of envs.value)
    totals.set(e.groupId, (totals.get(e.groupId) ?? 0) + 1);
  return totals;
});
const running = computed(() => envs.value.filter((e) => e.instance).length);

const label = computed(
  () =>
    groupNames.value.get(group.value) ??
    t(
      section.value === "groups"
        ? "分组管理"
        : section.value === "running"
          ? "运行中"
          : "全部环境",
    ),
);
const heading = computed(() =>
  modal.value === "view"
    ? (selected.value?.name ?? t("查看与接管"))
    : t(
        {
          group: groupEdit.value ? "编辑分组" : "新建分组",
          deleteGroup: "删除分组",
          details: "环境详情",
          id: "环境 ID",
          stop: "停止实例",
          cache: "清理缓存",
          delete: "删除环境",
          cookies: "管理 Cookie",
          organize: "批量整理",
          browsing: "批量设置",
          tags: "标签管理",
          resources: "资源用量",
          edit: "",
          "": "",
        }[modal.value],
      ),
);
function navigate(k: string, g?: string) {
  if (k !== section.value || g === undefined) tagFilter.value = undefined;
  section.value = k;
  group.value = g ?? "";
  query.value = error.value = "";
}
function feedback(key: string) {
  notify(t(key));
  record(key);
}
function allowDetails() {
  if (!masked.value) return true;
  notify(t("请先关闭隐私模式。"), "info");
  return false;
}
function close() {
  editorOrigin = returning = undefined;
  modal.value = "";
  error.value = "";
  selected.value = undefined;
  preset.value = undefined;
  selection.value = [];
  measuredProfiles.value = [];
  selectedCatalog.value = "";
  groupSort.value =
    groupName.value =
    groupEdit.value =
    cookies.value =
    nextContext.value =
      "";
  confirmClear.value = false;
  cleared.value = undefined;
  cacheBlocked.value = false;
}
function show(e: Env | undefined, key: Action) {
  if (!allowDetails()) return;
  close();
  selected.value = e;
  modal.value = key;
  context.value = "default";
}
function editFromDetails(
  env: Env,
  action: DetailsOrigin["action"],
  event: MouseEvent,
) {
  if (
    !allowDetails() ||
    loading.value ||
    modal.value !== "details" ||
    selected.value?.id !== env.id
  )
    return;
  if (action === "edit" && env.instance) return;
  const body = (event.currentTarget as HTMLElement | null)
    ?.closest(".ant-drawer-content")
    ?.querySelector<HTMLElement>(".ant-drawer-body");
  const top = body?.scrollTop ?? 0;
  show(action === "edit" ? env : undefined, "edit");
  if (action === "reuse") preset.value = reusableSettings(env);
  // Keep the navigation target in memory, never the draft in browser history.
  editorOrigin = { id: env.id, action, top };
}
function openBatch(rows: Env[], kind: "organize" | "cache" | "browsing") {
  if (!allowDetails() || loading.value || !rows.length) return;
  if (kind === "organize" && !catalogRevision) {
    void run(refresh, false);
    return;
  }
  close();
  selection.value = rows;
  selectedCatalog.value = catalogRevision;
  modal.value = kind;
}
function batchSaved(kind: "organize" | "browsing", updated: number) {
  if (!auth.value || modal.value !== kind) return;
  envList.value?.clearSelection();
  close();
  record(kind === "organize" ? "批量整理" : "批量设置");
  notify(t("已更新 {n} 个环境", { n: updated }));
  void run(refresh, false);
}
const measuredProfiles = shallowRef<Env[]>([]);
function openResources() {
  if (!allowDetails() || loading.value || !rows.value.length) return;
  close();
  measuredProfiles.value = rows.value.filter((row) => row.instance);
  modal.value = "resources";
}
function openTags() {
  if (!allowDetails()) return;
  close();
  modal.value = "tags";
}
function viewTag(tag: Tag) {
  if (!auth.value || modal.value !== "tags" || masked.value || loading.value)
    return;
  close();
  navigate("all");
  tagFilter.value = { id: tag.id, tagName: tag.tagName };
  // Profiles may have changed while only the drawer's session was polled.
  void run(() => refresh(false, true), false);
  nextTick(() => clearTagButton.value?.focus({ preventScroll: true }));
}
function clearTagFilter() {
  tagFilter.value = undefined;
  nextTick(() => search.value?.focus({ preventScroll: true }));
}
function groupForm(g?: Group, remove = false) {
  if (!allowDetails()) return;
  close();
  groupEdit.value = g?.id || "";
  groupName.value =
    groups.value.find((row) => row.id === g?.id)?.groupName ?? "";
  groupSort.value = g?.sortNum?.toString() ?? "";
  selectedCatalog.value = catalogRevision;
  modal.value = remove ? "deleteGroup" : "group";
}

type LiveInstance = NonNullable<Env["instance"]> & { id: string };
type SyncCursor = { revision: string; profilesRevision?: string };
type ConsoleSync = SyncCursor &
  (
    | { groups: Group[]; environments: Env[]; catalogRevision: string }
    | { groups?: never; instances?: LiveInstance[] }
  );
let cursor: SyncCursor | undefined;
function liveIds(next: ConsoleSync) {
  if (typeof next.revision !== "string" || !next.revision) return;
  const rows = next.groups ? next.environments : next.instances;
  if (!Array.isArray(rows)) return;
  if ("groups" in next) {
    if (
      !Array.isArray(next.groups) ||
      !("catalogRevision" in next) ||
      typeof next.catalogRevision !== "string" ||
      !next.catalogRevision ||
      "instances" in next
    )
      return;
  } else if ("environments" in next) return;
  const active = new Set<string>();
  const ids = new Set<string>();
  for (const row of rows) {
    if (!row?.id || typeof row.id !== "string" || ids.has(row.id)) return;
    if ("instance" in row !== !!next.groups) return;
    ids.add(row.id);
    const instance = "instance" in row ? row.instance : row;
    if (instance === null) continue;
    const id = instance?.instanceId;
    if (!id || typeof id !== "string" || active.has(id)) return;
    if ("id" in instance && instance.id !== row.id) return;
    active.add(id);
  }
  return active;
}
function mergeInstances(rows: Env[], instances: LiveInstance[]) {
  const live = new Map<string, LiveInstance>();
  for (const instance of instances) {
    if (!instance?.id || !instance.instanceId || live.has(instance.id))
      throw new Error(t("服务暂不可用。"));
    live.set(instance.id, instance);
  }
  const updated = rows.map((row) => {
    const instance = live.get(row.id) ?? null;
    if (instance) live.delete(row.id);
    // Don't mutate snapshots held by the drawer or an in-flight operation.
    return instance === row.instance ? row : { ...row, instance };
  });
  if (live.size) throw new Error(t("服务暂不可用。"));
  return updated;
}
let catalogRevision = "";
const selectedCatalog = ref("");
let refreshController: AbortController | undefined;
let mounted = false;
let timer = 0;
function cancelRefresh() {
  clearTimeout(timer);
  refreshController?.abort();
  refreshController = undefined;
}
async function refresh(probe = false, incremental = false) {
  cancelRefresh();
  const read = new AbortController();
  refreshController = read;
  const deadline = window.setTimeout(() => read.abort(), 15000);
  try {
    if (probe) {
      // Check the session without replacing an open form or its draft.
      await api("v1/health", {}, read.signal);
      return;
    }
    const previous = incremental && catalogRevision ? cursor : undefined;
    const pruneTickets = beginControlSync();
    const next = await api<ConsoleSync>(
      "v1/console/sync",
      previous ?? {},
      read.signal,
    );
    if (read !== refreshController) return;
    read.signal.throwIfAborted();
    if (next.groups) {
      cursor = { revision: next.revision };
      if (next.profilesRevision)
        cursor.profilesRevision = next.profilesRevision;
      catalogRevision = next.catalogRevision;
      groups.value = next.groups;
      envs.value = next.environments;
      updateTagLabel();
      if (group.value && !next.groups.some((g) => g.id === group.value))
        navigate("all", "");
    } else if (previous?.profilesRevision && next.instances) {
      envs.value = mergeInstances(envs.value, next.instances);
      cursor = { ...previous, revision: next.revision };
    } else if (
      !previous ||
      next.instances ||
      previous.revision !== next.revision
    ) {
      throw new Error(t("服务暂不可用。"));
    }
    if (pruneTickets) {
      const active = liveIds(next);
      if (active) pruneTickets(active);
    }
    auth.value = true;
    stale.value = false;
    return true;
  } catch (e) {
    if (read === refreshController) {
      cursor = undefined;
      stale.value = true;
      throw e;
    }
  } finally {
    clearTimeout(deadline);
    if (read === refreshController) {
      refreshController = undefined;
      // A probe started in a drawer cannot refresh a newly visible list.
      if (probe && !modal.value) sync();
      else scheduleSync();
    }
  }
}

function expired() {
  const active = auth.value;
  signOut();
  if (active) error.value = t("登录已过期，请重新登录。");
}
function signOut() {
  clearControlTickets();
  opener = null;
  cancelRefresh();
  close();
  auth.value = stale.value = false;
  cursor = undefined;
  catalogRevision = "";
  envs.value = [];
  groups.value = [];
  clearToasts();
  activity.value = [];
  password.value = "";
  masked.value = false;
  navigate("all");
}
async function run(task: () => Promise<unknown>, reload = true, success = "") {
  if (loading.value) return;
  cancelRefresh();
  loading.value = true;
  error.value = "";
  const signedIn = auth.value;
  try {
    await task();
    if (success && auth.value) feedback(success);
    if (reload) await refresh(false, true);
  } catch (e) {
    if (signedIn && !auth.value) return;
    if (auth.value) record("操作失败", true);
    error.value =
      (e as Error).name === "AbortError"
        ? t("连接超时，请重试。")
        : (e as Error).message;
  } finally {
    loading.value = false;
    scheduleSync();
  }
}
function canSync() {
  return (
    mounted &&
    auth.value &&
    !loading.value &&
    !document.hidden &&
    !refreshController
  );
}
function scheduleSync() {
  clearTimeout(timer);
  if (canSync()) timer = window.setTimeout(sync, 8000);
}
function sync() {
  clearTimeout(timer);
  if (canSync())
    void refresh(!!modal.value, true).catch(() => {
      /* The connection indicator offers a retry. */
    });
}
function refreshAfterConflict() {
  // The open drawer owns its snapshot. Only update the list behind it.
  if (auth.value)
    void refresh().catch(() => {
      /* refresh marks the list stale and exposes the retry control. */
    });
}
function shortcut(event: KeyboardEvent) {
  if (
    event.key !== "/" ||
    event.metaKey ||
    event.ctrlKey ||
    event.altKey ||
    event.isComposing ||
    !auth.value ||
    modal.value ||
    event.target instanceof HTMLInputElement ||
    event.target instanceof HTMLTextAreaElement ||
    !search.value
  )
    return;
  event.preventDefault();
  search.value.focus();
  search.value.select();
}

onMounted(async () => {
  mounted = true;
  window.addEventListener("signed-out", expired);
  window.addEventListener("profile-changed", refreshAfterConflict);
  window.addEventListener("keydown", shortcut);
  document.addEventListener("visibilitychange", sync);
  try {
    await refresh();
  } catch {
    error.value = t("服务暂不可用，请检查连接。");
  } finally {
    checking.value = false;
  }
});
onBeforeUnmount(() => {
  mounted = false;
  cancelRefresh();
  clearToasts();
  window.removeEventListener("signed-out", expired);
  window.removeEventListener("profile-changed", refreshAfterConflict);
  window.removeEventListener("keydown", shortcut);
  document.removeEventListener("visibilitychange", sync);
});
async function start(e: Env, once?: string) {
  if (loading.value || !auth.value) return;
  const single = once !== undefined;
  if (
    single &&
    (masked.value ||
      modal.value !== "details" ||
      selected.value?.id !== e.id ||
      e.instance ||
      !e.revision)
  )
    return;
  starting.value = e.id;
  try {
    await run(
      async () => {
        const body = single
          ? {
              id: e.id,
              revision: e.revision,
              ignore_urls: true,
              ...(once ? { start_url: once } : {}),
            }
          : { id: e.id };
        await api("v1/console/start", body);
        if (single && modal.value === "details" && selected.value?.id === e.id)
          close();
      },
      true,
      "已启动环境",
    );
  } finally {
    starting.value = "";
  }
}
async function copyId(e: Env) {
  if (!allowDetails()) return;
  try {
    await navigator.clipboard.writeText(e.id);
    if (auth.value) feedback("已复制环境 ID");
  } catch {
    if (!auth.value || modal.value) return;
    show(e, "id");
    await nextTick();
    document.querySelector<HTMLInputElement>("#copy-id")?.select();
  }
}
function saved() {
  const message = selected.value ? "已保存环境" : "已创建环境";
  close();
  feedback(message);
  void run(refresh, false);
}
function catalogChanged() {
  // Groups and tags persist even if the operator discards the profile.
  cancelRefresh();
  cursor = undefined;
  catalogRevision = "";
  scheduleSync();
}
async function dismissEditor() {
  const back = modal.value === "edit" ? editorOrigin : undefined;
  close();
  if (!back || !auth.value || masked.value) {
    if (!catalogRevision && auth.value) void run(refresh, false);
    return;
  }
  returning = back;
  const synced = await refresh(false, !!catalogRevision).catch(() => false);
  // A superseded refresh or another user action invalidates this navigation.
  if (returning !== back) return;
  returning = undefined;
  if (!synced || modal.value || !auth.value || masked.value) return;
  const current = envs.value.find((row) => row.id === back.id);
  if (current) {
    show(current, "details");
    returning = back;
  }
}
function groupCreated(item: Group) {
  catalogChanged();
  if (!groups.value.some((g) => g.id === item.id)) groups.value.push(item);
  feedback("已创建分组");
}
async function saveGroup() {
  if (!groupName.value.trim()) throw new Error(t("请填写分组名称。"));
  const sort = groupSort.value.trim();
  if (sort && (!/^-?\d+$/.test(sort) || !Number.isSafeInteger(Number(sort))))
    throw new Error(t("排序值应为整数。"));
  await api(groupEdit.value ? "group/edit" : "group/add", {
    id: groupEdit.value,
    groupName: groupName.value.trim(),
    sortNum: sort ? Number(sort) : null,
    catalogRevision: selectedCatalog.value,
  });
  close();
}
async function confirmAction() {
  if (modal.value === "deleteGroup")
    await api("group/delete", {
      id: groupEdit.value,
      catalogRevision: selectedCatalog.value,
    });
  else if (modal.value === "stop")
    await api("v1/stop", {
      id: selected.value!.id,
      instanceId: selected.value!.instance!.instanceId,
    });
  else if (modal.value === "delete")
    await api("v1/environments/delete", {
      id: selected.value!.id,
      revision: selected.value!.revision,
    });
  close();
}
const cacheRows = computed(() =>
  selected.value ? [selected.value] : selection.value,
);
function invalidateCacheReview(reason: Error) {
  cacheBlocked.value = true;
  error.value = reason.message;
  envList.value?.clearSelection();
  if (!(reason instanceof ApiError && reason.code === "profile_changed"))
    refreshAfterConflict();
}
async function clearCache(includeExtensionCache: boolean) {
  const profiles = cacheRows.value;
  if (!profiles.length || cacheBlocked.value) return;
  // A timed out write may already have committed. Require a fresh review.
  const controller = new AbortController();
  const deadline = window.setTimeout(() => controller.abort(), 30000);
  let result: { directories: number };
  try {
    result = await api<{ directories: number }>(
      "v1/environments/clear-cache",
      {
        ids: profiles.map((p) => p.id),
        revisions: Object.fromEntries(profiles.map((p) => [p.id, p.revision])),
        includeExtensionCache,
      },
      controller.signal,
    );
  } catch (reason) {
    if (cacheRows.value !== profiles || modal.value !== "cache") return;
    const failure =
      reason instanceof ApiError
        ? reason
        : new Error(t("清理结果未知，请重新估算缓存。"));
    invalidateCacheReview(failure);
    throw failure;
  } finally {
    window.clearTimeout(deadline);
  }
  if (cacheRows.value === profiles && modal.value === "cache") {
    if (!selected.value) envList.value?.clearSelection();
    cleared.value = result.directories;
    record("清理缓存");
    await nextTick();
    document.getElementById("cache-done")?.focus();
  }
}

function changeContext(id: string) {
  context.value = id;
  nextContext.value = cookies.value = error.value = "";
  confirmClear.value = false;
}
function selectContext(value: unknown) {
  const id = String(value);
  if (id === context.value) return;
  if (!cookies.value.trim()) return changeContext(id);
  nextContext.value = id;
}
function confirmCookieChange() {
  if (nextContext.value) return changeContext(nextContext.value);
  confirmClear.value = false;
  void run(() => cookieOp("clear"), false, "已清理 Cookie");
}
async function cookieOp(action: string) {
  const payload = {
    id: selected.value!.id,
    instanceId: selected.value!.instance!.instanceId,
    context: context.value,
  };
  if (action === "get") {
    const values = await api("v1/cookies/get", payload);
    const link = document.createElement("a");
    link.href = URL.createObjectURL(
      new Blob([JSON.stringify(values, null, 2)], { type: "application/json" }),
    );
    link.download = "cookies.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  } else {
    let values: unknown;
    if (action === "set") {
      try {
        values = JSON.parse(cookies.value);
      } catch {
        throw new Error(t("Cookie 格式有误，请输入 JSON 数组。"));
      }
      if (!Array.isArray(values)) throw new Error(t("请使用 JSON 数组。"));
    }
    await api("v1/cookies/" + action, {
      ...payload,
      cookies: values,
    });
    if (action !== "clear" || !cookies.value.trim()) close();
  }
}

async function login() {
  await api("login", { password: password.value });
  password.value = "";
  record("登录");
}
async function logout() {
  await api("logout");
  signOut();
}
const blankTitle = computed(() =>
  t(
    query.value || tagFilter.value
      ? "没有匹配的环境"
      : section.value === "running"
        ? "暂无运行实例"
        : "此处还没有环境",
  ),
);
</script>
<template>
  <AConfigProvider
    :theme="config"
    :locale="antLocale"
    :auto-insert-space-in-button="false"
    :wave="{ disabled: true }"
  >
    <main v-if="checking" class="login">
      <p role="status">{{ t("正在连接…") }}</p>
    </main>
    <main v-else-if="!auth" class="login">
      <div class="login-options co-nav-right">
        <ThemeButton
          :light-label="t('切换浅色')"
          :dark-label="t('切换深色')"
          :system-label="t('跟随系统')"
        /><LanguageSwitcher />
      </div>
      <div class="login-card">
        <form @submit.prevent="run(login)">
          <div class="co-brand">
            <span class="co-brand-icon"><img :src="markUrl" alt="" /></span
            >BoringBrowser
          </div>
          <h1 class="co-page-title">{{ t("登录管理后台") }}</h1>
          <label for="admin-password">{{ t("管理员密码") }}</label>
          <AInputPassword
            id="admin-password"
            v-model:value="password"
            type="password"
            required
            autocomplete="current-password"
            :placeholder="t('输入密码')"
          />
          <p v-if="error" class="alert" role="alert">{{ error }}</p>
          <AButton
            type="primary"
            html-type="submit"
            block
            size="large"
            :loading="loading"
            :disabled="!password"
            >{{ t("登录") }}<PhArrowRight
          /></AButton>
        </form>
      </div>
    </main>
    <template v-else>
      <Workspace
        :section="section"
        :group="group"
        :groups="displayGroups"
        :counts="counts"
        :running="running"
        :total="envs.length"
        :busy="loading"
        :stale="stale"
        :popup="!!modal"
        :masked="masked"
        @navigate="navigate"
        @privacy="toggleMask"
        @logout="run(logout, false)"
        @refresh="run(refresh, false, '已刷新环境列表')"
      >
        <div class="co-page-header">
          <h1 class="co-page-title" :title="label">{{ label }}</h1>
          <div class="bb-toolbar">
            <div v-if="section !== 'groups'" class="search">
              <PhMagnifyingGlass :size="17" />
              <input
                ref="search"
                v-model="query"
                :type="masked ? 'password' : 'search'"
                :aria-label="t('搜索环境')"
                autocomplete="off"
                aria-keyshortcuts="/"
                :placeholder="t('搜索名称、分组或备注')"
                @keydown.esc.prevent="query = ''"
              />
              <button
                v-if="query"
                class="icon-button"
                :aria-label="t('清空关键词')"
                @click="
                  query = '';
                  search?.focus();
                "
              >
                <PhX />
              </button>
              <kbd v-else aria-hidden="true">/</kbd>
            </div>
            <AButton
              v-else
              class="manage-tags"
              :disabled="loading"
              @click="openTags"
            >
              <PhTag :size="16" />{{ t("标签管理") }}
            </AButton>
            <AButton
              v-if="section === 'running'"
              class="manage-resources"
              :disabled="loading || !rows.length"
              @click="openResources"
            >
              <PhChartBar :size="16" />{{ t("资源用量") }}
            </AButton>
            <AButton
              type="primary"
              :disabled="loading"
              @click="
                section === 'groups' ? groupForm() : show(undefined, 'edit')
              "
            >
              <PhPlus weight="bold" :size="16" />{{
                section === "groups" ? t("新建分组") : t("新建环境")
              }}
            </AButton>
          </div>
        </div>
        <p v-if="!modal && (error || stale)" role="alert" class="alert">
          <PhWarningCircle :size="17" />{{
            error || t("同步失败，当前显示上次加载的数据。")
          }}<button
            v-if="error"
            class="icon-button"
            :aria-label="t('关闭提示')"
            @click="error = ''"
          >
            <PhX />
          </button>
        </p>
        <p v-if="masked" class="note" role="status">
          <PhEyeSlash :size="16" />{{ t("隐私模式已开启，名称和代理已隐藏。")
          }}<button class="link" @click="toggleMask">
            {{ t("显示敏感信息") }}
          </button>
        </p>
        <div v-if="tagFilter && !masked" class="note tag-filter">
          <PhTag :size="16" aria-hidden="true" />
          <span role="status"
            >{{ t("标签") }} <bdi>{{ tagFilter.tagName }}</bdi> ·
            {{ t("{n} 个环境", { n: rows.length }) }}</span
          >
          <button
            ref="clearTagButton"
            type="button"
            class="link"
            @click="clearTagFilter"
          >
            <PhX :size="14" aria-hidden="true" />{{ t("清除标签筛选") }}
          </button>
        </div>
        <div v-if="section === 'groups'" class="table groups">
          <table :aria-label="t('分组管理')">
            <thead>
              <tr>
                <th>{{ t("分组名称") }}</th>
                <th>{{ t("环境数") }}</th>
                <th>{{ t("排序值") }}</th>
                <th>{{ t("操作") }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="g in displayGroups" :key="g.id">
                <td>
                  <button class="group-link" @click="navigate('all', g.id)">
                    <PhFolderSimple :size="18" /><span :title="g.groupName">{{
                      g.groupName
                    }}</span>
                  </button>
                </td>
                <td>{{ t("{n} 个环境", { n: counts.get(g.id) ?? 0 }) }}</td>
                <td class="group-order">
                  <span>{{ t("排序值") }} </span>{{ g.sortNum ?? 0 }}
                </td>
                <td>
                  <div class="buttons">
                    <button
                      class="icon-button"
                      :title="t('编辑分组')"
                      :aria-label="t('编辑分组')"
                      :disabled="loading"
                      @click="groupForm(g)"
                    >
                      <PhPencilSimple />
                    </button>
                    <button
                      v-if="g.id !== 'default'"
                      class="icon-button destructive"
                      :title="
                        counts.get(g.id)
                          ? t('请先移走组内环境。')
                          : t('删除空分组')
                      "
                      :aria-label="t('删除空分组')"
                      :disabled="loading || !!counts.get(g.id)"
                      @click="groupForm(g, true)"
                    >
                      <PhTrash />
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <EnvironmentList
          v-else-if="rows.length"
          :key="listKey"
          ref="envList"
          :filter-text="query"
          :rows="rows"
          :masked="masked"
          @organize="openBatch($event, 'organize')"
          @browsing="openBatch($event, 'browsing')"
          @caches="openBatch($event, 'cache')"
          :loading="loading"
          :starting="starting"
          @show="show"
          @start="start"
          @copy="copyId"
        />
        <section v-else class="empty">
          <PhBrowsers :size="42" weight="duotone" />
          <h2>{{ blankTitle }}</h2>
          <AButton v-if="query" @click="query = ''">{{
            t("清空搜索")
          }}</AButton>
          <AButton v-else-if="section === 'running'" @click="navigate('all')">{{
            t("查看全部环境")
          }}</AButton>
          <AButton
            v-else-if="!tagFilter"
            :disabled="loading"
            @click="show(undefined, 'edit')"
            ><PhPlus :size="16" />{{ t("创建第一个环境") }}</AButton
          >
        </section>
      </Workspace>
      <ToastHost />
      <EnvironmentEditor
        v-if="modal === 'edit'"
        v-model:masked="masked"
        :profiles="envs"
        :preset="preset"
        :selected="selected"
        :groups="groups"
        :group="group"
        @group-created="groupCreated"
        @tag-created="catalogChanged"
        @dismiss="dismissEditor"
        @saved="saved"
      />
      <ResourceDrawer
        v-else-if="modal === 'resources'"
        v-model:masked="masked"
        :rows="measuredProfiles"
        @dismiss="close"
      />
      <TagManager
        v-else-if="modal === 'tags'"
        v-model:masked="masked"
        @changed="catalogChanged"
        @filter="viewTag"
        @dismiss="dismissEditor"
      />
      <OrganizeDrawer
        v-else-if="modal === 'organize'"
        v-model:masked="masked"
        :rows="selection"
        :catalog-revision="selectedCatalog"
        :groups="displayGroups"
        @dismiss="close"
        @saved="batchSaved('organize', $event)"
      />
      <BrowsingDrawer
        v-else-if="modal === 'browsing'"
        v-model:masked="masked"
        :rows="selection"
        @dismiss="close"
        @saved="batchSaved('browsing', $event)"
      />
      <PanelDrawer
        v-else-if="
          selected &&
          (modal === 'cookies' || modal === 'view' || modal === 'details')
        "
        :key="modal"
        v-model:masked="masked"
        :dirty="modal === 'cookies' && !!cookies.trim()"
        :kind="modal"
        :title="heading"
        :busy="loading"
        @opened="restoreDetails"
        @dismiss="close"
      >
        <p v-if="error" role="alert" class="alert">
          <PhWarningCircle />{{ error }}
        </p>
        <ProfileDetails
          v-if="modal === 'details'"
          :env="selected"
          :busy="loading"
          :masked="masked"
          @start-once="start(selected, $event)"
        />
        <Viewer v-else-if="modal === 'view'" :env="selected" />
        <div v-else class="cookie-panel">
          <label for="cookie-context">{{ t("目标上下文") }}</label>
          <ASelect
            :value="context"
            id="cookie-context"
            :disabled="loading"
            @change="selectContext"
            :options="
              selected.instance?.contexts.map((value) => ({
                value,
                label: value,
              }))
            "
          />
          <label for="cookie-import">{{ t("导入 JSON 数组") }}</label>
          <ATextarea
            id="cookie-import"
            :disabled="loading"
            data-initial-focus
            v-model:value="cookies"
            :rows="12"
            @input="
              error = '';
              confirmClear = false;
            "
            spellcheck="false"
            autocomplete="off"
            :placeholder="t('仅限获准使用的测试数据')"
          />
          <p class="hint">{{ t("导出文件可能包含登录凭据，请妥善保管。") }}</p>
        </div>
        <template v-if="modal !== 'view'" #footer="{ dismiss }">
          <div v-if="modal === 'details'" ref="detailsActions" class="actions">
            <AButton @click="dismiss">{{ t("关闭") }}</AButton>
            <AButton
              data-detail-action="reuse"
              :disabled="loading"
              @click="editFromDetails(selected, 'reuse', $event)"
              >{{ t("复用设置") }}</AButton
            >
            <AButton
              type="primary"
              :data-detail-action="selected.instance ? 'view' : 'edit'"
              :disabled="loading"
              @click="
                selected.instance
                  ? show(selected, 'view')
                  : editFromDetails(selected, 'edit', $event)
              "
            >
              {{ selected.instance ? t("查看与接管") : t("编辑环境") }}
            </AButton>
          </div>
          <div v-else class="cookie-panel">
            <div class="actions">
              <AButton
                danger
                :disabled="loading"
                @click="confirmClear = true"
                >{{ t("清理") }}</AButton
              >
              <AButton
                :disabled="loading"
                @click="run(() => cookieOp('get'), false, '已导出 Cookie')"
                >{{ t("导出") }}</AButton
              >
              <AButton
                type="primary"
                :disabled="!cookies.trim() || loading"
                @click="run(() => cookieOp('set'), false, '已导入 Cookie')"
                >{{ t("导入") }}</AButton
              >
            </div>
          </div>
        </template>
      </PanelDrawer>
      <Modal
        v-else-if="modal"
        :title="masked ? t('敏感信息已隐藏') : heading"
        :busy="loading"
        @dismiss="close"
      >
        <PrivacyNotice v-if="masked" @reveal="toggleMask" />
        <template v-else>
          <p v-if="error" role="alert" class="alert">
            <PhWarningCircle />{{ error }}
          </p>
          <form
            v-if="modal === 'group'"
            @submit.prevent="
              run(saveGroup, true, groupEdit ? '已保存分组' : '已创建分组')
            "
          >
            <label for="group-name">{{ t("分组名称") }}</label>
            <AInput
              id="group-name"
              required
              autofocus
              v-model:value="groupName"
              :maxlength="100"
              @input="error = ''"
            />
            <label for="group-sort" class="sort-label">{{ t("排序值") }}</label>
            <AInput
              id="group-sort"
              v-model:value="groupSort"
              placeholder="0"
              autocomplete="off"
              aria-describedby="group-sort-help"
              @input="error = ''"
            />
            <small id="group-sort-help">{{
              t("越小越靠前，留空按 0 排序。")
            }}</small>
            <div class="actions">
              <AButton html-type="button" :disabled="loading" @click="close">{{
                t("取消")
              }}</AButton>
              <AButton
                type="primary"
                html-type="submit"
                :disabled="!groupName.trim()"
                :loading="loading"
                >{{ t("保存") }}</AButton
              >
            </div>
          </form>
          <div v-else-if="modal === 'id'">
            <label for="copy-id">{{ t("环境 ID") }}</label>
            <AInput
              readonly
              id="copy-id"
              :value="selected?.id"
              @focus="($event.target as HTMLInputElement).select()"
            />
            <div class="actions">
              <AButton type="primary" @click="close">{{ t("完成") }}</AButton>
            </div>
          </div>
          <div
            v-else-if="
              modal === 'delete' || modal === 'stop' || modal === 'deleteGroup'
            "
          >
            <p v-if="modal === 'delete'">
              {{
                t("删除「{name}」及其本地浏览数据？此操作无法撤销。", {
                  name: selected!.name,
                })
              }}
            </p>
            <p v-else-if="modal === 'stop'">
              {{
                t("停止「{name}」？正在执行的任务将中断。", {
                  name: selected!.name,
                })
              }}
            </p>
            <p v-else>
              {{
                t("删除空分组「{name}」？此操作无法撤销。", { name: groupName })
              }}
            </p>
            <div class="actions">
              <AButton autofocus :disabled="loading" @click="close">{{
                t("取消")
              }}</AButton>
              <AButton
                type="primary"
                danger
                :loading="loading"
                @click="
                  run(
                    confirmAction,
                    true,
                    modal === 'stop'
                      ? '已停止实例'
                      : modal === 'deleteGroup'
                        ? '已删除分组'
                        : '已删除环境',
                  )
                "
                >{{ modal === "stop" ? t("确认停止") : t("确认删除") }}</AButton
              >
            </div>
          </div>
          <div v-else-if="modal === 'cache'">
            <CacheReview
              v-if="cleared === undefined"
              :rows="cacheRows"
              :busy="loading"
              :blocked="cacheBlocked"
              @stale="invalidateCacheReview"
              @dismiss="close"
              @confirm="
                (extensions) => run(() => clearCache(extensions), false)
              "
            />
            <template v-else>
              <p role="status">
                {{
                  cleared
                    ? t("已清理 {n} 个缓存目录。", { n: cleared })
                    : t("没有可清理的缓存。")
                }}
              </p>
              <div class="actions">
                <AButton id="cache-done" type="primary" @click="close">{{
                  t("完成")
                }}</AButton>
              </div>
            </template>
          </div>
        </template>
      </Modal>
      <Modal
        v-if="!masked && modal === 'cookies' && (confirmClear || nextContext)"
        :title="
          nextContext
            ? t('切换上下文将丢弃尚未导入的 Cookie。')
            : t('清理所选上下文的全部 Cookie？')
        "
        :dismiss-on-backdrop="false"
        @dismiss="
          confirmClear = false;
          nextContext = '';
        "
      >
        <div class="actions">
          <AButton
            autofocus
            @click="
              confirmClear = false;
              nextContext = '';
            "
            >{{ t("取消") }}</AButton
          >
          <AButton danger type="primary" @click="confirmCookieChange">{{
            nextContext ? t("确认切换") : t("确认清理所选上下文")
          }}</AButton>
        </div>
      </Modal>
    </template>
  </AConfigProvider>
</template>
<style scoped>
.tag-filter {
  flex-wrap: wrap;
  padding-block: 4px;
}
.tag-filter span {
  flex: 1 1 8rem;
  min-width: 0;
}
.tag-filter button {
  min-height: 36px;
}
</style>
