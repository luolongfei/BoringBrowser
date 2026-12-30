<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { Button as AButton } from "ant-design-vue";
import {
  ApiError,
  modes,
  policies,
  type Env,
  type Group,
  type NamedProxy,
  type Tag,
} from "./api";
import { t } from "./i18n";
import Modal from "./Modal.vue";

export interface EditorCatalog {
  tags: Tag[];
  proxies: NamedProxy[];
  system: string;
  arch: string;
  canCheckProxy: boolean;
  createToken?: string;
}

type Visible = Pick<
  Env,
  | "name"
  | "groupId"
  | "groupName"
  | "tagNames"
  | "mode"
  | "policy"
  | "size"
  | "startup"
  | "browsing"
>;
const props = defineProps<{
  original: Env;
  draft: Visible;
  request: <T>(path: string, body: unknown, owner: AbortSignal) => Promise<T>;
}>();
const emit = defineEmits<{
  dismiss: [];
  reload: [item: Env, groups: Group[], catalog: EditorCatalog];
}>();
const current = ref<Env>();
const confirming = ref(false);
const loading = ref(false);
const message = ref<"missing" | "failed" | "changed">();
const lifetime = new AbortController();
function dismiss() {
  lifetime.abort();
  emit("dismiss");
}
onBeforeUnmount(() => lifetime.abort());

function validCatalog(item: Env, groups: Group[], meta: EditorCatalog) {
  if (
    !Array.isArray(groups) ||
    !Array.isArray(meta?.tags) ||
    !Array.isArray(meta.proxies)
  )
    return false;
  const labels = new Map(meta.tags.map((tag) => [tag.id, tag.tagName]));
  return (
    groups.some(
      (g) => g.id === item.groupId && g.groupName === item.groupName,
    ) &&
    (item.tags ?? []).every(
      (id, index) => item.tagNames?.[index] === (labels.get(id) ?? id),
    )
  );
}

async function review(discard = false) {
  const signal = lifetime.signal;
  if (loading.value || signal.aborted) return;
  const previous = current.value;
  if (discard && (!confirming.value || !previous || previous.instance !== null))
    return;
  confirming.value = false;
  current.value = undefined;
  loading.value = true;
  message.value = undefined;
  try {
    // Read only this profile on open. After confirmation, refresh the catalog
    // first and check the reviewed profile once more before discarding anything.
    const catalog = discard
      ? await Promise.all([
          props.request<Group[]>("v1/groups", {}, signal),
          props.request<EditorCatalog>("v1/editor", {}, signal),
        ])
      : undefined;
    if (signal.aborted) return;
    const item = await props.request<Env>(
      "v1/environments/detail",
      { id: props.original.id },
      signal,
    );
    if (signal.aborted) return;
    if (
      item.id !== props.original.id ||
      item.seq !== props.original.seq ||
      typeof item.revision !== "string" ||
      !item.revision ||
      typeof item.name !== "string" ||
      typeof item.groupName !== "string" ||
      !Object.hasOwn(modes, item.mode) ||
      !Object.hasOwn(policies, item.policy) ||
      !Array.isArray(item.urls) ||
      !Array.isArray(item.size) ||
      item.size.length !== 2 ||
      (item.tags != null && !Array.isArray(item.tags)) ||
      (item.tagNames != null && !Array.isArray(item.tagNames)) ||
      (item.instance !== null && !item.instance)
    ) {
      message.value = "failed";
      return;
    }
    if (catalog && previous && item.instance === null) {
      const [groups, meta] = catalog;
      if (
        item.revision === previous.revision &&
        item.groupName === previous.groupName &&
        JSON.stringify(item.tagNames) === JSON.stringify(previous.tagNames) &&
        validCatalog(item, groups, meta)
      ) {
        emit("reload", item, groups, meta);
        return;
      }
      message.value = "changed";
    }
    current.value = item;
  } catch (error) {
    if (!signal.aborted)
      message.value =
        error instanceof ApiError && error.code === "not_found"
          ? "missing"
          : "failed";
  } finally {
    loading.value = false;
  }
}
onMounted(() => review());

function compare(item: Visible) {
  const size = (value?: number[]) =>
    !value
      ? t("跟随系统")
      : value.every(Number.isFinite)
        ? value.join(" × ")
        : t("无效值");
  const toggle = (value?: boolean) => (value ? t("已开启") : t("已关闭"));
  const { startup, browsing } = item;
  const wait = (startup?.waitMs ?? 0) / 1000;
  const cache = browsing?.diskCacheMiB;
  const image = browsing?.imageLimitKiB ?? 0;
  return [
    [t("环境名称"), item.name || "—"],
    [
      t("分组"),
      item.groupId === "default" && item.groupName === "未分组"
        ? t("未分组")
        : item.groupName || "—",
    ],
    [t("标签"), item.tagNames?.join(", ") || "—"],
    [t("生命周期"), t(modes[item.mode])],
    [t("启动策略"), t(policies[item.policy])],
    [t("窗口尺寸"), size(item.size)],
    [t("桌面窗口尺寸"), size(startup?.windowSize)],
    [t("占用时等待（秒）"), Number.isFinite(wait) ? String(wait) : t("无效值")],
    [t("显示本地工作台"), toggle(startup?.showHome)],
    [t("网络不通时停止启动"), toggle(startup?.requireNetwork)],
    [t("恢复上次标签页"), toggle(startup?.restoreTabs)],
    [t("省内存模式"), toggle(browsing?.memorySaver === true)],
    [t("使用硬件加速"), toggle(!browsing?.disableGpu)],
    [t("禁止加载图片"), toggle(browsing?.blockImages === true)],
    [
      t("拦截阈值（KiB）"),
      !browsing?.blockImages
        ? "—"
        : Number.isFinite(image)
          ? String(image)
          : t("无效值"),
    ],
    [
      t("磁盘缓存建议值"),
      cache === undefined
        ? t("默认设置")
        : Number.isFinite(cache)
          ? cache + " MiB"
          : t("无效值"),
    ],
  ];
}
const rows = computed(() => {
  if (!current.value) return [];
  const before = compare(props.original),
    mine = compare(props.draft);
  return compare(current.value).flatMap(([label, latest], i) => {
    const original = before[i][1],
      draft = mine[i][1];
    return original === latest && original === draft
      ? []
      : [{ label, original, draft, latest }];
  });
});
</script>

<template>
  <Modal
    class="editor-conflict"
    :title="confirming ? t('放弃草稿并重载？') : t('核对更改')"
    @dismiss="dismiss"
  >
    <p v-if="loading" role="status">{{ t("正在核对环境…") }}</p>
    <p v-else-if="confirming" class="alert" role="alert">
      {{ t("这会丢弃全部未保存的更改，包括未列出的内容。") }}
    </p>
    <template v-else>
      <p v-if="message === 'missing'" class="alert" role="alert">
        {{ t("环境已删除或不可用，草稿已保留。") }}
      </p>
      <p v-else-if="message === 'failed'" class="alert" role="alert">
        {{ t("核对失败，草稿已保留。") }}
      </p>
      <p v-else-if="message === 'changed'" class="alert" role="alert">
        {{ t("核对期间环境再次变化，请重新确认。") }}
      </p>
      <template v-if="current">
        <p v-if="current.instance" class="alert" role="alert">
          {{ t("环境正在使用中。停止后可重新核对。") }}
        </p>
        <p class="review-help">
          {{ t("仅列出常用设置的差异，敏感内容已隐藏。") }}
        </p>
        <table
          v-if="rows.length"
          class="review-table"
          :aria-label="t('核对更改')"
        >
          <thead>
            <tr>
              <th scope="col">{{ t("设置项") }}</th>
              <th scope="col">{{ t("原值") }}</th>
              <th scope="col">{{ t("草稿") }}</th>
              <th scope="col">{{ t("最新值") }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.label">
              <th scope="row">{{ row.label }}</th>
              <td>{{ row.original }}</td>
              <td :class="{ changed: row.draft !== row.original }">
                {{ row.draft }}
              </td>
              <td :class="{ changed: row.latest !== row.original }">
                {{ row.latest }}
              </td>
            </tr>
          </tbody>
        </table>
        <p v-else class="note">{{ t("以上范围内没有差异。") }}</p>
      </template>
    </template>
    <div class="actions">
      <AButton html-type="button" autofocus @click="dismiss">{{
        t("保留草稿")
      }}</AButton>
      <AButton
        v-if="confirming"
        key="discard"
        type="primary"
        danger
        @click="review(true)"
        >{{ t("确认放弃并重载") }}</AButton
      >
      <AButton
        v-else-if="current && !current.instance"
        key="ask"
        type="primary"
        @click="confirming = true"
        >{{ t("重载最新设置") }}</AButton
      >
      <AButton
        v-else-if="!loading"
        key="retry"
        type="primary"
        @click="review()"
        >{{ t("重试") }}</AButton
      >
    </div>
  </Modal>
</template>

<style scoped>
.editor-conflict {
  width: min(680px, calc(100vw - 24px));
}
.review-help {
  margin-bottom: 12px;
}
.review-table {
  width: 100%;
  table-layout: fixed;
  border-collapse: collapse;
  color: var(--co-text);
  font-size: 13px;
}
.review-table th,
.review-table td {
  padding: 9px 10px;
  border-bottom: 1px solid var(--co-border-secondary);
  text-align: start;
  white-space: normal;
  overflow-wrap: anywhere;
  vertical-align: top;
}
.review-table th {
  font-weight: 500;
}
.review-table thead {
  background: var(--co-subpill-track);
  color: var(--co-secondary-text);
}
.review-table .changed {
  color: var(--co-accent-strong);
  background: var(--co-selected);
  font-weight: 600;
}
.actions {
  flex-wrap: wrap;
  margin-top: 18px;
}
@media (max-width: 540px) {
  .review-table th,
  .review-table td {
    padding: 7px 4px;
    font-size: 12px;
  }
}
</style>
