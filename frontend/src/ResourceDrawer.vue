<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  shallowRef,
  watch,
} from "vue";
import { Button as AButton } from "ant-design-vue";
import { PhCaretLeft, PhCaretRight } from "@phosphor-icons/vue";
import { api, ApiError, type Env } from "./api";
import { locale, t } from "./i18n";
import PanelDrawer from "./PanelDrawer.vue";

type Identity = { id: string; instanceId: string };
type Reading = {
  processes: number;
  pssMiB: number | null;
  cpuPercent: number | null;
  sampleMs: number;
};
type Value = Reading | { code: string };
type Metric = "pssMiB" | "cpuPercent" | "processes";
const props = defineProps<{ rows: Env[] }>();
const masked = defineModel<boolean>("masked", { required: true });
const emit = defineEmits<{ dismiss: [] }>();

// A new instance of the same profile must never inherit an old reading.
const rows = props.rows.flatMap(({ id, name, seq, instance }) =>
  instance ? [{ id, instanceId: instance.instanceId, name, seq }] : [],
);
const limit = 12;
const pages = Math.ceil(rows.length / limit);
const page = ref(1);
const visible = computed(() =>
  rows.slice((page.value - 1) * limit, page.value * limit),
);
const header = ref<HTMLElement>();
const pending = shallowRef<AbortController>();
const snapshot = shallowRef<{ values: Value[]; at: Date }>();
const failure = ref("");
let closed = false;

function reset() {
  pending.value?.abort();
  pending.value = undefined;
  snapshot.value = undefined;
  failure.value = "";
}
function close() {
  closed = true;
  reset();
}
onMounted(measure);
onBeforeUnmount(close);
watch(
  masked,
  (hidden) => {
    if (hidden) reset();
  },
  { flush: "sync" },
);

function reason(code: string) {
  return code === "resources_unavailable"
    ? t("当前系统不支持资源测量。")
    : new ApiError(code).message;
}
async function measure() {
  if (closed || masked.value || pending.value || !visible.value.length) return;
  reset();
  const controller = new AbortController();
  pending.value = controller;
  const timeout = window.setTimeout(() => controller.abort(), 15000);
  const items = visible.value.map(({ id, instanceId }) => ({ id, instanceId }));
  try {
    const data = await api<(Identity & Value)[]>(
      "v1/console/resources",
      { items },
      controller.signal,
    );
    if (pending.value !== controller) return;
    controller.signal.throwIfAborted();
    if (!Array.isArray(data) || data.length !== items.length)
      throw new ApiError("request_failed");
    const values = items.map(({ id, instanceId }, i) => {
      const value = data[i];
      if (value?.id !== id || value.instanceId !== instanceId)
        return { code: "instance_changed" };
      if ("code" in value) return value;
      if (!Number.isSafeInteger(value.processes) || value.processes <= 0)
        return { code: "request_failed" };
      return value;
    });
    snapshot.value = { values, at: new Date() };
  } catch (error) {
    if (pending.value !== controller) return;
    failure.value = controller.signal.aborted
      ? t("连接超时，请重试。")
      : error instanceof ApiError
        ? reason(error.code)
        : (error as Error).message;
  } finally {
    clearTimeout(timeout);
    if (pending.value === controller) pending.value = undefined;
  }
}
async function go(n: number) {
  if (closed || masked.value || n < 1 || n > pages || n === page.value) return;
  reset();
  page.value = n;
  void measure();
  await nextTick();
  header.value?.scrollIntoView({ block: "start" });
  header.value?.focus({ preventScroll: true });
}

function reading(value: Value | undefined, key: Metric) {
  if (!value || "code" in value) return null;
  const n = value[key];
  return n !== null && Number.isFinite(n) && n >= 0 ? n : null;
}
const fields = computed(
  () =>
    [
      { key: "pssMiB", title: t("内存（PSS）"), unit: " MiB" },
      { key: "cpuPercent", title: "CPU", unit: "%" },
      { key: "processes", title: t("进程数"), unit: "" },
    ] as const,
);
const totals = computed(() =>
  fields.value.map((field) => {
    const values = (snapshot.value?.values ?? [])
      .map((r) => reading(r, field.key))
      .filter((n) => n !== null);
    return {
      ...field,
      count: values.length,
      total: values.length ? values.reduce((a, b) => a + b, 0) : null,
    };
  }),
);
const partial = computed(() =>
  totals.value.some((item) => item.count !== visible.value.length),
);
const format = computed(
  () => new Intl.NumberFormat(locale.value, { maximumFractionDigits: 2 }),
);
function metric(n: number | null, unit = "") {
  return n == null ? "—" : format.value.format(n) + unit;
}
const stamp = computed(() => {
  const current = snapshot.value;
  if (!current) return "";
  const time = current.at.toLocaleTimeString(locale.value, {
    hourCycle: "h23",
  });
  const samples = current.values.flatMap((v) =>
    "sampleMs" in v && Number.isFinite(v.sampleMs) && v.sampleMs > 0
      ? [v.sampleMs]
      : [],
  );
  if (!samples.length) return t("快照 {time}", { time });
  const low = Math.min(...samples),
    high = Math.max(...samples);
  return t("快照 {time} · 采样 {ms} 毫秒", {
    time,
    ms: low === high ? metric(low) : metric(low) + "–" + metric(high),
  });
});
const lines = computed(() =>
  visible.value.map((row, i) => {
    const sample = snapshot.value?.values[i];
    return {
      ...row,
      issue: sample && "code" in sample ? reason(sample.code) : "",
      values: fields.value.map((field) =>
        metric(reading(sample, field.key), field.unit),
      ),
    };
  }),
);
</script>
<template>
  <PanelDrawer
    kind="resources"
    :title="t('资源用量')"
    v-model:masked="masked"
    @closing="close"
    @dismiss="emit('dismiss')"
  >
    <div class="resources">
      <div class="resource-header" ref="header" tabindex="-1">
        <strong>{{ t("本页 {n} 个实例", { n: visible.length }) }}</strong>
        <AButton
          v-if="rows.length"
          data-initial-focus
          :loading="!!pending"
          @click="measure"
        >
          {{
            t(
              pending
                ? "测量中…"
                : failure
                  ? "重试"
                  : snapshot
                    ? "重新测量"
                    : "测量",
            )
          }}
        </AButton>
      </div>
      <p v-if="!rows.length" class="hint">{{ t("暂无运行实例") }}</p>
      <p v-if="failure" class="alert" role="alert">{{ failure }}</p>
      <div role="status" aria-atomic="true" :aria-busy="!!pending">
        <div class="summary" v-if="snapshot">
          <div class="summary-heading">
            <strong>{{ t(partial ? "本页小计" : "本页合计") }}</strong>
            <span>{{ stamp }}</span>
          </div>
          <dl>
            <div v-for="item in totals" :key="item.key">
              <dt>{{ item.title }}</dt>
              <dd>{{ metric(item.total, item.unit) }}</dd>
              <small v-if="partial">{{
                t("已测 {n} / {total}", {
                  n: item.count,
                  total: visible.length,
                })
              }}</small>
            </div>
          </dl>
          <p class="missing" v-if="partial">
            {{ t("缺测项以 — 表示，不计入小计。") }}
          </p>
        </div>
      </div>
      <p class="hint" v-if="rows.length">
        {{ t("进程树合计 · 单核满载为 100%") }}
      </p>
      <div class="resource-list" v-if="rows.length">
        <table :aria-label="t('资源用量')" :aria-busy="!!pending">
          <thead>
            <tr>
              <th scope="col">{{ t("序号 / 环境名称") }}</th>
              <th scope="col" v-for="field in fields" :key="field.key">
                {{ field.title }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="line in lines" :key="line.instanceId">
              <th scope="row">
                <span>#{{ line.seq }}</span> <bdi>{{ line.name }}</bdi>
              </th>
              <td colspan="3" v-if="line.issue" class="issue">
                {{ line.issue }}
              </td>
              <template v-else>
                <td v-for="(field, i) in fields" :key="field.key">
                  <span aria-hidden="true">{{ field.title }}</span>{{
                    line.values[i]
                  }}
                </td>
              </template>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    <template #footer="{ dismiss }">
      <div class="resource-footer">
        <nav v-if="pages > 1" :aria-label="t('环境分页')">
          <AButton
            :aria-label="t('上一页')"
            :disabled="page <= 1"
            @click="go(page - 1)"
            ><template #icon><PhCaretLeft aria-hidden="true" /></template
          ></AButton>
          <span aria-live="polite">{{ page }} / {{ pages }}</span>
          <AButton
            :aria-label="t('下一页')"
            :disabled="page >= pages"
            @click="go(page + 1)"
            ><template #icon><PhCaretRight aria-hidden="true" /></template
          ></AButton>
        </nav>
        <AButton @click="dismiss">{{ t("关闭") }}</AButton>
      </div>
    </template>
  </PanelDrawer>
</template>
<style scoped>
.resources {
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.resource-header,
.resource-footer,
.summary-heading,
nav {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.resource-header,
.summary-heading {
  justify-content: space-between;
}
.resource-header {
  margin-bottom: 12px;
  scroll-margin-top: 12px;
}
.resource-footer {
  justify-content: flex-end;
}
nav {
  margin-right: auto;
  font-variant-numeric: tabular-nums;
}
.summary,
.resource-list {
  border: 1px solid var(--co-border-secondary);
  border-radius: var(--co-radius-lg);
}
.summary {
  background: var(--co-subtle);
  padding: 12px 15px;
}
.summary-heading,
.hint,
dt,
small,
td span {
  color: var(--co-muted);
  font-size: 12px;
}
.summary-heading strong {
  color: var(--co-secondary-text);
  font-weight: 500;
  font-size: 13px;
}
dl {
  display: grid;
  grid-template-columns: 1.3fr 1fr 1fr;
  gap: 8px;
  margin: 10px 0 0;
}
dd {
  margin: 4px 0 0;
  font-size: 18px;
  font-weight: 600;
}
.missing,
.issue {
  color: var(--co-warning-text);
  font-size: 13px;
}
.missing {
  margin: 8px 0 0;
}
.hint {
  margin: 10px 0;
}
.resource-list {
  overflow: hidden;
}
table {
  border-collapse: collapse;
  width: 100%;
  font-size: 13px;
  table-layout: fixed;
  white-space: normal;
}
th,
td {
  padding: 11px 12px;
  text-align: end;
}
tbody th {
  color: var(--co-text);
  background: transparent;
}
td {
  border: 0;
}
th:first-child {
  text-align: start;
  width: 39%;
}
th:nth-child(2) {
  width: 25%;
}
th span {
  color: var(--co-muted);
  margin-right: 3px;
}
tbody tr {
  border-top: 1px solid var(--co-border-secondary);
}
td span {
  display: none;
}
@media (max-width: 640px) {
  .summary {
    padding: 10px;
  }
  dd {
    font-size: 15px;
  }
  table,
  tbody {
    display: block;
  }
  thead {
    position: absolute;
    width: 1px;
    height: 1px;
    clip-path: inset(50%);
    overflow: hidden;
  }
  tbody tr {
    display: grid;
    grid-template-columns: 1.3fr 1fr 1fr;
    padding: 12px;
    gap: 7px;
  }
  tbody tr:first-child {
    border-top: 0;
  }
  th,
  td {
    text-align: start;
    padding: 0;
    display: block;
  }
  th:first-child,
  .issue {
    width: 100%;
    grid-column: 1/-1;
  }
  td span {
    display: block;
    margin-bottom: 3px;
  }
}
</style>
