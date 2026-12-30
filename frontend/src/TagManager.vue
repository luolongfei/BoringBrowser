<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import {
  computed,
  onBeforeUnmount,
  onMounted,
  ref,
  shallowRef,
  watch,
} from "vue";
import {
  Button as AButton,
  Input as AInput,
  Checkbox as ACheckbox,
} from "ant-design-vue";
import {
  PhArrowClockwise,
  PhMagnifyingGlass,
  PhPencilSimple,
  PhPlus,
  PhTrash,
} from "@phosphor-icons/vue";
import { api, ApiError, type Tag } from "./api";
import { t } from "./i18n";
import { submitOnEnter } from "./keyboard";
import Modal from "./Modal.vue";
import PanelDrawer from "./PanelDrawer.vue";
import { notify } from "./toasts";

type Entry = Tag & { used: number };
type Catalog = { catalogRevision: string; tags: Entry[] };
const masked = defineModel<boolean>("masked", { required: true });
const emit = defineEmits<{
  dismiss: [];
  changed: [];
  filter: [tag: Tag];
}>();
const catalog = shallowRef<Catalog>();
const tags = computed(() => catalog.value?.tags ?? []);
const query = ref("");
const filtered = computed(() => {
  const text = query.value.trim().toLowerCase();
  return text
    ? tags.value.filter((row) => row.tagName.toLowerCase().includes(text))
    : tags.value;
});
const draft = ref<Tag>();
const deleting = shallowRef<Entry>();
const discarding = ref(false);
const error = ref("");
const mustReload = ref(false);
const review = ref(false);
const acknowledged = ref(false);
type Action = "read" | "create" | "update" | "delete";
const pending = ref<Action>();
const busy = computed(() => !!pending.value);
const writing = computed(() => busy.value && pending.value !== "read");
const locked = computed(() => busy.value || mustReload.value || !catalog.value);
const original = computed(() =>
  tags.value.find((row) => row.id === draft.value?.id),
);
const missing = computed(() => !!draft.value?.id && !original.value);
const name = computed(() => draft.value?.tagName.trim() ?? "");
const color = computed(() => draft.value?.tagColor.trim().toUpperCase() ?? "");
const validColor = computed(() => /^#[0-9A-F]{6}$/.test(color.value));
// Python counts code points. A native maxlength would count UTF-16 units.
const validName = computed(
  () =>
    !!name.value &&
    name.value.length <= 100 &&
    Array.from(name.value).length <= 50 &&
    !/[\p{C}\p{Z}]/u.test(name.value.replaceAll(" ", "")),
);
function nameKey(value: string) {
  return value.trim().normalize("NFC").toLowerCase();
}
const duplicate = computed(() => {
  // Existing, imported duplicates can still be recolored without renaming.
  if (!validName.value || draft.value?.tagName === original.value?.tagName)
    return false;
  const key = nameKey(name.value);
  return tags.value.some(
    (row) => row.id !== draft.value?.id && nameKey(row.tagName) === key,
  );
});
const initialColor = "#3366EF";
const dirty = computed(
  () =>
    !!draft.value &&
    (missing.value ||
      name.value !== (original.value?.tagName.trim() ?? "") ||
      color.value !== (original.value?.tagColor ?? initialColor).toUpperCase()),
);
const full = computed(() => tags.value.length >= 20);
const canSave = computed(
  () =>
    !locked.value &&
    !missing.value &&
    dirty.value &&
    validName.value &&
    validColor.value &&
    !duplicate.value &&
    (!!draft.value?.id || !full.value) &&
    (!review.value || acknowledged.value),
);

let active: AbortController | undefined;
onBeforeUnmount(() => active?.abort());
onMounted(() => void request("read"));
watch([name, color], () => {
  if (!mustReload.value) error.value = "";
});
watch(masked, (hidden) => {
  if (hidden) {
    query.value = "";
    discarding.value = false;
    deleting.value = undefined;
  }
});

function edit(row?: Entry) {
  if (locked.value || masked.value || (!row && full.value)) return;
  draft.value = {
    id: row?.id ?? "",
    tagName: row?.tagName ?? "",
    tagColor: row?.tagColor ?? initialColor,
  };
  review.value = acknowledged.value = false;
  error.value = "";
}
function cancel() {
  draft.value = undefined;
  discarding.value = review.value = acknowledged.value = false;
  if (!mustReload.value) error.value = "";
}
function dismiss() {
  if (dirty.value) discarding.value = true;
  else cancel();
}
function save() {
  if (canSave.value && draft.value && !discarding.value)
    void request(draft.value.id ? "update" : "create");
}

async function request(op: Action) {
  if (busy.value || (op !== "read" && (locked.value || masked.value))) return;
  const body: Record<string, unknown> = {};
  if (op !== "read") {
    Object.assign(body, {
      op,
      catalogRevision: catalog.value!.catalogRevision,
    });
    if (op === "delete") {
      if (!deleting.value || deleting.value.used !== 0) return;
      body.id = deleting.value.id;
    } else {
      if (!canSave.value || !draft.value) return;
      if (op === "update") body.id = draft.value.id;
      body.tagName =
        draft.value.tagName === original.value?.tagName
          ? draft.value.tagName
          : name.value;
      body.tagColor = color.value;
    }
  }
  pending.value = op;
  error.value = "";
  const controller = new AbortController();
  active = controller;
  const deadline = window.setTimeout(() => controller.abort(), 15000);
  try {
    const next = await api<Catalog>("v1/console/tags", body, controller.signal);
    if (controller.signal.aborted) return;
    const previous = catalog.value?.catalogRevision;
    catalog.value = next;
    mustReload.value = false;
    if (op === "read") {
      // Never retarget a draft by name, even if its old ID disappeared.
      review.value = !!draft.value;
      acknowledged.value = false;
      if (previous && previous !== next.catalogRevision) emit("changed");
      return;
    }
    cancel();
    if (op !== "delete") query.value = "";
    emit("changed");
    if (!masked.value)
      notify(
        t(
          op === "create"
            ? "标签已创建。"
            : op === "update"
              ? "标签已保存。"
              : "标签已删除。",
        ),
      );
  } catch (reason) {
    const code = reason instanceof ApiError ? reason.code : "";
    if (op === "read") {
      error.value = controller.signal.aborted
        ? t("连接超时，请重试。")
        : (reason as Error).message;
    } else if (code === "profile_changed" || code === "not_found") {
      error.value = t("标签列表已变更，请刷新后核对。");
    } else if (
      [
        "tag_in_use",
        "tag_limit",
        "tag_name_taken",
        "invalid_tag_name",
        "invalid_tag_color",
      ].includes(code)
    ) {
      error.value = (reason as Error).message;
      if (code.startsWith("invalid_")) return;
    } else {
      // The server may have saved a timed-out write. Never retry it automatically.
      error.value = t("标签操作结果未知，请刷新后核对。");
    }
    mustReload.value = true;
  } finally {
    if (op === "delete") deleting.value = undefined;
    window.clearTimeout(deadline);
    active = undefined;
    pending.value = undefined;
  }
}
</script>
<template>
  <PanelDrawer
    kind="tags"
    :title="t('标签管理')"
    v-model:masked="masked"
    :busy="writing"
    :dirty="dirty"
    @dismiss="emit('dismiss')"
  >
    <template #titleActions>
      <span class="tag-count" v-if="catalog">{{ tags.length }} / 20</span>
      <AButton
        class="reload"
        type="text"
        :title="t('刷新')"
        :aria-label="t('刷新')"
        :disabled="writing"
        :loading="pending === 'read'"
        @click="request('read')"
      >
        <template #icon
          ><PhArrowClockwise aria-hidden="true" :size="17"
        /></template>
      </AButton>
    </template>
    <div class="tag-toolbar">
      <AInput
        id="tag-search"
        v-model:value="query"
        :aria-label="t('搜索标签')"
        :placeholder="t('搜索标签')"
        autocomplete="off"
        allow-clear
      >
        <template #prefix
          ><PhMagnifyingGlass :size="16" aria-hidden="true"
        /></template>
      </AInput>
      <AButton type="primary" :disabled="locked || full" @click="edit()">
        <template #icon><PhPlus :size="16" aria-hidden="true" /></template
        >{{ t("新建标签") }}
      </AButton>
    </div>
    <p v-if="error && !draft" role="alert" class="alert">
      {{ error }}
      <AButton size="small" :disabled="busy" @click="request('read')">{{
        t("刷新")
      }}</AButton>
    </p>
    <p v-else-if="full" class="hint">{{ t("最多创建 20 个标签。") }}</p>
    <ul v-if="filtered.length" class="tag-list" :aria-label="t('标签')">
      <li v-for="tag in filtered" :key="tag.id">
        <span
          class="swatch"
          :style="{ backgroundColor: tag.tagColor }"
          aria-hidden="true"
        />
        <div class="tag-info">
          <bdi :id="'tag-label-' + tag.id">{{ tag.tagName }}</bdi>
          <code>{{ tag.tagColor.toUpperCase() }}</code>
        </div>
        <button
          v-if="tag.used"
          type="button"
          class="usage"
          :aria-label="t('查看关联的 {n} 个环境', { n: tag.used })"
          :aria-describedby="'tag-label-' + tag.id"
          :disabled="locked || masked"
          @click="emit('filter', tag)"
        >
          {{ t("{n} 个环境", { n: tag.used }) }}
        </button>
        <span v-else class="usage">{{ t("{n} 个环境", { n: 0 }) }}</span>
        <div class="buttons">
          <button
            :aria-label="t('编辑标签')"
            :aria-describedby="'tag-label-' + tag.id"
            :title="t('编辑标签')"
            :disabled="locked"
            @click="edit(tag)"
          >
            <PhPencilSimple aria-hidden="true" :size="17" />
          </button>
          <button
            class="destructive"
            :aria-label="t('删除标签')"
            :aria-describedby="'tag-label-' + tag.id"
            :title="tag.used ? t('标签已被使用，无法删除。') : t('删除标签')"
            :disabled="locked || tag.used !== 0"
            @click="deleting = tag"
          >
            <PhTrash aria-hidden="true" :size="17" />
          </button>
        </div>
      </li>
    </ul>
    <p v-else-if="catalog && !error" class="no-tags">
      {{ t(query.trim() ? "没有匹配的标签" : "暂无可用标签") }}
    </p>
    <Modal
      v-if="draft"
      :title="t(draft.id ? '编辑标签' : '新建标签')"
      :busy="busy"
      :dismiss-on-backdrop="false"
      @dismiss="dismiss"
    >
      <form class="tag-editor" @submit.prevent="save" autocomplete="off">
        <section class="dialog-body">
          <p v-if="error" class="alert" role="alert">
            {{ error }}
            <AButton
              v-if="mustReload"
              size="small"
              :disabled="busy"
              @click="request('read')"
              >{{ t("刷新") }}</AButton
            >
          </p>
          <p v-else-if="missing" class="alert" role="alert">
            {{ t("原标签已删除，无法保存更改。") }}
          </p>
          <p v-else-if="!draft.id && full" class="alert" role="alert">
            {{ t("最多创建 20 个标签。") }}
          </p>
          <div v-if="review && original" class="current-tag">
            <span>{{ t("当前标签") }}</span>
            <span
              class="swatch"
              :style="{ backgroundColor: original.tagColor }"
              aria-hidden="true"
            />
            <bdi>{{ original.tagName }}</bdi>
            <code>{{ original.tagColor.toUpperCase() }}</code>
          </div>
          <label for="tag-name">{{ t("标签名称") }}</label>
          <AInput
            id="tag-name"
            v-model:value="draft.tagName"
            :disabled="busy"
            :aria-invalid="!!draft.tagName && (!validName || duplicate)"
            autocomplete="off"
            autofocus
            @keydown.enter.stop="submitOnEnter($event, save)"
          />
          <p v-if="duplicate" class="validation" role="alert">
            {{ t("标签名称已存在。") }}
          </p>
          <p
            v-else-if="draft.tagName && !validName"
            class="validation"
            role="alert"
          >
            {{ t("请输入 1 至 50 个字符。") }}
          </p>
          <label class="color-label" for="tag-hex">{{ t("标签颜色") }}</label>
          <div class="color-input">
            <input
              type="color"
              :aria-label="t('选择标签颜色')"
              :value="validColor ? color : initialColor"
              :disabled="busy"
              @input="
                draft.tagColor = (
                  $event.target as HTMLInputElement
                ).value.toUpperCase()
              "
            />
            <AInput
              id="tag-hex"
              v-model:value="draft.tagColor"
              :aria-invalid="!validColor"
              autocomplete="off"
              :spellcheck="false"
              :disabled="busy"
              @keydown.enter.stop="submitOnEnter($event, save)"
            />
          </div>
          <p v-if="!validColor" class="validation" role="alert">
            {{ t("请输入 #RRGGBB 格式的颜色。") }}
          </p>
          <ACheckbox
            v-if="review && !missing && dirty && !mustReload"
            v-model:checked="acknowledged"
            class="review"
            >{{ t("已核对最新标签") }}</ACheckbox
          >
        </section>
        <div class="actions">
          <AButton
            type="link"
            v-if="original"
            class="restore"
            :disabled="locked || !dirty"
            @click="edit(original)"
            >{{ t("恢复原值") }}</AButton
          >
          <AButton :disabled="busy" @click="dismiss">{{ t("取消") }}</AButton>
          <AButton
            type="primary"
            html-type="submit"
            :loading="writing"
            :disabled="!canSave"
            >{{ t(draft.id ? "保存" : "创建标签") }}</AButton
          >
        </div>
      </form>
    </Modal>
    <Modal
      v-if="discarding"
      :title="t('放弃未保存的更改？')"
      @dismiss="discarding = false"
    >
      <div class="actions">
        <AButton autofocus @click="discarding = false">{{
          t("继续编辑")
        }}</AButton>
        <AButton type="primary" danger @click="cancel">{{
          t("放弃更改")
        }}</AButton>
      </div>
    </Modal>
    <Modal
      v-if="deleting"
      :title="t('删除标签')"
      :busy="writing"
      @dismiss="deleting = undefined"
    >
      <section class="dialog-body">
        <p>{{ t("删除标签「{name}」？", { name: deleting.tagName }) }}</p>
      </section>
      <div class="actions">
        <AButton autofocus :disabled="busy" @click="deleting = undefined">{{
          t("取消")
        }}</AButton>
        <AButton
          type="primary"
          danger
          :loading="writing"
          :disabled="locked || deleting.used !== 0"
          @click="request('delete')"
          >{{ t("确认删除") }}</AButton
        >
      </div>
    </Modal>
    <template #footer="{ dismiss: close }">
      <div class="actions">
        <AButton :disabled="writing" @click="close">{{ t("关闭") }}</AButton>
      </div>
    </template>
  </PanelDrawer>
</template>
<style scoped>
.tag-count,
.usage,
code {
  color: var(--co-muted);
  font-size: 12px;
  font-weight: 400;
  font-variant-numeric: tabular-nums;
}
.tag-count {
  white-space: nowrap;
}
button.usage {
  padding: 0;
  min-height: 32px;
  justify-self: start;
  color: var(--co-accent-strong);
  font-weight: 500;
}
button.usage:hover:not(:disabled) {
  text-decoration: underline;
}
.reload {
  margin-left: auto;
}
.tag-editor > .dialog-body {
  margin-inline: 0;
}
.tag-toolbar,
.color-input {
  display: flex;
  align-items: center;
  gap: 10px;
}
.tag-toolbar {
  margin: 6px 0 14px;
  min-width: 0;
}
.tag-toolbar :deep(.ant-input-affix-wrapper) {
  min-width: 0;
  flex: 1;
}
.tag-toolbar :deep(.ant-input-prefix) {
  color: var(--co-muted);
}
.tag-list {
  list-style: none;
  margin: 0;
  padding: 0;
  border: 1px solid var(--co-border-secondary);
  border-radius: var(--co-radius-lg);
  overflow: hidden;
}
.tag-list li {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto auto;
  gap: 14px;
  align-items: center;
  padding: 13px 14px;
}
.tag-list li + li {
  border-top: 1px solid var(--co-border-secondary);
}
.tag-list li:hover {
  background: var(--co-subtle);
}
.swatch {
  width: 15px;
  height: 15px;
  flex: none;
  border: 1px solid var(--co-border);
  border-radius: var(--co-radius-pill);
}
.tag-info {
  display: grid;
  gap: 3px;
  min-width: 0;
}
bdi {
  font-weight: 600;
  overflow-wrap: anywhere;
}
code {
  font-family: var(--co-font-mono);
}
.no-tags {
  text-align: center;
  color: var(--co-muted);
  padding: 48px 16px;
}
.current-tag {
  display: grid;
  grid-template-columns: auto auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
  background: var(--co-subtle);
  margin-bottom: 16px;
  font-size: 13px;
  padding: 10px 12px;
  border-radius: var(--co-radius-md);
}
.current-tag bdi {
  min-width: 0;
}
.color-label {
  display: block;
  margin-top: 16px;
}
.color-input input[type="color"] {
  width: 44px;
  height: 36px;
  flex: none;
  cursor: pointer;
  padding: 3px;
  background: var(--co-input-bg);
  border: 1px solid var(--co-border);
  border-radius: var(--co-radius-sm);
}
.color-input :deep(.ant-input) {
  font-family: var(--co-font-mono);
}
.dialog-body p.validation {
  color: var(--co-danger-text);
  font-size: 12px;
  margin-top: 5px;
}
.restore {
  padding-inline: 0;
  margin-right: auto;
}
.review {
  margin-top: 14px;
}
.actions {
  margin-top: 18px;
}
@media (max-width: 480px) {
  .current-tag {
    grid-template-columns: auto minmax(0, 1fr) auto;
  }
  .current-tag > span:first-child {
    grid-column: 1 / -1;
  }
  .tag-list li {
    grid-template-columns: auto minmax(0, 1fr) auto;
    gap: 2px 9px;
    padding: 10px;
  }
  .tag-list .buttons {
    grid-column: 3;
    grid-row: 1 / 3;
  }
  .tag-list .buttons button {
    width: 36px;
    height: 40px;
  }
  .usage {
    grid-column: 2;
  }
  .tag-info code {
    display: none;
  }
  .tag-toolbar {
    gap: 6px;
  }
}
</style>
