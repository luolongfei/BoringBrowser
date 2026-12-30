<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  shallowRef,
} from "vue";
import {
  Button as AButton,
  Select as ASelect,
  Textarea as ATextarea,
} from "ant-design-vue";
import { PhArrowRight } from "@phosphor-icons/vue";
import PanelDrawer from "./PanelDrawer.vue";
import { api, ApiError, type Env, type Group, type Tag } from "./api";
import { t } from "./i18n";
import { organizationPlan, remarkLimit, type Changes } from "./organize";

const props = defineProps<{
  rows: Env[];
  groups: Group[];
  catalogRevision: string;
}>();
const emit = defineEmits<{ dismiss: []; saved: [updated: number] }>();
const masked = defineModel<boolean>("masked", { required: true });

// A refresh behind this drawer must never replace the selected revisions.
const rows = props.rows.map(
  ({ id, revision, seq, name, groupId, tags = [], remark, instance }) => ({
    id,
    revision,
    seq,
    name,
    groupId,
    tags: [...tags],
    remark,
    instance,
  }),
);
const draft = reactive<Changes>({
  groupId: "",
  addTagIds: [],
  removeTagIds: [],
  remarkMode: "keep",
  remark: "",
});
const dirty = computed(() =>
  Boolean(
    draft.groupId ||
    draft.addTagIds.length ||
    draft.removeTagIds.length ||
    draft.remarkMode !== "keep",
  ),
);
const plan = computed(() => organizationPlan(rows, draft));
const groups = computed(
  () => new Map(props.groups.map(({ id, groupName }) => [id, groupName])),
);
const choices = computed(() => [
  { value: "", label: t("保留原分组") },
  ...Array.from(groups.value, ([value, label]) => ({ value, label })),
]);
const remarkLabels = computed(() => ({
  keep: t("保留原备注"),
  replace: t("替换备注"),
  clear: t("清空备注"),
}));
const remarkChoices = computed(() =>
  Object.entries(remarkLabels.value).map(([value, label]) => ({
    value,
    label,
  })),
);
const remarkMessage = computed(() => {
  switch (plan.value.remarkError) {
    case "blank":
      return t("请输入备注。要删除原备注，请选择清空备注。");
    case "invalid":
      return t("备注含有无效字符。");
    case "long":
      return t("备注不能超过 {limit} 个字符。", { limit: remarkLimit });
  }
});
const tags = shallowRef<Tag[]>([]);
const names = computed(() => {
  const result = new Map<string, string>();
  for (const row of props.rows)
    row.tags?.forEach((id, index) => {
      const name = row.tagNames?.[index];
      if (name && name !== id) result.set(id, name);
    });
  for (const tag of tags.value) result.set(tag.id, tag.tagName);
  return result;
});
const pending = ref(false),
  unavailable = ref(false),
  saving = ref(false),
  stale = ref(false);
const problem = ref("");
const errorNotice = ref<HTMLElement>();
const popup = (node: HTMLElement) => node.parentElement!;
const used = new Set(rows.flatMap((row) => row.tags));
const additions = computed(() =>
  tags.value
    .filter(({ id }) => rows.some((row) => !row.tags.includes(id)))
    .map(({ id, tagName }) => ({
      value: id,
      label: tagName,
      disabled:
        draft.removeTagIds.includes(id) ||
        (!draft.addTagIds.includes(id) && draft.addTagIds.length >= 3),
    })),
);
const removals = computed(() =>
  tags.value
    .filter(({ id }) => used.has(id))
    .map(({ id, tagName }) => ({
      value: id,
      label: tagName,
      disabled: draft.addTagIds.includes(id),
    })),
);
const locked = computed(() => saving.value || stale.value || plan.value.stale);
const requests = new Set<AbortController>();
let closed = false;
onBeforeUnmount(() => {
  closed = true;
  for (const controller of requests) controller.abort();
});

async function send<T>(path: string, data: unknown, request: AbortController) {
  requests.add(request);
  const timer = window.setTimeout(() => request.abort(), 15000);
  try {
    return await api<T>(path, data, request.signal);
  } finally {
    window.clearTimeout(timer);
    requests.delete(request);
  }
}
onMounted(loadTags);
async function loadTags() {
  if (closed || pending.value || locked.value) return;
  pending.value = true;

  unavailable.value = false;
  try {
    tags.value = await send<Tag[]>(
      "browserTag/list",
      {},
      new AbortController(),
    );
  } catch {
    if (!closed) unavailable.value = true;
  } finally {
    pending.value = false;
  }
}

async function save() {
  const body = plan.value.payload;
  if (closed || locked.value || masked.value || !body) return;
  saving.value = true;
  problem.value = "";
  const writing = new AbortController();
  try {
    const result = await send<{ updated: number }>(
      "v1/console/organize",
      { ...body, catalogRevision: props.catalogRevision },
      writing,
    );
    if (!closed) emit("saved", result.updated);
  } catch (error) {
    if (closed) return;
    const code = error instanceof ApiError ? error.code : "";
    stale.value =
      writing.signal.aborted ||
      [
        "profile_changed",
        "invalid_tags",
        "group_forbidden",
        "not_found",
        "environment_busy",
      ].includes(code);
    // The API already refreshes the parent for profile_changed. Other conflicts
    // also require a new selection before a retry.
    if (stale.value && code !== "profile_changed")
      window.dispatchEvent(new Event("profile-changed"));
    problem.value = writing.signal.aborted
      ? t("保存超时，请刷新列表确认结果。")
      : code === "invalid_tags"
        ? t("标签已变更，请重新打开后再操作。")
        : (error as Error).message;
    await nextTick();
    errorNotice.value?.focus();
  } finally {
    saving.value = false;
  }
}
</script>
<template>
  <PanelDrawer
    kind="organize"
    :title="t('批量整理')"
    v-model:masked="masked"
    :busy="saving"
    :dirty="dirty"
    @dismiss="emit('dismiss')"
  >
    <div class="organize">
      <div class="preference">
        <label for="organize-group">{{ t("分组") }}</label>
        <ASelect
          id="organize-group"
          v-model:value="draft.groupId"
          :options="choices"
          :disabled="locked"
          option-filter-prop="label"
          show-search
          :get-popup-container="popup"
        />
      </div>
      <div class="preference">
        <label for="organize-remark">{{ t("备注") }}</label>
        <ASelect
          id="organize-remark"
          v-model:value="draft.remarkMode"
          :options="remarkChoices"
          :disabled="locked"
          :get-popup-container="popup"
        />
      </div>
      <div v-if="draft.remarkMode === 'replace'" class="preference full">
        <label for="organize-remark-text">{{ t("新备注") }}</label>
        <ATextarea
          id="organize-remark-text"
          v-model:value="draft.remark"
          :rows="3"
          :disabled="locked"
          :status="remarkMessage ? 'error' : undefined"
          :aria-invalid="!!remarkMessage"
          aria-describedby="organize-remark-hint"
          autocomplete="off"
          :spellcheck="false"
        />
        <div id="organize-remark-hint" class="remark-hint">
          <span role="alert">{{ remarkMessage }}</span>
          <span>{{ plan.remarkLength }} / {{ remarkLimit }}</span>
        </div>
      </div>
      <p role="alert" v-if="unavailable" class="note full">
        {{ t("无法加载标签，仍可更改分组和备注。")
        }}<AButton size="small" :disabled="locked" @click="loadTags">{{
          t("重试")
        }}</AButton>
      </p>
      <template v-else>
        <div class="preference">
          <label for="organize-add">{{ t("添加标签") }}</label>
          <ASelect
            id="organize-add"
            mode="multiple"
            v-model:value="draft.addTagIds"
            :options="additions"
            :placeholder="
              t(!pending && !additions.length ? '暂无可用标签' : '不修改标签')
            "
            :loading="pending"
            :disabled="locked || pending || !additions.length"
            option-filter-prop="label"
            :max-tag-count="2"
            :max-tag-text-length="14"
            allow-clear
            :get-popup-container="popup"
          />
        </div>
        <div class="preference">
          <label for="organize-remove">{{ t("移除标签") }}</label>
          <ASelect
            id="organize-remove"
            mode="multiple"
            v-model:value="draft.removeTagIds"
            :options="removals"
            :placeholder="
              t(!pending && !removals.length ? '暂无可用标签' : '不修改标签')
            "
            :loading="pending"
            :disabled="locked || pending || !removals.length"
            option-filter-prop="label"
            :max-tag-count="2"
            :max-tag-text-length="14"
            allow-clear
            :get-popup-container="popup"
          />
        </div>
      </template>
    </div>
    <div class="preview-heading">
      <h3>{{ t("更改预览") }}</h3>
      <span role="status">{{
        t("将更新 {changed} / {total} 个环境", {
          changed: plan.changed,
          total: rows.length,
        })
      }}</span>
    </div>
    <p class="alert" role="alert" v-if="plan.invalid >= 0">
      {{
        t("环境 #{n} 的标签将超过 3 个。请先移除部分标签。", {
          n: rows[plan.invalid].seq,
        })
      }}
    </p>
    <ol class="preview-list" :aria-label="t('更改预览')">
      <li
        v-for="(change, i) in plan.preview"
        :key="rows[i].id"
        :class="{ overflow: change.overflow }"
      >
        <div class="identity-line">
          <span>#{{ rows[i].seq }}</span>
          <strong>{{ rows[i].name }}</strong>
        </div>
        <div>
          <div class="groups-line" :aria-label="t('分组')">
            <span>{{ groups.get(rows[i].groupId) ?? "—" }}</span>
            <template v-if="change.moved">
              <PhArrowRight :size="14" aria-hidden="true" />
              <strong>{{ groups.get(draft.groupId!) }}</strong>
            </template>
          </div>
          <div
            v-if="change.count || change.removed.length"
            class="tags-line"
            :aria-label="t('标签')"
          >
            <span v-for="(tag, k) in change.kept" :key="'k' + k">{{
              names.get(tag) ?? t("未登记的标签")
            }}</span>
            <del v-for="(tag, k) in change.removed" :key="'r' + k"
              >− {{ names.get(tag) }}</del
            >
            <ins v-for="tag in change.added" :key="'a' + tag"
              >+ {{ names.get(tag) }}</ins
            >
            <strong v-if="change.overflow">{{ change.count }} / 3</strong>
          </div>
          <div
            v-if="draft.remarkMode !== 'keep' && !plan.remarkError"
            class="remark-change"
            :class="change.remarkAction"
          >
            {{ remarkLabels[change.remarkAction] }}
          </div>
        </div>
      </li>
    </ol>
    <template #footer="{ dismiss }">
      <p
        v-if="problem || plan.stale"
        tabindex="-1"
        ref="errorNotice"
        class="alert"
        role="alert"
      >
        {{ problem || t("环境已变更。请重新打开后再操作。") }}
      </p>
      <div class="actions">
        <AButton @click="dismiss" :disabled="saving">{{ t("取消") }}</AButton>
        <AButton
          type="primary"
          @click="save"
          :loading="saving"
          :disabled="locked || !plan.payload"
          >{{ t("保存") }}</AButton
        >
      </div>
    </template>
  </PanelDrawer>
</template>
<style scoped>
.organize,
.preview-list li {
  display: grid;
  gap: 16px;
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
.preference {
  gap: 6px;
  align-content: start;
  position: relative;
}
.preference :deep(.ant-select) {
  min-width: 0;
  width: 100%;
}
.preview-heading,
.identity-line,
.groups-line,
.tags-line {
  display: flex;
  align-items: center;
  gap: 6px;
}
.preview-heading {
  justify-content: space-between;
  flex-wrap: wrap;
  margin: 24px 0 12px;
  color: var(--co-muted);
  font-size: 13px;
}
.preview-heading h3 {
  color: var(--co-text);
  font-weight: 600;
  font-size: 14px;
}
.preview-list {
  list-style: none;
  border: 1px solid var(--co-border-secondary);
  border-radius: var(--co-radius-lg);
  padding: 0;
  margin: 0;
}
.preview-list li {
  grid-template-columns: minmax(0, 2fr) minmax(0, 3fr);
  align-items: start;
  font-size: 13px;
  line-height: 1.55;
  padding: 12px;
  overflow-wrap: anywhere;
}
.preview-list li + li {
  border-top: 1px solid var(--co-border-secondary);
}
.identity-line {
  color: var(--co-muted);
  align-items: baseline;
}
.identity-line strong {
  font-weight: 500;
  color: var(--co-text);
}
.identity-line span {
  flex: none;
  font-variant-numeric: tabular-nums;
}
.groups-line,
.tags-line {
  color: var(--co-secondary-text);
  flex-wrap: wrap;
}
.groups-line strong {
  color: var(--co-accent-strong);
  font-weight: 500;
}
.groups-line svg {
  flex: none;
}
.tags-line {
  margin-top: 5px;
  font-size: 12px;
}
.tags-line :is(span, del, ins) {
  padding: 1px 6px;
  background: var(--co-track);
  border-radius: var(--co-radius-sm);
}
.tags-line del {
  color: var(--co-danger-text);
  background: var(--co-danger-bg);
}
.tags-line ins {
  color: var(--co-success-text);
  background: var(--co-success-bg);
  text-decoration: none;
}
.remark-change {
  margin-top: 5px;
  color: var(--co-muted);
}
.remark-change.replace {
  color: var(--co-accent-strong);
}
.remark-hint {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
  color: var(--co-muted);
}
.remark-hint span:last-child {
  flex: none;
  font-variant-numeric: tabular-nums;
}
.remark-hint [role="alert"],
.remark-change.clear,
.overflow .tags-line strong {
  color: var(--co-danger-text);
}
@media (max-width: 560px) {
  .organize,
  .preview-list li {
    grid-template-columns: minmax(0, 1fr);
  }
  .preview-list li {
    gap: 6px;
  }
}
</style>
