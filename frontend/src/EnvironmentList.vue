<script setup lang="ts">
import { t } from "./i18n";
import { computed, nextTick, reactive, ref, watch } from "vue";
import { Checkbox as ACheckbox, Button as AButton } from "ant-design-vue";
import { notify } from "./toasts";
import {
  selectable,
  changeSelection,
  resolveSelection,
  pageState,
  batchLimit,
  type Selection,
} from "./selection";
import {
  PhEye,
  PhPlay,
  PhStop,
  PhTrash,
  PhPencilSimple,
  PhCookie,
  PhCopy,
  PhBroom,
  PhSlidersHorizontal,
  PhCaretLeft,
  PhCaretRight,
  PhArrowDown,
  PhArrowUp,
} from "@phosphor-icons/vue";
import { modes, policies, proxyServer, type Env } from "./api";
const props = defineProps<{
  rows: Env[];
  filterText: string;
  masked: boolean;
  starting: string;
  loading: boolean;
}>();
const emit = defineEmits<{
  show: [
    env: Env,
    action:
      "details" | "view" | "cookies" | "stop" | "edit" | "cache" | "delete",
  ];
  start: [env: Env];
  copy: [env: Env];
  organize: [rows: Env[]];
  browsing: [rows: Env[]];
  caches: [rows: Env[]];
}>();
const perPage = 50;
const table = ref<HTMLDivElement>();
const picked = ref<Selection>(new Map());
const batchable = computed(
  () => !props.masked && props.rows.length > 1 && props.rows.some(selectable),
);
const current = computed(() => resolveSelection(props.rows, picked.value));
// Reviewing changes only the visible rows. Resolve batch targets against the
// whole search result, and keep its page and sort intact when switching back.
const browse = reactive({ page: 1, descending: false });
const review = ref<typeof browse>();
const view = computed(() => review.value ?? browse);
const scope = computed(() => (review.value ? current.value : props.rows));
const pages = computed(() =>
  Math.max(1, Math.ceil(scope.value.length / perPage)),
);
watch([pages, review], ([n]) => {
  view.value.page = Math.min(view.value.page, n);
});
const sorted = computed(() =>
  [...scope.value].sort((a, b) =>
    view.value.descending ? b.seq - a.seq : a.seq - b.seq,
  ),
);
const visible = computed(() => {
  const offset = (view.value.page - 1) * perPage;
  return sorted.value.slice(offset, offset + perPage);
});
const stateOnPage = computed(() => pageState(visible.value, picked.value));
function toggleReview() {
  review.value = review.value
    ? undefined
    : { page: 1, descending: browse.descending };
  table.value?.closest(".co-content")?.scrollTo({ top: 0 });
}
function clearSelection() {
  review.value = undefined;
  picked.value = new Map();
}
defineExpose({ clearSelection });
// Keep the table mounted while typing, but start each search with a clean page.
watch(
  () => props.filterText,
  () => {
    browse.page = 1;
    browse.descending = false;
    if (picked.value.size) clearSelection();
  },
);
watch([current, batchable], ([rows, ok]) => {
  if (!picked.value.size) {
    review.value = undefined;
    return;
  }
  if (!ok || !rows.length) {
    clearSelection();
    if (!props.masked) notify(t("列表已变更，请重新选择环境。"), "info");
  }
});
function pickPage() {
  const { eligible, all, disabled } = stateOnPage.value;
  if (!disabled) picked.value = changeSelection(picked.value, eligible, !all);
}
function pickOne(row: Env) {
  const index = review.value ? visible.value.indexOf(row) : -1;
  picked.value = changeSelection(
    picked.value,
    [row],
    !picked.value.has(row.id),
  );
  // The unchecked row leaves the review. Keep keyboard navigation in the list.
  if (index >= 0 && table.value?.contains(document.activeElement)) {
    nextTick(() => {
      const next = review.value
        ? Math.min(index, visible.value.length - 1)
        : visible.value.findIndex((item) => item.id === row.id);
      const target = table.value?.querySelectorAll<HTMLInputElement>(
        "tbody input[type=checkbox]",
      )[next];
      (target ?? table.value)?.focus();
    });
  }
}
function reverseOrder() {
  view.value.descending = !view.value.descending;
  view.value.page = 1;
}
function go(n: number) {
  view.value.page = n;
  table.value?.closest(".co-content")?.scrollTo({ top: 0 });
  table.value?.focus({ preventScroll: true });
}
function state(e: Env) {
  return (
    (
      {
        running: "运行中",
        starting: "启动中",
        stopping: "停止中",
        paused: "人工接管",
        pause_requested: "等待暂停",
        ended: "任务已结束",
      } as Record<string, string>
    )[e.instance?.state || ""] ?? "已停止"
  );
}
</script>
<template>
  <div class="compact-order" v-if="rows.length > 1">
    <div class="compact-total">
      <ACheckbox
        v-if="batchable"
        class="pick-page"
        :aria-label="t('选择本页已停止的环境')"
        :title="t('选择本页已停止的环境')"
        :disabled="loading || stateOnPage.disabled"
        :checked="stateOnPage.all"
        :indeterminate="stateOnPage.indeterminate"
        @change="pickPage"
      /><span>{{ t("{n} 个环境", { n: scope.length }) }}</span>
    </div>
    <button class="sort" :title="t('切换排列顺序')" @click="reverseOrder">
      {{ view.descending ? t("序号降序") : t("序号升序")
      }}<component :is="view.descending ? PhArrowDown : PhArrowUp" />
    </button>
  </div>
  <div v-if="current.length && batchable" class="organize-bar">
    <div class="selection-summary">
      <span role="status"
        >{{ t("已选 {n} / {limit}", { n: current.length, limit: batchLimit })
        }}<span v-if="stateOnPage.elsewhere">{{
          t("其他页已选 {n}", { n: stateOnPage.elsewhere })
        }}</span></span
      >
      <AButton
        :aria-pressed="!!review"
        :type="review ? 'primary' : 'default'"
        :disabled="loading"
        @click="toggleReview"
        >{{ t("只看已选") }}</AButton
      >
    </div>
    <AButton type="text" @click="clearSelection" :disabled="loading">{{
      t("取消选择")
    }}</AButton>
    <AButton
      :aria-label="t('批量清理缓存')"
      :title="t('批量清理缓存')"
      @click="emit('caches', current)"
      :disabled="loading"
      ><template #icon><PhBroom aria-hidden="true" /></template
    ></AButton>
    <AButton
      :aria-label="t('批量设置')"
      :title="t('批量设置')"
      @click="emit('browsing', current)"
      :disabled="loading"
      ><template #icon><PhSlidersHorizontal aria-hidden="true" /></template
      ><span class="batch-label">{{ t("批量设置") }}</span></AButton
    >
    <AButton
      type="primary"
      @click="emit('organize', current)"
      :disabled="loading"
      >{{ t("批量整理") }}</AButton
    >
  </div>
  <div class="table profiles" ref="table" tabindex="-1">
    <table :aria-label="t('浏览器环境')">
      <thead>
        <tr>
          <th :aria-sort="view.descending ? 'descending' : 'ascending'">
            <div class="pick-heading">
              <ACheckbox
                v-if="batchable"
                class="pick-page"
                :aria-label="t('选择本页已停止的环境')"
                :title="t('选择本页已停止的环境')"
                :disabled="loading || stateOnPage.disabled"
                :checked="stateOnPage.all"
                :indeterminate="stateOnPage.indeterminate"
                @change="pickPage"
              />
              <button
                class="sort"
                :title="t('按序号排序')"
                @click="reverseOrder"
              >
                {{ t("序号 / 环境名称") }}
                <component :is="view.descending ? PhArrowDown : PhArrowUp" />
              </button>
            </div>
          </th>
          <th>{{ t("状态") }}</th>
          <th>{{ t("生命周期") }}</th>
          <th>{{ t("窗口尺寸") }}</th>
          <th>{{ t("代理") }}</th>
          <th>{{ t("操作") }}</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="e in visible"
          :key="e.id"
          :class="{ chosen: picked.has(e.id) && batchable }"
          :aria-busy="starting === e.id"
        >
          <td>
            <div class="pick-name">
              <ACheckbox
                v-if="batchable"
                :aria-label="t('选择环境 #{n}', { n: e.seq })"
                :checked="picked.has(e.id)"
                :disabled="
                  loading ||
                  !selectable(e) ||
                  (!picked.has(e.id) && picked.size >= batchLimit)
                "
                @change="pickOne(e)"
              />
              <div>
                <button
                  class="profile-link"
                  :title="e.name"
                  @click="emit('show', e, 'details')"
                >
                  {{ e.name }}
                </button>
                <div class="identity">
                  <small :title="e.groupName"
                    >#{{ e.seq }} · {{ e.groupName }}</small
                  >
                  <button
                    class="copy"
                    :title="t('复制环境 ID')"
                    :aria-label="t('复制环境 ID')"
                    @click="emit('copy', e)"
                  >
                    <PhCopy />
                  </button>
                </div>
              </div>
            </div>
          </td>
          <td>
            <span
              class="status"
              :class="{ inactive: !e.instance && starting !== e.id }"
              ><i></i>{{ t(starting === e.id ? "启动中" : state(e)) }}</span
            >
          </td>
          <td>{{ t(modes[e.instance?.mode ?? e.mode]) }}</td>
          <td>
            {{ t(policies[e.instance?.policy ?? e.effectivePolicy])
            }}<small>{{ (e.instance?.size || e.size).join(" × ") }}</small>
          </td>
          <td :data-label="t('代理')">
            <span class="clip" :title="proxyServer(e)">{{
              proxyServer(e) || t("直连")
            }}</span>
          </td>
          <td>
            <div class="buttons">
              <template v-if="e.instance">
                <button
                  :title="t('查看与接管')"
                  class="link"
                  :disabled="loading"
                  @click="emit('show', e, 'view')"
                >
                  <PhEye />{{ t("查看") }}
                </button>
                <button
                  :title="t('管理 Cookie')"
                  :aria-label="t('管理 Cookie')"
                  :disabled="loading"
                  @click="emit('show', e, 'cookies')"
                >
                  <PhCookie />
                </button>
                <button
                  :title="t('停止实例')"
                  :aria-label="t('停止实例')"
                  :disabled="loading"
                  class="destructive"
                  @click="emit('show', e, 'stop')"
                >
                  <PhStop />
                </button>
              </template>
              <template v-else>
                <button
                  class="link"
                  :disabled="loading"
                  @click="emit('start', e)"
                >
                  <PhPlay weight="fill" />{{
                    t(starting === e.id ? "启动中" : "启动")
                  }}
                </button>
                <button
                  :title="t('编辑环境')"
                  :aria-label="t('编辑环境')"
                  :disabled="loading"
                  @click="emit('show', e, 'edit')"
                >
                  <PhPencilSimple />
                </button>
                <button
                  :title="t('清理缓存')"
                  :aria-label="t('清理缓存')"
                  :disabled="loading"
                  @click="emit('show', e, 'cache')"
                >
                  <PhBroom />
                </button>
                <button
                  :title="t('删除环境')"
                  :aria-label="t('删除环境')"
                  :disabled="loading"
                  class="destructive"
                  @click="emit('show', e, 'delete')"
                >
                  <PhTrash />
                </button>
              </template>
            </div>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
  <nav v-if="pages > 1" class="pagination" :aria-label="t('环境分页')">
    <span>{{ t("{n} 个环境", { n: scope.length }) }}</span><span
      class="spacer"
    ></span>
    <button
      class="soft"
      :aria-label="t('上一页')"
      :disabled="view.page <= 1"
      @click="go(view.page - 1)"
    >
      <PhCaretLeft />
    </button>
    <span aria-live="polite">{{ view.page }} / {{ pages }}</span>
    <button
      class="soft"
      :aria-label="t('下一页')"
      :disabled="view.page >= pages"
      @click="go(view.page + 1)"
    >
      <PhCaretRight />
    </button>
  </nav>
</template>
<style scoped>
.pick-name,
.pick-heading,
.organize-bar,
.selection-summary,
.compact-total {
  display: flex;
  align-items: center;
  gap: 10px;
}
.pick-name > div {
  min-width: 0;
  flex: 1;
}
.pick-name :deep(.ant-checkbox-wrapper),
.pick-heading :deep(.ant-checkbox-wrapper),
.compact-total :deep(.ant-checkbox-wrapper) {
  margin: 0;
  align-items: center;
  flex: none;
}
.organize-bar {
  position: sticky;
  top: 0;
  z-index: 4;
  flex-wrap: wrap;
  gap: 6px 10px;
  background: var(--co-selected);
  border: 1px solid var(--co-border-secondary);
  border-radius: var(--co-radius-lg);
  color: var(--co-secondary-text);
  padding: 8px 12px;
  font-size: 13px;
}
.selection-summary {
  flex-wrap: wrap;
  margin-right: auto;
  font-variant-numeric: tabular-nums;
}
.selection-summary [role="status"] {
  display: grid;
}
.selection-summary [role="status"] > span {
  font-size: 12px;
}
.profiles tr.chosen td {
  background: var(--co-selected);
}
@container workspace (max-width:1040px) {
  .pick-heading .pick-page {
    display: none;
  }
  .pick-name :deep(.ant-checkbox-wrapper),
  .compact-total :deep(.ant-checkbox-wrapper) {
    min-height: 38px;
    padding: 0 5px;
    margin: 0 -5px;
  }
  .profiles tr.chosen {
    background: var(--co-selected);
  }
}
@container workspace (max-width:720px) {
  .selection-summary {
    width: 100%;
    justify-content: space-between;
    gap: 4px;
  }
  .batch-label {
    display: none;
  }
}
@container workspace (max-width:520px) {
  .organize-bar {
    gap: 4px;
    padding: 6px 8px;
  }
  .organize-bar :deep(.ant-btn) {
    padding-inline: 7px;
    font-size: 13px;
  }
  .pick-name,
  .compact-total {
    gap: 8px;
  }
}
</style>
