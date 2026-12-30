<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import { computed, ref, onBeforeUnmount } from "vue";
import { Button as AButton, Checkbox as ACheckbox } from "ant-design-vue";
import { PhHardDrives } from "@phosphor-icons/vue";
import { api, ApiError, type Env } from "./api";
import { locale, t } from "./i18n";

const props = defineProps<{ rows: Env[]; busy: boolean; blocked: boolean }>();
const emit = defineEmits<{
  dismiss: [];
  stale: [reason: ApiError];
  confirm: [includeExtensionCache: boolean];
}>();
const extensions = ref(false);
const scanning = ref(false);
const message = ref("");
type Estimate = {
  files: number;
  bytes: number;
  partial: boolean;
  storage?: { freeBytes: number; totalBytes: number } | null;
};
const result = ref<Estimate>();
let scan: AbortController | undefined;

function reset() {
  scan?.abort();
  scan = undefined;
  scanning.value = false;
  result.value = undefined;
  message.value = "";
}
onBeforeUnmount(reset);
const units = ["B", "KiB", "MiB", "GiB", "TiB"];
const number = computed(
  () => new Intl.NumberFormat(locale.value, { maximumFractionDigits: 2 }),
);
function size(bytes: number) {
  let unit = 0;
  while (bytes >= 1024 && unit < units.length - 1) {
    bytes /= 1024;
    unit++;
  }
  return number.value.format(bytes) + " " + units[unit];
}
const storage = computed(() => {
  if (!result.value?.storage) return;
  const { freeBytes, totalBytes } = result.value.storage;
  if (
    !Number.isSafeInteger(freeBytes) ||
    !Number.isSafeInteger(totalBytes) ||
    totalBytes <= 0 ||
    freeBytes < 0 ||
    freeBytes > totalBytes
  )
    return;
  return {
    free: size(freeBytes),
    total: size(totalBytes),
    low: freeBytes / totalBytes < 0.1,
  };
});
function confirm() {
  if (props.busy || props.blocked || scanning.value) return;
  reset();
  emit("confirm", extensions.value);
}
async function measure() {
  if (props.busy || props.blocked || scanning.value) return;
  reset();
  scanning.value = true;
  const controller = new AbortController();
  scan = controller;
  const deadline = window.setTimeout(() => controller.abort(), 10000);
  try {
    const response = await api<Estimate>(
      "v1/environments/cache-usage",
      {
        ids: props.rows.map((r) => r.id),
        revisions: Object.fromEntries(
          props.rows.map((r) => [r.id, r.revision]),
        ),
        includeExtensionCache: extensions.value,
        includeStorage: true,
      },
      controller.signal,
    );
    if (scan === controller) result.value = response;
  } catch (err) {
    if (scan !== controller) return;
    if (
      err instanceof ApiError &&
      ["profile_changed", "environment_busy", "not_found"].includes(err.code)
    ) {
      emit("stale", err);
      return;
    }
    message.value = controller.signal.aborted
      ? t("连接超时，请重试。")
      : (err as Error).message;
  } finally {
    window.clearTimeout(deadline);
    if (scan === controller) {
      scan = undefined;
      scanning.value = false;
    }
  }
}
</script>
<template>
  <p v-if="rows.length === 1">
    {{
      t("清理「{name}」的网页和图形缓存？Cookie、站点数据和扩展设置会保留。", {
        name: rows[0].name,
      })
    }}
  </p>
  <template v-else>
    <p>
      {{
        t(
          "清理所选 {n} 个环境的网页和图形缓存？Cookie、站点数据和扩展设置会保留。",
          { n: rows.length },
        )
      }}
    </p>
    <ul class="cache-targets" tabindex="0" :aria-label="t('所选环境')">
      <li v-for="row in rows" :key="row.id">
        <span>#{{ row.seq }}</span> <bdi>{{ row.name }}</bdi>
      </li>
    </ul>
  </template>
  <ACheckbox
    v-model:checked="extensions"
    :disabled="busy || blocked"
    @change="reset"
    >{{ t("同时清理扩展安装包缓存") }}</ACheckbox
  >
  <div class="estimate">
    <AButton :disabled="busy || blocked" :loading="scanning" @click="measure">
      <template #icon><PhHardDrives aria-hidden="true" /></template
      >{{ t("估算大小") }}
    </AButton>
    <span v-if="result" role="status">
      {{
        t("缓存文件 {n} 个 · {size}", {
          n: result.files,
          size: size(result.bytes),
        })
      }}
      <span v-if="result.partial" class="incomplete">{{
        t("仅统计了部分文件。")
      }}</span>
      <span class="estimate-note">{{ t("实际释放的磁盘空间可能不同。") }}</span>
      <span v-if="storage" class="storage">
        {{
          t("驱动数据卷可用 {free} / {total}", {
            free: storage.free,
            total: storage.total,
          })
        }}
        <span v-if="storage.low" class="storage-warning">{{
          t("可用空间不足 10%。")
        }}</span>
      </span>
    </span>
    <span v-if="message" role="alert" class="incomplete">{{ message }}</span>
  </div>
  <div class="actions">
    <AButton autofocus :disabled="busy" @click="emit('dismiss')">{{
      t("取消")
    }}</AButton>
    <AButton
      type="primary"
      :disabled="scanning || blocked"
      :loading="busy"
      @click="confirm"
      >{{ t("确认清理缓存") }}</AButton
    >
  </div>
</template>
<style scoped>
.estimate,
.cache-targets {
  padding: 10px 12px;
  border-radius: var(--co-radius-lg);
  background: var(--co-subtle);
  border: 1px solid var(--co-border-secondary);
  color: var(--co-secondary-text);
  font-size: 13px;
}
.cache-targets {
  max-height: min(22vh, 165px);
  overflow: auto;
  display: grid;
  gap: 6px;
  list-style: none;
  overflow-wrap: anywhere;
}
.cache-targets span {
  font-variant-numeric: tabular-nums;
  color: var(--co-muted);
  margin-right: 6px;
}
.estimate {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 12px;
  margin: 12px 0 4px;
}
.estimate > span {
  flex: 1 1 140px;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.storage {
  display: block;
  margin-top: 6px;
}
.storage-warning {
  display: block;
  color: var(--co-warning-text);
  font-weight: 500;
}
.estimate-note {
  display: block;
  font-size: 12px;
}
.incomplete {
  display: block;
  color: var(--co-danger-text);
}
</style>
