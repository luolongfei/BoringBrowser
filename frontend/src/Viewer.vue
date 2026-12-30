<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import {
  computed,
  onMounted,
  onBeforeUnmount,
  ref,
  shallowRef,
  watch,
} from "vue";
import { Button as AButton, Input as AInput } from "ant-design-vue";
import {
  PhArrowLineDown,
  PhArrowLineUp,
  PhArrowsClockwise,
  PhCursorClick,
  PhHandPalm,
  PhMonitor,
  PhPaperPlaneTilt,
  PhWarningCircle,
} from "@phosphor-icons/vue";
import { api, ApiError, type Env } from "./api";
import { useControlTicket, type ControlGrant } from "./controlTickets";
import { t } from "./i18n";
import { heartbeatDelay, viewerPoll } from "./viewerPoll";

const props = defineProps<{ env: Env }>();
const lease = shallowRef(useControlTicket(props.env.instance!.instanceId));
const { signal } = lease.value;
const token = computed(() => lease.value.token.value);
const seconds = computed(() => lease.value.reconnectSeconds.value);
const renewAfter = computed(() => heartbeatDelay(seconds.value));
const unavailable = ref(false),
  state = ref(""),
  image = ref(""),
  commandError = ref(""),
  heartbeatError = ref(""),
  frameError = ref(""),
  text = ref(""),
  visible = ref(false),
  verified = ref(false),
  sending = ref(false);
// Only a successful user action can resolve a failed input. A fresh screenshot
// also says nothing about whether the control lease was renewed.
const warning = computed(
  () => commandError.value || heartbeatError.value || frameError.value,
);
const controlling = computed(
  () => active() && verified.value && !!token.value && state.value === "paused",
);
const interactive = computed(() => controlling.value && !!image.value);
const canRequest = computed(
  () =>
    !sending.value &&
    !token.value &&
    state.value === "running" &&
    !lease.value.requesting.value,
);
const status = computed(() => {
  if (interactive.value)
    return seconds.value
      ? t("可滚动或用方向键 · 断线重连时限 {seconds} 秒", {
          seconds: seconds.value,
        })
      : t("可滚动或用方向键 · 关闭画面后限时重连");
  if (controlling.value) return t("正在获取画面…");
  if (token.value) return t("等待脚本确认暂停，确认前只能查看。");
  if (state.value === "paused" || state.value === "pause_requested")
    return t("实例正在接管中。");
  if (state.value === "ended" || state.value === "expiring")
    return t("任务已结束");
  return t("只读查看 · 自动化继续运行");
});
let generation = 0,
  lastFrame = 0,
  retryDelay = 0,
  releasing = false,
  input: AbortController | undefined;
function active() {
  return (
    visible.value && !document.hidden && !signal.aborted && !unavailable.value
  );
}

async function action<T = unknown>(
  op: string,
  body: Record<string, unknown> = {},
  controller = new AbortController(),
  timeout = 5000,
) {
  const abort = () => controller.abort();
  const deadline = window.setTimeout(abort, timeout);
  signal.addEventListener("abort", abort, { once: true });
  try {
    return await api<T>(
      "v1/window/" + op,
      {
        id: props.env.id,
        instanceId: props.env.instance!.instanceId,
        ticket: op === "snapshot" ? undefined : token.value || undefined,
        ...body,
      },
      controller.signal,
    );
  } finally {
    clearTimeout(deadline);
    signal.removeEventListener("abort", abort);
  }
}
function stopped(e: unknown) {
  return (
    e instanceof ApiError &&
    [
      "not_found",
      "not_running",
      "instance_changed",
      "instance_mismatch",
    ].includes(e.code)
  );
}
function failed(e: unknown, issue = commandError) {
  if (signal.aborted || unavailable.value) return;
  if (stopped(e)) {
    unavailable.value = true;
    suspend();
    lease.value.clear(token.value);
    issue = commandError;
  } else if (e instanceof ApiError && e.code === "control_expired") {
    lease.value.clear(token.value);
    issue = commandError;
  }
  issue.value =
    e instanceof ApiError && e.message && e.message !== e.code
      ? e.message
      : t("画面操作失败，请重试。");
  if (!controlling.value) state.value = "";
  cancelWheel();
}

function resetConnection() {
  retryDelay = 0;
  frameError.value = heartbeatError.value = "";
}

const renewal = viewerPoll(
  (controller) =>
    action<{ reconnectSeconds?: number; state: string }>(
      "heartbeat",
      {},
      controller,
      renewAfter.value,
    ),
  (data) => {
    heartbeatError.value = "";
    lease.value.renew(data.reconnectSeconds);
    verified.value = true;
    if (!image.value) state.value = data.state;
  },
  (error) => {
    // Release can reach the driver before its reply reaches us. Let that
    // reply decide whether handing control back succeeded.
    if (
      releasing &&
      error instanceof ApiError &&
      error.code === "control_expired"
    )
      return;
    verified.value = false;
    failed(error, heartbeatError);
  },
  () => (active() && token.value ? renewAfter.value : undefined),
);
const frames = viewerPoll(
  (controller) =>
    action<{ image: string; state: string }>("snapshot", {}, controller),
  (snap) => {
    if (token.value && ["running", "ended", "expiring"].includes(snap.state)) {
      // Automation has resumed. Keep this frame as the first read-only snapshot.
      lease.value.clear(token.value);
      frames.schedule();
    }
    lastFrame = performance.now();
    state.value = snap.state;
    image.value = "data:image/jpeg;base64," + snap.image;
    retryDelay = 0;
    frameError.value = "";
  },
  (error) => {
    image.value = "";
    retryDelay = Math.min(15000, retryDelay * 2 || 1500);
    failed(error, frameError);
  },
  () =>
    active() && !sending.value
      ? retryDelay || (token.value ? 800 : 1500)
      : undefined,
);

// A LAN service may still work while the OS reports no internet connectivity.
// Retry reads on reconnection without replaying a command or delaying a lease.
function online() {
  if (!active()) return;
  if (heartbeatError.value) renewal.schedule(0);
  if (frameError.value) frames.schedule(0);
}
function refresh() {
  if (!active() || sending.value) return;
  if (heartbeatError.value) renewal.schedule(0);
  void frames.start();
}

// A request started in a closed viewer can still grant this session a ticket.
watch(
  token,
  () => {
    renewal.stop();
    frames.stop();
    cancelInput();
    resetConnection();
    verified.value = false;
    state.value = image.value = text.value = "";
    if (token.value) void renewal.start();
    frames.schedule(0);
  },
  { flush: "sync" },
);

async function send(op: string, body: Record<string, unknown> = {}) {
  if (!active() || sending.value) return;
  if (op === "request") {
    if (!canRequest.value) return;
  } else if (op === "release" ? !token.value : !interactive.value) return;
  if (op === "text" && !body.text) return;
  const turn = generation;
  const owner = lease.value;
  const ticket = token.value;
  let command: AbortController | undefined;
  sending.value = true;
  if (op !== "wheel") cancelWheel();
  if (op === "request" || op === "release") frames.stop();
  try {
    if (op === "request") {
      const grant = await owner.request(() => action<ControlGrant>(op));
      if (!grant || grant.ticket !== owner.token.value || turn !== generation)
        return;
      verified.value = true;
      state.value = "pause_requested";
    } else if (op === "release") {
      // Keep renewing until the driver receives the release, even on slow links.
      releasing = true;
      await action(op);
      // A reopened viewer may have obtained another lease while this reply was pending.
      owner.clear(ticket);
    } else {
      frames.invalidate();
      input = command = new AbortController();
      await action(op, body, command);
      if (ticket !== token.value || turn !== generation) return;
      if (op === "text" && body.text === text.value) text.value = "";
    }
    if (turn === generation) commandError.value = "";
  } catch (e) {
    if (
      turn !== generation &&
      (stopped(e) || (e instanceof ApiError && e.code === "control_expired"))
    )
      owner.clear(ticket);
    if (turn !== generation || ticket !== token.value) return;
    failed(e);
    if (op === "release" && token.value) void renewal.start();
  } finally {
    if (owner === lease.value && command === input) {
      input = undefined;
      releasing = false;
      sending.value = false;
      // Let scrolling settle before capturing, but keep showing progress on long gestures.
      frames.schedule(
        turn !== generation
          ? 0
          : performance.now() - lastFrame >= 300
            ? 32
            : 90,
      );
    }
  }
}

function point(ev: MouseEvent) {
  const r = (ev.currentTarget as HTMLImageElement).getBoundingClientRect();
  return {
    x: (ev.clientX - r.left) / r.width,
    y: (ev.clientY - r.top) / r.height,
  };
}
function click(ev: MouseEvent) {
  if (interactive.value) void send("click", point(ev));
}
let pending:
    { x: number; y: number; deltaX: number; deltaY: number } | undefined,
  wheelTimer = 0;
function cancelWheel() {
  clearTimeout(wheelTimer);
  wheelTimer = 0;
  pending = undefined;
}
function cancelInput() {
  cancelWheel();
  if (input) {
    input.abort();
    input = undefined;
    sending.value = false;
  }
}
function flushWheel() {
  if (!interactive.value || !pending) return cancelWheel();
  if (sending.value) {
    wheelTimer = window.setTimeout(flushWheel, 50);
    return;
  }
  const motion = pending;
  cancelWheel();
  if (motion.deltaX || motion.deltaY) void send("wheel", motion);
}
function wheel(ev: WheelEvent) {
  if (!interactive.value || ev.ctrlKey || ev.metaKey) return;
  ev.preventDefault();
  const img = ev.currentTarget as HTMLImageElement;
  const mode = ev.deltaMode;
  const delta = (
    previous: number,
    value: number,
    size: number,
    displayed: number,
  ) => {
    const unit =
      mode === WheelEvent.DOM_DELTA_PAGE
        ? size
        : ((mode === WheelEvent.DOM_DELTA_LINE ? 16 : 1) * size) / displayed;
    return Math.max(-1200, Math.min(previous + value * unit, 1200));
  };
  pending = {
    ...point(ev),
    deltaX: delta(pending?.deltaX ?? 0, ev.deltaX, img.naturalWidth, img.width),
    deltaY: delta(
      pending?.deltaY ?? 0,
      ev.deltaY,
      img.naturalHeight,
      img.height,
    ),
  };
  if (!wheelTimer) wheelTimer = window.setTimeout(flushWheel, 50);
}
function keydown(ev: KeyboardEvent) {
  if (
    !interactive.value ||
    ev.ctrlKey ||
    ev.altKey ||
    ev.metaKey ||
    ev.shiftKey
  )
    return;
  if (
    ![
      "PageUp",
      "PageDown",
      "ArrowUp",
      "ArrowDown",
      "ArrowLeft",
      "ArrowRight",
      "Home",
      "End",
      "Enter",
      "Backspace",
    ].includes(ev.key)
  )
    return;
  ev.preventDefault();
  void send("key", { key: ev.key });
}
function suspend() {
  generation++;
  visible.value = false;
  renewal.stop();
  frames.stop();
  cancelInput();
  resetConnection();
  state.value = image.value = "";
  verified.value = false;
}
function visibilityChanged() {
  if (unavailable.value || signal.aborted || visible.value === !document.hidden)
    return;
  if (document.hidden) suspend();
  else {
    visible.value = true;
    if (token.value) void renewal.start();
    void frames.start();
  }
}
watch(
  [() => props.env.id, () => props.env.instance?.instanceId],
  ([, instanceId]) => {
    suspend();
    sending.value = releasing = false;
    unavailable.value = !instanceId;
    commandError.value = instanceId ? "" : t("实例已停止。");
    text.value = "";
    if (!instanceId) return;
    lease.value = useControlTicket(instanceId);
    visibilityChanged();
  },
  { flush: "sync" },
);
onMounted(() => {
  window.addEventListener("online", online);
  document.addEventListener("visibilitychange", visibilityChanged);
  visibilityChanged();
});
onBeforeUnmount(() => {
  window.removeEventListener("online", online);
  document.removeEventListener("visibilitychange", visibilityChanged);
  suspend();
});
</script>

<template>
  <section class="co-viewer">
    <div v-if="!unavailable" class="viewer-bar">
      <p class="viewer-status" role="status">
        <span
          class="co-status-dot"
          :class="
            interactive
              ? 'co-status-dot--success'
              : token
                ? 'co-status-dot--warning'
                : 'co-status-dot--accent'
          "
          aria-hidden="true"
        />
        {{ status }}
      </p>
      <div class="viewer-actions">
        <AButton
          :title="t('刷新画面')"
          :aria-label="t('刷新画面')"
          :disabled="sending"
          @click="refresh"
        >
          <template #icon
            ><PhArrowsClockwise :size="17" aria-hidden="true"
          /></template>
          <span v-if="frameError || heartbeatError">{{ t("刷新画面") }}</span>
        </AButton>
        <AButton
          v-if="!token"
          type="primary"
          :disabled="!canRequest"
          @click="send('request')"
        >
          <template #icon
            ><PhHandPalm :size="17" aria-hidden="true"
          /></template>
          {{ t("申请接管") }}
        </AButton>
        <AButton
          v-else
          type="primary"
          :disabled="sending"
          @click="send('release')"
        >
          <template #icon
            ><PhCursorClick :size="17" aria-hidden="true"
          /></template>
          {{ controlling ? t("交还控制权") : t("取消接管") }}
        </AButton>
      </div>
    </div>

    <p v-if="warning" class="viewer-error" role="alert">
      <PhWarningCircle :size="17" aria-hidden="true" />{{ warning }}
    </p>
    <div v-if="!unavailable" class="screen" data-co-no-drawer-swipe="true">
      <img
        v-if="image"
        :src="image"
        :class="{ interactive }"
        :tabindex="interactive ? 0 : undefined"
        :alt="t('实时浏览器画面')"
        draggable="false"
        @click="click"
        @wheel="wheel"
        @keydown="keydown"
      />
      <p v-else class="viewer-loading">
        <PhMonitor :size="22" aria-hidden="true" />
        {{ t("正在获取画面…") }}
      </p>
    </div>

    <form
      v-if="interactive"
      class="viewer-controls"
      @submit.prevent="send('text', { text })"
    >
      <div class="viewer-paging">
        <AButton
          html-type="button"
          :disabled="sending"
          @click="send('key', { key: 'PageUp' })"
        >
          <template #icon
            ><PhArrowLineUp :size="16" aria-hidden="true"
          /></template>
          {{ t("向上翻页") }}
        </AButton>
        <AButton
          html-type="button"
          :disabled="sending"
          @click="send('key', { key: 'PageDown' })"
        >
          <template #icon
            ><PhArrowLineDown :size="16" aria-hidden="true"
          /></template>
          {{ t("向下翻页") }}
        </AButton>
      </div>
      <div class="viewer-entry">
        <AInput
          v-model:value="text"
          :aria-label="t('发送到浏览器的文字')"
          :placeholder="t('点击输入位置，再发送文字')"
          :maxlength="2048"
          autocomplete="off"
          :spellcheck="false"
        />
        <AButton type="primary" html-type="submit" :disabled="!text || sending">
          <template #icon
            ><PhPaperPlaneTilt :size="16" aria-hidden="true"
          /></template>
          {{ t("发送") }}
        </AButton>
      </div>
      <div class="viewer-keys">
        <AButton
          v-for="key in ['Enter', 'Tab', 'Backspace', 'Escape']"
          :key="key"
          html-type="button"
          :disabled="sending"
          @click="send('key', { key })"
          >{{ key }}</AButton
        >
      </div>
    </form>
  </section>
</template>

<style scoped>
.co-viewer {
  container: viewer / inline-size;
  display: grid;
  min-width: 0;
  grid-template-columns: minmax(0, 1fr);
  gap: 14px;
}
.viewer-bar,
.viewer-actions,
.viewer-controls,
.viewer-paging,
.viewer-entry,
.viewer-keys,
.viewer-status,
.viewer-error,
.viewer-loading {
  display: flex;
  align-items: center;
  gap: 8px;
}
.viewer-bar,
.viewer-controls {
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 12px;
}
.viewer-actions {
  margin-inline-start: auto;
  flex-wrap: wrap;
  justify-content: center;
}
.co-viewer p {
  margin: 0;
  font-size: 13px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.viewer-status {
  gap: 10px;
  padding-inline-start: 3px;
  color: var(--co-secondary-text);
}
.viewer-error {
  padding: 9px 12px;
  border: 1px solid var(--co-danger-border);
  border-radius: var(--co-radius, 12px);
  background: var(--co-danger-bg);
  color: var(--co-danger-text);
}
.viewer-error svg {
  flex: none;
}
.screen {
  display: grid;
  place-items: center;
  grid-template-columns: minmax(0, 1fr);
  overflow: hidden;
  margin: 0;
  border: 1px solid var(--co-border);
  border-radius: var(--co-radius, 12px);
  background: var(--co-track);
}
.viewer-loading {
  justify-content: center;
  min-height: min(40dvh, 320px);
  color: var(--co-muted);
}
.screen img {
  display: block;
  width: auto;
  height: auto;
  max-width: 100%;
  max-height: min(60dvh, max(180px, 100dvh - 270px));
  user-select: none;
}
.interactive {
  cursor: crosshair;
  touch-action: manipulation;
}
.interactive:focus-visible {
  outline: 2px solid var(--co-focus);
  outline-offset: -2px;
}
.viewer-entry {
  flex: 1 1 280px;
  min-width: 0;
}
.viewer-entry .ant-input {
  min-width: 0;
}
.viewer-keys,
.viewer-paging {
  gap: 6px;
}
.co-viewer .viewer-controls :is(.viewer-keys, .viewer-paging) .ant-btn {
  padding-inline: 10px;
}
@container viewer (max-width: 880px) {
  .viewer-entry {
    order: -1;
    flex-basis: 100%;
  }
}
@container viewer (max-width: 600px) {
  .viewer-status,
  .viewer-paging,
  .viewer-keys {
    width: 100%;
  }
  .viewer-status {
    justify-content: center;
  }
  .viewer-actions {
    margin-inline: auto;
  }
  .co-viewer .viewer-controls :is(.viewer-keys, .viewer-paging) .ant-btn {
    flex: 1 0 auto;
    min-width: 0;
    padding-inline: 4px;
    font-size: 12px;
  }
  .viewer-controls {
    gap: 8px;
  }
  .co-viewer .viewer-actions .ant-btn.ant-btn-primary,
  .co-viewer .viewer-entry .ant-btn.ant-btn-primary {
    padding-inline: 10px;
  }
  .co-viewer .ant-btn {
    min-height: 36px;
  }
  .viewer-entry .ant-input {
    min-height: 36px;
    font-size: 16px;
  }
}
</style>
