<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import { onBeforeUnmount, ref, shallowRef } from "vue";
import { Button as AButton } from "ant-design-vue";
import { api, ApiError } from "./api";
import { locale, t } from "./i18n";

interface Instance {
  id: string;
  instanceId: string;
}
interface Usage extends Instance {
  processes: number;
  pssMiB: number | null;
  cpuPercent: number | null;
  sampleMs: number;
}
const props = defineProps<Instance>();
const sample = shallowRef<Usage & { time: Date }>();
const pending = shallowRef<AbortController>();
const failure = ref("");

// The parent keys this component by both profile and instance.
onBeforeUnmount(() => {
  pending.value?.abort();
  pending.value = undefined;
});

async function measure() {
  if (pending.value) return;
  const request = new AbortController();
  pending.value = request;
  failure.value = "";
  const deadline = window.setTimeout(() => request.abort(), 15000);
  try {
    const data = await api<Usage>(
      "v1/instances/resources",
      { id: props.id, instanceId: props.instanceId },
      request.signal,
    );
    if (pending.value !== request) return;
    request.signal.throwIfAborted();
    if (data?.id !== props.id || data.instanceId !== props.instanceId)
      throw new ApiError("instance_changed");
    sample.value = { ...data, time: new Date() };
  } catch (error) {
    if (pending.value !== request) return;
    sample.value = undefined;
    failure.value = request.signal.aborted
      ? "连接超时，请重试。"
      : error instanceof ApiError && error.code === "resources_unavailable"
        ? "当前系统不支持资源测量。"
        : (error as Error).message;
  } finally {
    window.clearTimeout(deadline);
    pending.value = undefined;
  }
}

function metric(value: number | null, suffix = "") {
  return value == null
    ? "—"
    : value.toLocaleString(locale.value, { maximumFractionDigits: 2 }) + suffix;
}
</script>
<template>
  <section class="resource-usage" :aria-label="t('资源用量')">
    <div class="bar">
      <strong>{{ t("资源用量") }}</strong>
      <AButton size="small" :loading="!!pending" @click="measure">
        {{ t(pending ? "测量中…" : sample ? "重新测量" : "测量") }}
      </AButton>
    </div>
    <div role="status" aria-atomic="true" :aria-busy="!!pending">
      <p v-if="failure" class="hint failure">{{ t(failure) }}</p>
      <template v-else-if="sample">
        <dl>
          <div>
            <dt>{{ t("内存（PSS）") }}</dt>
            <dd>{{ metric(sample.pssMiB, " MiB") }}</dd>
          </div>
          <div>
            <dt>CPU</dt>
            <dd>{{ metric(sample.cpuPercent, "%") }}</dd>
          </div>
          <div>
            <dt>{{ t("进程数") }}</dt>
            <dd>{{ metric(sample.processes) }}</dd>
          </div>
        </dl>
        <p class="hint">
          <span>{{ t("进程树合计 · 单核满载为 100%") }}</span>
          <span>{{
            t("快照 {time} · 采样 {ms} 毫秒", {
              time: sample.time.toLocaleTimeString(locale, {
                hourCycle: "h23",
              }),
              ms: metric(sample.sampleMs),
            })
          }}</span>
        </p>
      </template>
    </div>
  </section>
</template>
<style scoped>
.bar,
dl,
.hint {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 4px 12px;
}
dl {
  margin: 10px 0 0;
}
dt {
  color: var(--co-muted);
  font-size: 12.5px;
}
dd,
.hint {
  font-variant-numeric: tabular-nums;
}
dd {
  font-size: 17px;
  margin: 3px 0 0;
}
.hint.failure {
  color: var(--co-danger-text);
}
@media (max-width: 560px) {
  dd {
    font-size: 15px;
  }
}
</style>
