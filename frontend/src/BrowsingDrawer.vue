<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from "vue";
import {
  Button as AButton,
  Input as AInput,
  Pagination as APagination,
  RadioGroup as ARadioGroup,
} from "ant-design-vue";
import { PhArrowRight } from "@phosphor-icons/vue";
import PanelDrawer from "./PanelDrawer.vue";
import { api, ApiError, type Env, type Browsing } from "./api";
import {
  flags,
  browsingPlan,
  type BatchDraft,
  type Choice,
  type Setting,
} from "./batchBrowsing";
import { parseDiskCacheMiB } from "./editorNumbers";
import { t } from "./i18n";

const props = defineProps<{ rows: Env[] }>();
const masked = defineModel<boolean>("masked", { required: true });
const emit = defineEmits<{ dismiss: []; saved: [updated: number] }>();
// Retain the exact revisions and displayed values the administrator reviewed.
const rows = props.rows.map(
  ({ id, seq, name, revision, instance, browsing }) => ({
    id,
    seq,
    name,
    revision,
    instance,
    browsing: { ...browsing },
  }),
);
const fields: Setting[] = ["blockImages", ...flags, "diskCacheMiB"];
const labels = computed<Record<Setting, string>>(() => ({
  blockImages: t("禁止加载图片"),
  blockMedia: t("禁止音视频请求"),
  limitAutoplay: t("限制有声自动播放"),
  muteAudio: t("静音"),
  blockNotifications: t("禁止消息通知"),
  memorySaver: t("省内存模式"),
  blockTranslation: t("禁止翻译提示"),
  blockPasswordPrompt: t("禁止保存密码弹窗"),
  disableGpu: t("使用硬件加速"),
  diskCacheMiB: t("磁盘缓存建议值"),
}));
const draft = reactive<BatchDraft>({ imageLimitKiB: "0" });
const diskCacheText = ref("");
const plan = computed(() =>
  browsingPlan(
    rows,
    draft.diskCacheMiB === "on"
      ? { ...draft, diskCacheValue: parseDiskCacheMiB(diskCacheText.value) }
      : draft,
  ),
);
const dirty = computed(() =>
  fields.some((key) => (draft[key] ?? "keep") !== "keep"),
);
const affected = computed(() =>
  plan.value.preview.flatMap(({ changed }, i) =>
    changed.length ? [{ ...rows[i], changed }] : [],
  ),
);
const page = ref(1);
const limit = 10;
const visible = computed(() =>
  affected.value.slice((page.value - 1) * limit, page.value * limit),
);
const saving = ref(false);
const stale = ref(false);
const locked = computed(() => saving.value || stale.value || plan.value.stale);
const problem = ref("");
const notice = ref<HTMLElement>();
const heading = ref<HTMLElement>();
const controller = new AbortController();
let closed = false;
onBeforeUnmount(() => {
  closed = true;
  controller.abort();
});
watch([draft, diskCacheText], () => {
  page.value = 1;
  if (!stale.value) problem.value = "";
});
function choices(key: Setting) {
  if (key === "diskCacheMiB")
    return [
      { value: "keep", label: t("不变") },
      { value: "on", label: t("自定义") },
      { value: "off", label: t("恢复默认") },
    ];
  return [
    { value: "keep", label: t("不变") },
    { value: key === "disableGpu" ? "off" : "on", label: t("开启") },
    { value: key === "disableGpu" ? "on" : "off", label: t("停用") },
  ];
}
function setValue(key: Setting, value: Choice) {
  if (!locked.value) draft[key] = value;
}
function describe(key: Setting, settings: Browsing) {
  if (key === "diskCacheMiB")
    return settings.diskCacheMiB
      ? settings.diskCacheMiB + " MiB"
      : t("默认设置");
  const enabled = Boolean(settings[key]);
  if (key === "blockImages" && enabled)
    return settings.imageLimitKiB
      ? "≥ " + settings.imageLimitKiB + " KiB"
      : t("拦截全部");
  return (key === "disableGpu" ? !enabled : enabled) ? t("开启") : t("停用");
}
function showPage(target: number) {
  page.value = target;
  void reveal();
}
async function reveal() {
  await nextTick();
  heading.value?.scrollIntoView({ block: "start" });
  heading.value?.focus({ preventScroll: true });
}
async function save() {
  const body = plan.value.payload;
  if (closed || locked.value || masked.value || !body) return;
  saving.value = true;
  problem.value = "";
  const timer = window.setTimeout(() => controller.abort(), 20000);
  try {
    const data = await api<{ updated: number }>(
      "v1/console/browsing",
      body,
      controller.signal,
    );
    if (closed) return;
    if (!Number.isInteger(data?.updated) || data.updated !== plan.value.changed)
      throw new Error(t("请刷新列表确认结果。"));
    emit("saved", data.updated);
  } catch (error) {
    if (closed) return;
    // A lost response leaves the outcome unknown. Don't resubmit over a new state.
    stale.value =
      !(error instanceof ApiError) ||
      ["profile_changed", "not_found", "environment_busy"].includes(error.code);
    if (
      stale.value &&
      !(error instanceof ApiError && error.code === "profile_changed")
    )
      window.dispatchEvent(new Event("profile-changed"));
    problem.value = controller.signal.aborted
      ? t("保存超时，请刷新列表确认结果。")
      : (error as Error).message;
    await nextTick();
    notice.value?.focus();
  } finally {
    window.clearTimeout(timer);
    saving.value = false;
  }
}
</script>

<template>
  <PanelDrawer
    kind="browsing"
    :title="t('批量设置')"
    v-model:masked="masked"
    :busy="saving"
    :dirty="dirty"
    @dismiss="emit('dismiss')"
  >
    <section class="options" :aria-label="t('常用设置')">
      <div v-for="key in fields" :key="key" class="rule">
        <div class="field">
          <div :id="'rule-' + key">
            {{ labels[key] }}
            <small v-if="key === 'diskCacheMiB'">{{
              t("仅适用于完整 Chromium，实际占用可能更高。")
            }}</small>
            <small
              v-else-if="
                [
                  'blockTranslation',
                  'blockPasswordPrompt',
                  'memorySaver',
                ].includes(key)
              "
              >{{ t("完整 Chromium") }}</small
            >
          </div>
          <ARadioGroup
            :aria-labelledby="'rule-' + key"
            :name="'rule-' + key"
            :disabled="locked"
            :value="draft[key] ?? 'keep'"
            :options="choices(key)"
            option-type="button"
            button-style="solid"
            @update:value="setValue(key, $event)"
          />
        </div>
        <template v-if="key === 'blockImages' && draft.blockImages === 'on'">
          <div class="field threshold">
            <label for="batch-image-limit">{{ t("拦截阈值（KiB）") }}</label>
            <AInput
              id="batch-image-limit"
              inputmode="numeric"
              :disabled="locked"
              :status="plan.invalidLimit ? 'error' : undefined"
              :aria-invalid="plan.invalidLimit"
              aria-describedby="batch-limit-note"
              v-model:value="draft.imageLimitKiB"
            />
          </div>
          <p
            class="limit-note"
            id="batch-limit-note"
            :class="{ invalid: plan.invalidLimit }"
            aria-live="polite"
          >
            {{
              plan.invalidLimit
                ? t("拦截阈值须为 0 至 2097151 的整数。")
                : t("0 拦截全部。大于 0 时，拦截声明大小达到阈值的图片。")
            }}
          </p>
        </template>
        <template v-if="key === 'diskCacheMiB' && draft.diskCacheMiB === 'on'">
          <div class="field threshold">
            <label for="batch-disk-cache" id="batch-cache-range"
              >1–2047 MiB</label
            >
            <AInput
              id="batch-disk-cache"
              inputmode="numeric"
              :disabled="locked"
              :status="plan.invalidCache ? 'error' : undefined"
              :aria-invalid="plan.invalidCache"
              aria-labelledby="rule-diskCacheMiB batch-cache-range"
              :aria-describedby="
                plan.invalidCache ? 'batch-cache-note' : undefined
              "
              v-model:value="diskCacheText"
            />
          </div>
          <p
            v-if="plan.invalidCache"
            class="limit-note invalid"
            id="batch-cache-note"
            role="alert"
          >
            {{ t("请输入 1–2047 的整数。") }}
          </p>
        </template>
      </div>
    </section>
    <section v-if="plan.payload" class="review">
      <h3 tabindex="-1" ref="heading">{{ t("更改预览") }}</h3>
      <ol>
        <li v-for="row in visible" :key="row.id">
          <h4>
            <span>#{{ row.seq }}</span> {{ row.name }}
          </h4>
          <div v-for="key in row.changed" :key="key" class="delta">
            <span>{{ labels[key] }}</span>
            <span class="changes"
              ><span>{{ describe(key, row.browsing) }}</span
              ><PhArrowRight aria-hidden="true" :size="14" /><strong>{{
                describe(key, plan.payload.browsing)
              }}</strong></span
            >
          </div>
        </li>
      </ol>
      <APagination
        v-if="affected.length > limit"
        :total="affected.length"
        :current="page"
        :page-size="limit"
        simple
        @change="showPage"
      />
    </section>
    <template #footer="{ dismiss }">
      <p
        v-if="problem || plan.stale"
        tabindex="-1"
        ref="notice"
        class="alert"
        role="alert"
      >
        {{ problem || t("环境已变更。请重新打开后再操作。") }}
      </p>
      <div class="actions">
        <button
          v-if="!plan.invalidLimit && !plan.invalidCache"
          type="button"
          class="count"
          :disabled="locked || !plan.payload"
          @click="reveal"
          aria-live="polite"
        >
          {{
            t("将更新 {changed} / {total} 个环境", {
              changed: plan.changed,
              total: rows.length,
            })
          }}
        </button>
        <AButton :disabled="saving" @click="dismiss">{{ t("取消") }}</AButton>
        <AButton
          type="primary"
          :loading="saving"
          :disabled="locked || !plan.payload"
          @click="save"
          >{{ t("保存") }}</AButton
        >
      </div>
    </template>
  </PanelDrawer>
</template>

<style scoped>
.options,
.review ol {
  border-radius: var(--co-radius-lg);
  border: 1px solid var(--co-border);
  list-style: none;
  margin: 0;
  padding: 0;
}
.rule,
.review li {
  padding: 12px 16px;
}
.rule + .rule,
.review li + li {
  border-top: 1px solid var(--co-border-secondary);
}
.field,
.delta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
.field > div:first-child {
  flex: 1 1 185px;
}
.field :deep(.ant-radio-group) {
  display: flex;
  max-width: 100%;
  flex-wrap: wrap;
}
.field :deep(.ant-radio-button-wrapper) {
  height: auto;
  text-align: center;
}
.field small,
.limit-note,
.delta,
.review h4 span {
  font-size: 12px;
  color: var(--co-secondary-text);
  font-weight: 400;
}
.field small {
  display: block;
  margin-top: 2px;
}
.threshold,
.limit-note {
  margin-top: 8px;
}
.threshold .ant-input {
  width: 130px;
}
.limit-note.invalid {
  color: var(--co-danger-text);
}
.review {
  margin-top: 20px;
}
.review h3 {
  font-size: 15px;
  margin: 0 0 10px;
  scroll-margin-top: 16px;
}
.review h4 {
  margin: 0 0 6px;
  overflow-wrap: anywhere;
}
.review .ant-pagination {
  margin-top: 12px;
}
.delta {
  padding: 2px 0;
  font-size: 13px;
}
.changes {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.changes strong {
  color: var(--co-accent-strong);
  font-weight: 500;
}
.count {
  margin-right: auto;
  padding: 0;
  border: 0;
  text-align: start;
  background: none;
  font-size: 13px;
  color: var(--co-accent-strong);
  cursor: pointer;
}
.count:disabled {
  color: var(--co-secondary-text);
  cursor: default;
}
@media (max-width: 520px) {
  .rule,
  .review li {
    padding: 10px;
  }
  .field :deep(.ant-radio-group) {
    width: 100%;
  }
  .field :deep(.ant-radio-button-wrapper) {
    flex: 1;
    padding-inline: 6px;
  }
  .count {
    flex-basis: 100%;
  }
}
</style>
