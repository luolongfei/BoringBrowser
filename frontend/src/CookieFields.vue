<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useId, watch } from "vue";
import {
  Button as AButton,
  Input as AInput,
  Textarea as ATextarea,
} from "ant-design-vue";
import { PhPlus } from "@phosphor-icons/vue";
import { t } from "./i18n";
import Modal from "./Modal.vue";
import {
  maxCookieGroups,
  parseCookieRows,
  type CookieDraft,
  type CookieIssue,
  type CookieRow,
} from "./cookieFields";

const props = defineProps<{
  draft: CookieDraft & { replaceCookies: boolean };
  savedCount: number;
  disabled: boolean;
  invalid?: string;
  inputPrefix?: string;
}>();
const emit = defineEmits<{ clearError: [] }>();
const root = ref<HTMLElement>();
// Keep error associations across a privacy remount of the same editor.
const prefix = props.inputPrefix ?? useId();
const hasInput = computed(() =>
  props.draft.cookieRows.some((row) => row.text.trim() || row.hostname.trim()),
);
// An empty replacement must survive a privacy remount until explicitly cancelled.
const replacing = computed(() => props.draft.replaceCookies || hasInput.value);
const backupIssue = ref<CookieIssue>();
const notice = ref("");
const backupCount = ref(0);
let revision = 0;

function cancelBackup() {
  revision++;
  backupCount.value = 0;
}
onBeforeUnmount(cancelBackup);
function changed() {
  cancelBackup();
  notice.value = "";
  backupIssue.value = undefined;
  emit("clearError");
}
watch(() => props.draft, changed, { flush: "sync" });
watch(
  [
    () => props.disabled,
    () => props.savedCount,
    () => props.draft.clearCookies,
    () => props.draft.replaceCookies,
    () => props.draft.cookieRows,
  ],
  cancelBackup,
  { deep: true, flush: "sync" },
);

function fieldId(index: number, key: keyof CookieRow) {
  return `${prefix}-${key}-${index}`;
}
function fieldState(index: number, key: keyof CookieRow) {
  const id = fieldId(index, key);
  const local =
    backupIssue.value?.index === index && backupIssue.value.field === key;
  return {
    id,
    "aria-invalid": local || props.invalid === id,
    "aria-describedby": local
      ? prefix + "-notice"
      : props.invalid === id
        ? "editor-error"
        : undefined,
  };
}
function field(index: number, key: keyof CookieRow) {
  return root.value?.querySelector<HTMLInputElement | HTMLTextAreaElement>(
    `[id="${fieldId(index, key)}"]`,
  );
}
function focus(index: number, key: keyof CookieRow = "text") {
  nextTick(() => field(index, key)?.focus());
}
function replace() {
  changed();
  props.draft.replaceCookies = true;
  focus(0);
}
function reset(remove = false) {
  changed();
  props.draft.cookieRows = [{ text: "", hostname: "" }];
  props.draft.clearCookies = remove;
  props.draft.replaceCookies = false;
  if (!props.savedCount) focus(0);
}
function add() {
  changed();
  props.draft.cookieRows.push({ text: "", hostname: "" });
  focus(props.draft.cookieRows.length - 1);
}
function remove(index: number) {
  changed();
  props.draft.cookieRows.splice(index, 1);
  focus(Math.min(index, props.draft.cookieRows.length - 1));
}

async function paste(index: number) {
  const target = field(index, "text");
  if (!target || props.disabled) return;
  const row = props.draft.cookieRows[index];
  const start = target.selectionStart ?? row.text.length;
  const end = target.selectionEnd ?? start;
  const version = ++revision;
  let text: string;
  try {
    text = await navigator.clipboard.readText();
  } catch {
    text = "";
  }
  // Permissions can resolve after the user has changed profiles or edited this row.
  if (
    version !== revision ||
    !target.isConnected ||
    props.disabled ||
    props.draft.cookieRows[index] !== row
  )
    return;
  changed();
  target.focus();
  if (!text.trim()) {
    notice.value = "无法读取剪贴板，请手动粘贴。";
    return;
  }
  target.setRangeText(text, start, end, "end");
  row.text = target.value;
}

function checked() {
  const result = parseCookieRows(props.draft.cookieRows);
  if (
    Array.isArray(result) &&
    props.savedCount &&
    replacing.value &&
    !result.length
  )
    return {
      index: 0,
      field: "text",
      message: "请填写 Cookie，或取消替换。",
    } satisfies CookieIssue;
  return result;
}
function validate() {
  cancelBackup();
  notice.value = "";
  backupIssue.value = undefined;
  const result = checked();
  if (!Array.isArray(result))
    return {
      message: result.message,
      field: fieldId(result.index, result.field),
    };
}
defineExpose({ validate, cancelBackup });

function backupValues() {
  const result = checked();
  if (Array.isArray(result)) {
    backupIssue.value = undefined;
    return result;
  }
  backupIssue.value = result;
  notice.value = result.message;
  focus(result.index, result.field);
}
function canBackup() {
  return (
    root.value?.isConnected &&
    !props.disabled &&
    !props.draft.clearCookies &&
    (!props.savedCount || replacing.value)
  );
}
function backup() {
  if (!canBackup() || backupCount.value) return;
  revision++; // Ignore clipboard reads that resolve after confirmation opens.
  notice.value = "";
  // Keep only a count while the dialog is open.
  backupCount.value = backupValues()?.length ?? 0;
}
function confirmBackup() {
  const count = backupCount.value;
  cancelBackup();
  if (!count || !canBackup()) return;
  const values = backupValues();
  if (!values || values.length !== count) return;
  const link = document.createElement("a");
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(values, null, 2)], { type: "application/json" }),
  );
  try {
    link.href = url;
    link.download = "startup-cookies.json";
    link.click();
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
</script>

<template>
  <div ref="root" class="cookie-fields full">
    <p class="hint">{{ t("下次成功启动时，在打开网页前导入一次。") }}</p>
    <div v-if="savedCount" class="toolbar saved">
      <span role="status">{{
        draft.clearCookies
          ? t("保存后移除待导入项，浏览器中的 Cookie 不受影响。")
          : replacing
            ? t("保存后将替换全部待导入项。")
            : t("待导入 {n} 条 Cookie，内容已隐藏。", { n: savedCount })
      }}</span>
      <AButton
        v-if="draft.clearCookies"
        type="link"
        size="small"
        html-type="button"
        :disabled="disabled"
        @click="reset()"
        >{{ t("撤销移除") }}</AButton
      >
      <AButton
        v-else-if="replacing"
        type="link"
        size="small"
        html-type="button"
        :disabled="disabled"
        @click="reset()"
        >{{ t("取消替换") }}</AButton
      >
      <template v-else>
        <AButton
          type="link"
          size="small"
          html-type="button"
          :disabled="disabled"
          @click="replace"
          >{{ t("替换待导入项") }}</AButton
        >
        <AButton
          type="link"
          size="small"
          html-type="button"
          :disabled="disabled"
          danger
          @click="reset(true)"
          >{{ t("移除待导入项") }}</AButton
        >
      </template>
    </div>
    <template v-if="!savedCount || replacing">
      <div
        v-for="(row, index) in draft.cookieRows"
        :key="index"
        class="cookie-row preference"
      >
        <div class="toolbar">
          <label :for="fieldId(index, 'text')">{{
            t("第 {n} 组 Cookie", { n: index + 1 })
          }}</label>
          <AButton
            html-type="button"
            type="link"
            size="small"
            :disabled="disabled"
            @click="paste(index)"
            >{{ t("粘贴") }}</AButton
          >
          <AButton
            v-if="draft.cookieRows.length > 1"
            html-type="button"
            type="link"
            size="small"
            danger
            :disabled="disabled"
            @click="remove(index)"
            >{{ t("移除这组") }}</AButton
          >
        </div>
        <ATextarea
          v-bind="fieldState(index, 'text')"
          v-model:value="row.text"
          :rows="3"
          :disabled="disabled"
          :placeholder="t('JSON 对象、数组或 Cookie 请求头')"
          autocomplete="off"
          autocorrect="off"
          autocapitalize="off"
          :spellcheck="false"
          @input="changed"
        />
        <div class="hostname">
          <label :for="fieldId(index, 'hostname')">{{
            t("域名（请求头必填）")
          }}</label>
          <AInput
            v-bind="fieldState(index, 'hostname')"
            v-model:value="row.hostname"
            :disabled="disabled"
            placeholder="example.test"
            autocomplete="off"
            autocorrect="off"
            autocapitalize="off"
            :spellcheck="false"
            @input="changed"
          />
        </div>
      </div>
      <p v-if="notice" :id="prefix + '-notice'" class="alert" role="alert">
        {{ t(notice) }}
      </p>
      <div class="toolbar bottom">
        <AButton
          html-type="button"
          :disabled="disabled || draft.cookieRows.length >= maxCookieGroups"
          :title="
            draft.cookieRows.length >= maxCookieGroups
              ? t('最多添加 20 组 Cookie。')
              : undefined
          "
          @click="add"
        >
          <template #icon><PhPlus aria-hidden="true" /></template>
          {{ t("添加一组 Cookie") }}
        </AButton>
        <AButton
          class="cookie-backup-open"
          html-type="button"
          type="link"
          size="small"
          :disabled="disabled || !hasInput"
          @click="backup"
          >{{ t("备份本次输入") }}</AButton
        >
        <AButton
          html-type="button"
          type="link"
          size="small"
          danger
          :disabled="disabled || (!hasInput && draft.cookieRows.length === 1)"
          @click="reset()"
          >{{ t("清空本次输入") }}</AButton
        >
      </div>
      <p class="hint">
        {{
          hasInput
            ? t("导出文件可能包含登录凭据，请妥善保管。")
            : t("仅限获准使用的测试数据")
        }}
      </p>
    </template>
  </div>
  <Teleport v-if="backupCount" to="body">
    <Modal :title="t('备份本次输入')" @dismiss="cancelBackup">
      <section class="dialog-body">
        <p>
          {{
            t("将本次输入的 {n} 条 Cookie 导出为明文 JSON 文件。", {
              n: backupCount,
            })
          }}
        </p>
        <p class="note">{{ t("导出文件可能包含登录凭据，请妥善保管。") }}</p>
      </section>
      <div class="actions">
        <AButton
          class="cookie-backup-cancel"
          html-type="button"
          autofocus
          @click="cancelBackup"
          >{{ t("取消") }}</AButton
        >
        <AButton
          class="cookie-backup-confirm"
          html-type="button"
          type="primary"
          :disabled="disabled"
          @click="confirmBackup"
          >{{ t("确认导出") }}</AButton
        >
      </div>
    </Modal>
  </Teleport>
</template>

<style scoped>
.cookie-fields,
.cookie-row {
  display: grid;
  min-width: 0;
  gap: 8px;
}
.cookie-fields .hint {
  margin: 0;
  line-height: 1.5;
}
.cookie-row + .cookie-row {
  border-top: 1px dashed var(--co-border-secondary);
  padding-top: 8px;
}
.toolbar,
.hostname {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 10px;
  color: var(--co-secondary-text);
  font-size: 12.5px;
}
.toolbar label,
.saved span,
.bottom button:first-child {
  margin-inline-end: auto;
}
.toolbar label {
  font-weight: 500;
}
.toolbar .ant-btn-link {
  min-height: 30px;
  padding-inline: 0;
}
.hostname input {
  min-width: 0;
  flex: 1 1 160px;
}
.cookie-row :is(input, textarea) {
  background: var(--co-input-bg);
  color: var(--co-text);
  border-color: var(--co-border);
  border-radius: var(--co-radius);
}
.cookie-row :is(input, textarea):focus {
  border-color: var(--co-focus);
  box-shadow: 0 0 0 3px var(--co-focus-ring);
}
.cookie-row [aria-invalid="true"] {
  border-color: var(--co-danger);
}
</style>
