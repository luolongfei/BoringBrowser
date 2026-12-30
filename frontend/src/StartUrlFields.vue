<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import { computed, nextTick, ref } from "vue";
import { Button as AButton } from "ant-design-vue";
import {
  PhArrowDown,
  PhArrowUp,
  PhCaretDown,
  PhTrash,
} from "@phosphor-icons/vue";
import { t } from "./i18n";
import {
  editStartUrl,
  maxStartUrls,
  startUrlRange,
  startUrls,
  uniqueStartUrls,
  type UrlAction,
} from "./startUrls";

const props = defineProps<{ disabled: boolean }>();
const emit = defineEmits<{ change: [] }>();
const text = defineModel<string>({ required: true });
const expanded = defineModel<boolean>("expanded", { required: true });
const rows = computed(() => startUrls(text.value));
const over = computed(() => rows.value.length > maxStartUrls);
const unique = computed(() => uniqueStartUrls(rows.value));
const repeats = computed(() => rows.value.length - unique.value.length);
const list = ref<HTMLOListElement>();
const actions = [
  {
    key: "up",
    icon: PhArrowUp,
    label: (n: number) => t("上移第 {n} 个网址", { n }),
  },
  {
    key: "down",
    icon: PhArrowDown,
    label: (n: number) => t("下移第 {n} 个网址", { n }),
  },
  {
    key: "remove",
    icon: PhTrash,
    label: (n: number) => t("移除第 {n} 个网址", { n }),
  },
] as const;

function selectUrl(index: number, throughEnd = false) {
  const field = document.querySelector<HTMLTextAreaElement>("#urls");
  if (!field || props.disabled) return;
  const range = startUrlRange(field.value, index);
  if (!range) return;
  field.focus();
  field.setSelectionRange(
    range.start,
    throughEnd ? field.value.length : range.end,
  );
}

function deduplicate() {
  if (props.disabled || !repeats.value) return;
  text.value = unique.value.join("\n");
  emit("change");
  document.getElementById("urls")?.focus();
}

async function edit(index: number, action: UrlAction, keyboard = false) {
  if (props.disabled || over.value) return;
  const result = editStartUrl(rows.value, index, action);
  if (!result) return;
  text.value = result.text;
  emit("change");
  await nextTick();
  const row = list.value?.children[result.focus];
  if (!row) {
    document.getElementById("urls")?.focus();
    return;
  }
  // Keep repeated moves on the same URL. Avoid reversing direction at an edge.
  const control = keyboard
    ? null
    : row.querySelector<HTMLButtonElement>("." + action + ":enabled");
  (control ?? row.querySelector<HTMLButtonElement>(".edit"))?.focus();
}
</script>

<template>
  <div v-if="rows.length" class="url-tools">
    <div class="url-toolbar">
      <span role="status" :class="{ excess: over }">
        {{ rows.length }} / {{ maxStartUrls }}
      </span>
      <AButton
        v-if="repeats"
        type="link"
        size="small"
        :disabled="disabled"
        @click="deduplicate"
        >{{ t("去重（{n}）", { n: repeats }) }}</AButton
      >
      <AButton
        v-if="over"
        type="link"
        size="small"
        :disabled="disabled"
        @click="selectUrl(maxStartUrls, true)"
        >{{ t("选择超出的网址") }}</AButton
      >
      <AButton
        v-else
        type="text"
        size="small"
        :disabled="disabled"
        :aria-expanded="expanded"
        aria-controls="url-order"
        @click="expanded = !expanded"
        >{{ t("启动顺序") }}<PhCaretDown :size="14" aria-hidden="true"
      /></AButton>
    </div>
    <ol
      v-if="!over"
      v-show="expanded"
      id="url-order"
      ref="list"
      :aria-label="t('启动顺序')"
      dir="ltr"
    >
      <li v-for="(url, index) in expanded ? rows : []" :key="index">
        <span class="number" aria-hidden="true">{{ index + 1 }}</span>
        <button
          type="button"
          class="edit"
          :title="url"
          :aria-label="t('编辑第 {n} 个网址', { n: index + 1 })"
          :aria-describedby="'url-value-' + index"
          aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
          @click="selectUrl(index)"
          @keydown.alt.up.exact.prevent="edit(index, 'up', true)"
          @keydown.alt.down.exact.prevent="edit(index, 'down', true)"
        >
          <bdi :id="'url-value-' + index">{{ url }}</bdi>
        </button>
        <AButton
          v-for="{ key: action, icon, label } in actions"
          :key="action"
          type="text"
          :class="action"
          :danger="action === 'remove'"
          :disabled="
            disabled ||
            (action === 'up' && !index) ||
            (action === 'down' && index === rows.length - 1)
          "
          :aria-label="label(index + 1)"
          :title="label(index + 1)"
          :aria-describedby="'url-value-' + index"
          @click="edit(index, action)"
          ><template #icon
            ><component :is="icon" :size="16" aria-hidden="true" /></template
        ></AButton>
      </li>
    </ol>
  </div>
</template>

<style scoped>
.url-tools {
  min-width: 0;
  container-type: inline-size;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  color: var(--co-muted);
}
.url-toolbar,
li {
  display: flex;
  align-items: center;
  gap: 4px;
}
.url-toolbar {
  flex-wrap: wrap;
}
.url-toolbar span[role="status"] {
  margin-right: auto;
  white-space: nowrap;
}
.url-toolbar button {
  min-height: 30px;
  height: auto;
  max-width: 100%;
  white-space: normal;
  line-height: 1.35;
}
.excess {
  color: var(--co-danger);
}
[aria-expanded="true"] svg {
  transform: rotate(180deg);
}
ol {
  padding: 0;
  margin: 4px 0 0;
  list-style: none;
}
li + li {
  border-top: 1px solid var(--co-border-secondary);
}
.number {
  width: 2ch;
  text-align: right;
}
.edit {
  flex: 1;
  min-width: 0;
  padding: 8px 4px;
  text-align: left;
  color: var(--co-text);
  background: transparent;
  border: 0;
  border-radius: var(--co-radius-sm);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.edit:hover {
  color: var(--co-accent);
  background: var(--co-hover);
}
.edit:focus-visible {
  outline: 2px solid var(--co-focus);
}
@container (max-width: 340px) {
  li {
    flex-wrap: wrap;
    justify-content: flex-end;
    row-gap: 0;
    padding-block: 4px;
  }
  .edit {
    flex: 1 1 85%;
  }
}
</style>
