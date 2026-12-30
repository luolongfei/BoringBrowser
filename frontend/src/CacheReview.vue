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
type Estimate = { files: number; bytes: number; partial: boolean };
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
const size = computed(() => {
  const bytes = result.value?.bytes ?? 0;
  const unit =
    bytes >= 2 ** 30 ? 3 : bytes >= 2 ** 20 ? 2 : bytes >= 1024 ? 1 : 0;
  return (
    new Intl.NumberFormat(locale.value, { maximumFractionDigits: 2 }).format(
      bytes / 1024 ** unit,
    ) +
    " " +
    ["B", "KiB", "MiB", "GiB"][unit]
  );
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
    <span v-if="result" role="status"
      >{{ t("缓存文件 {n} 个 · {size}", { n: result.files, size })
      }}<span v-if="result.partial" class="incomplete">
        {{ t("仅统计了部分文件。") }}</span
      ><span class="estimate-note">{{
        t("实际释放的磁盘空间可能不同。")
      }}</span></span
    >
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
