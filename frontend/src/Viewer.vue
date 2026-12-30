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
  PhCaretLeft,
  PhCaretRight,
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
  commandError = ref(""),
  heartbeatError = ref(""),
  frameError = ref(""),
  text = ref(""),
  visible = ref(false),
  verified = ref(false),
  sending = ref(false);
// Ownership describes a particular snapshot. Only the lease can authorize input.
const currentFrame = shallowRef<{
  src: string;
  operatorOnly: boolean;
  ready: boolean;
}>();
const frameImage = shallowRef<HTMLImageElement>();
const image = computed(() => currentFrame.value?.src ?? "");
// Compare against the displayed frame only. Never keep a second JPEG for polling.
const quietAfter = 3;
let stillFrames = 0;
let offline = window.navigator?.onLine === false;
function clearFrame() {
  stillFrames = 0;
  currentFrame.value = undefined;
}
interface ViewerTab {
  id: string;
  position: number;
  count: number;
  previous: string | null;
  next: string | null;
}
const tab = shallowRef<ViewerTab>();
const missingTab = ref(false);
let targetTab: string | undefined;
const viewer = ref<HTMLElement>();
const tabStatus = ref<HTMLElement>();
let returnDirection: "previous" | "next" | undefined;

// Switching temporarily unmounts the navigation buttons and the input surface.
function parkTabFocus() {
  const focused = document.activeElement;
  if (
    !focused ||
    !viewer.value?.contains(focused) ||
    !focused.closest("[data-tab-focus], .screen, .viewer-controls")
  )
    return;
  returnDirection =
    focused.getAttribute("data-tab-focus") === "previous" ? "previous" : "next";
  tabStatus.value?.focus({ preventScroll: true });
}
watch(
  [tab, missingTab, frameError, sending],
  () => {
    if (
      !returnDirection ||
      sending.value ||
      (!tab.value && !missingTab.value && !frameError.value)
    )
      return;
    const direction = returnDirection;
    returnDirection = undefined;
    // A slow frame must never take focus back from another control.
    if (
      !active() ||
      !tabStatus.value ||
      document.activeElement !== tabStatus.value
    )
      return;
    const find = (selector: string) =>
      viewer.value?.querySelector<HTMLButtonElement>(selector);
    (
      find(`[data-tab-focus="${direction}"]:enabled`) ??
      find("[data-tab-focus]:enabled")
    )?.focus();
  },
  { flush: "post" },
);

function loseTab() {
  // A replacement at the same position is a different input target.
  parkTabFocus();
  frames.stop();
  cancelWheel();
  clearFrame();
  text.value = frameError.value = "";
  tab.value = undefined;
  missingTab.value = true;
}
function switchTab(id: string | null) {
  if (!active() || sending.value) return;
  if (
    id === null
      ? !missingTab.value
      : !id || ![tab.value?.previous, tab.value?.next].includes(id)
  )
    return;
  parkTabFocus();
  frames.stop();
  cancelWheel();
  clearFrame();
  text.value = frameError.value = "";
  tab.value = undefined;
  missingTab.value = false;
  targetTab = id ?? undefined;
  lastFrame = retryDelay = 0;
  void frames.start();
}

// Only a successful user action can resolve a failed input. A fresh screenshot
// also says nothing about whether the control lease was renewed.
const warning = computed(
  () => commandError.value || heartbeatError.value || frameError.value,
);
const controlling = computed(
  () => active() && verified.value && !!token.value && state.value === "paused",
);
const interactive = computed(
  () => controlling.value && !!currentFrame.value?.ready,
);
const canRequest = computed(
  () =>
    active() &&
    !!currentFrame.value?.ready &&
    !sending.value &&
    !token.value &&
    !missingTab.value &&
    state.value === "running" &&
    !lease.value.requesting.value,
);
const status = computed(() => {
  if (missingTab.value) return t("原标签页已关闭。");
  if (interactive.value)
    return seconds.value
      ? t("可滚动或用方向键 · 断线重连时限 {seconds} 秒", {
          seconds: seconds.value,
        })
      : t("可滚动或用方向键 · 关闭画面后限时重连");
  if (controlling.value) return t("正在获取画面…");
  if (token.value || lease.value.requesting.value) {
    if (verified.value && currentFrame.value?.operatorOnly === false)
      return t("等待脚本确认暂停，确认前只能查看。");
    return t("正在确认接管，确认前只能查看。");
  }
  if (!currentFrame.value?.ready || !state.value) return t("正在获取画面…");
  if (state.value === "paused" || state.value === "pause_requested")
    return t("实例正在接管中。");
  if (state.value === "ended" || state.value === "expiring")
    return t("任务已结束");
  return currentFrame.value.operatorOnly
    ? t("只读查看 · 申请接管后可操作")
    : t("只读查看 · 自动化继续运行");
});
let generation = 0,
  lastFrame = 0,
  retryDelay = 0,
  releasing = false,
  input: AbortController | undefined;
// Per-ticket history survives suspension for feedback only. Input still
// needs a fresh heartbeat and frame after the viewer becomes visible.
let lastLeaseState: "pause_requested" | "paused" | undefined;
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
  if (e instanceof ApiError && e.code === "tab_missing") return loseTab();
  if (stopped(e)) {
    unavailable.value = true;
    suspend();
    lease.value.clear(token.value);
    issue = commandError;
  } else if (e instanceof ApiError && e.code === "control_expired") {
    const waiting = lastLeaseState === "pause_requested";
    lease.value.clear(token.value);
    if (releasing || waiting) return;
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
    if (data.state !== "paused" && data.state !== "pause_requested")
      throw new Error();
    heartbeatError.value = "";
    lease.value.renew(data.reconnectSeconds);
    verified.value = true;
    if (!releasing) lastLeaseState = data.state;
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
    action<{
      image: string;
      state: string;
      tab?: ViewerTab;
      pendingControl?: boolean;
      operatorOnly?: boolean;
    }>(
      "snapshot",
      { tabs: true, ...(targetTab ? { tabId: targetTab } : {}) },
      controller,
    ),
  (snap) => {
    const selected = snap.tab;
    if (
      (targetTab && selected?.id !== targetTab) ||
      (selected !== undefined &&
        (!selected ||
          typeof selected.id !== "string" ||
          !selected.id ||
          !Number.isSafeInteger(selected.position) ||
          !Number.isSafeInteger(selected.count) ||
          selected.position < 1 ||
          selected.position > selected.count))
    )
      return loseTab();
    if (typeof snap.image !== "string" || !snap.image) throw new Error();
    const src = "data:image/jpeg;base64," + snap.image;
    const phase = snap.pendingControl ? "pause_requested" : snap.state;
    const preview =
      snap.operatorOnly === true &&
      phase === "running" &&
      active() &&
      !offline &&
      !token.value &&
      !lease.value.requesting.value &&
      !sending.value &&
      !warning.value;
    const prior = tab.value;
    const unchanged =
      preview &&
      selected &&
      prior?.id === selected.id &&
      prior.count === selected.count &&
      prior.position === selected.position &&
      prior.previous === selected.previous &&
      prior.next === selected.next &&
      currentFrame.value?.operatorOnly &&
      currentFrame.value.ready &&
      image.value === src;
    if (!preview || !selected) stillFrames = 0;
    else stillFrames = unchanged ? Math.min(quietAfter, stillFrames + 1) : 1;
    // Preserve the decoded page and its input focus during regular refreshes.
    // Identical pixels do not trigger another native load event.
    const ready =
      !!currentFrame.value?.ready &&
      (state.value === phase || image.value === src);
    tab.value = selected;
    targetTab = selected?.id;
    if (token.value && !releasing) {
      if (phase === "paused" && verified.value) lastLeaseState = "paused";
      else if (phase === "pause_requested") lastLeaseState ??= phase;
    }
    if (
      token.value &&
      !snap.pendingControl &&
      ["running", "ended", "expiring"].includes(snap.state)
    ) {
      // Clearing the ticket also cancels a pending heartbeat. A resumed
      // page can therefore be the first evidence that control expired.
      if (lastLeaseState === "paused" && !releasing && snap.state === "running")
        commandError.value = new ApiError("control_expired").message;
      lease.value.clear(token.value);
      frames.schedule();
    }
    lastFrame = performance.now();
    state.value = phase;
    if (!unchanged)
      currentFrame.value = {
        src,
        operatorOnly: snap.operatorOnly === true,
        ready,
      };
  },
  frameFailed,
  () =>
    active() && !sending.value && !missingTab.value
      ? retryDelay ||
        (token.value ? 800 : stillFrames >= quietAfter ? 3000 : 1500)
      : undefined,
);

function frameFailed(error: unknown) {
  clearFrame();
  retryDelay = Math.min(15000, retryDelay * 2 || 1500);
  failed(error, frameError);
}

function resumePreview() {
  const wasQuiet = stillFrames >= quietAfter;
  stillFrames = 0;
  if (wasQuiet) frames.schedule(offline ? undefined : 0);
}
function wentOffline() {
  offline = true;
  resumePreview();
  cancelWheel();
}
function imageResult(event: Event) {
  const node = frameImage.value;
  const frame = currentFrame.value;
  if (event.type === "load" && frame?.ready) return;
  if (
    !node ||
    !frame ||
    node !== event.currentTarget ||
    !node.complete ||
    node.src !== frame.src
  )
    return;
  // The same <img> can already be showing a newer frame when an error arrives.
  if (event.type === "error") {
    if (node.naturalWidth) return;
    frameFailed(new Error());
    frames.schedule();
  } else if (node.naturalWidth) {
    currentFrame.value = { ...frame, ready: true };
    frameError.value = "";
    if (retryDelay) {
      retryDelay = 0;
      frames.schedule();
    }
  }
}

// A LAN service may still work while the OS reports no internet connectivity.
// Retry reads on reconnection without replaying a command or delaying a lease.
function online() {
  offline = false;
  resumePreview();
  if (!active()) return;
  if (heartbeatError.value) renewal.schedule(0);
  if (frameError.value) frames.schedule(0);
}
function refresh() {
  if (!active() || sending.value) return;
  stillFrames = 0;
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
    lastLeaseState =
      token.value && lease.value.requesting.value
        ? "pause_requested"
        : undefined;
    verified.value = false;
    clearFrame();
    state.value = text.value = "";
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
  stillFrames = 0;
  const turn = generation;
  const owner = lease.value;
  const ticket = token.value;
  let command: AbortController | undefined;
  sending.value = true;
  if (op !== "wheel") cancelWheel();
  if (op === "request" || op === "release") frames.stop();
  try {
    if (op === "request") {
      const grant = await owner.request(() =>
        action<ControlGrant>(op, { deferUntilHeartbeat: true }),
      );
      if (!grant || grant.ticket !== owner.token.value || turn !== generation)
        return;
      if (!verified.value) state.value = "pause_requested";
    } else if (op === "release") {
      // Keep renewing until the driver receives the release, even on slow links.
      releasing = true;
      lastLeaseState = undefined;
      await action(op);
      // A reopened viewer may have obtained another lease while this reply was pending.
      owner.clear(ticket);
    } else {
      frames.invalidate();
      input = command = new AbortController();
      await action(
        op,
        { ...body, ...(tab.value ? { tabId: tab.value.id } : {}) },
        command,
      );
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
  if (!interactive.value || ev.defaultPrevented) return;
  // Only a complete stationary touch can authorize its native compatibility
  // click. A cancelled drag stays blocked until the next real pointerdown.
  if (touchPointer || ("pointerType" in ev && ev.pointerType === "touch")) {
    const tap = allowedTap;
    allowedTap = undefined;
    if (
      !tap ||
      !matchesTouch(tap, ev) ||
      performance.now() > tap.expires ||
      Math.hypot(ev.clientX - tap.x, ev.clientY - tap.y) > touchSlop
    )
      return;
    void send("click", tap.point);
  } else void send("click", point(ev));
}
let pending:
    | { x: number; y: number; deltaX: number; deltaY: number; tabId?: string }
    | undefined,
  wheelTimer = 0;
function clearWheel() {
  clearTimeout(wheelTimer);
  wheelTimer = 0;
  pending = undefined;
}
function cancelWheel() {
  clearWheel();
  endGesture();
  allowedTap = undefined;
}
watch(
  interactive,
  (enabled) => {
    if (!enabled) cancelWheel();
  },
  { flush: "sync" },
);
function cancelInput() {
  cancelWheel();
  if (input) {
    input.abort();
    input = undefined;
    sending.value = false;
  }
}
function flushWheel() {
  if (
    !interactive.value ||
    !pending ||
    pending.tabId !== tab.value?.id ||
    releasing
  )
    return cancelWheel();
  if (sending.value) {
    wheelTimer = window.setTimeout(flushWheel, 50);
    return;
  }
  const motion = pending;
  clearWheel();
  if (motion.deltaX || motion.deltaY) void send("wheel", motion);
}
function queueWheel(at: { x: number; y: number }, dx: number, dy: number) {
  if (pending && pending.tabId !== tab.value?.id) clearWheel();
  const delta = (a: number, b: number) =>
    Math.max(-1200, Math.min(a + b, 1200));
  pending = {
    ...at,
    tabId: tab.value?.id,
    deltaX: delta(pending?.deltaX ?? 0, dx),
    deltaY: delta(pending?.deltaY ?? 0, dy),
  };
  if (!wheelTimer) wheelTimer = window.setTimeout(flushWheel, 50);
}
function wheel(ev: WheelEvent) {
  if (!interactive.value || releasing || ev.ctrlKey || ev.metaKey) return;
  ev.preventDefault();
  const img = ev.currentTarget as HTMLImageElement;
  const mode = ev.deltaMode;
  const unit = (size: number, displayed: number) =>
    mode === WheelEvent.DOM_DELTA_PAGE
      ? size
      : ((mode === WheelEvent.DOM_DELTA_LINE ? 16 : 1) * size) / displayed;
  queueWheel(
    point(ev),
    ev.deltaX * unit(img.naturalWidth, img.width),
    ev.deltaY * unit(img.naturalHeight, img.height),
  );
}

const touchSlop = 8;
const zoomed = ref((window.visualViewport?.scale ?? 1) > 1);
function viewportChanged() {
  zoomed.value = (window.visualViewport?.scale ?? 1) > 1;
  cancelWheel();
}
type Contact = {
  id: number;
  element: HTMLImageElement;
  tabId?: string;
  x: number;
  y: number;
  point: { x: number; y: number };
};
let touchPointer = false;
let swipe:
  (Contact & { lastY: number; scale: number; scrolling: boolean }) | undefined;
let allowedTap: (Contact & { expires: number }) | undefined;
function matchesTouch(touch: Contact, ev: MouseEvent) {
  return (
    interactive.value &&
    !releasing &&
    !ev.defaultPrevented &&
    touch.element === ev.currentTarget &&
    touch.tabId === tab.value?.id &&
    (!("pointerType" in ev) ||
      ev.pointerType !== "touch" ||
      (ev as PointerEvent).pointerId === touch.id)
  );
}
function moreTouches(ev: PointerEvent) {
  if (ev.pointerType === "touch" && ev.pointerId !== swipe?.id) cancelWheel();
}
function endGesture() {
  if (!swipe) return;
  document.removeEventListener("pointerdown", moreTouches, { capture: true });
  swipe = undefined;
}
function startTouch(ev: PointerEvent) {
  touchPointer = ev.pointerType === "touch";
  allowedTap = undefined;
  if (!touchPointer) {
    if (swipe) cancelWheel();
    return;
  }
  if (
    !ev.isPrimary ||
    ev.button !== 0 ||
    !interactive.value ||
    sending.value ||
    ev.defaultPrevented
  )
    return cancelWheel();
  const element = ev.currentTarget as HTMLImageElement;
  const area = element.getBoundingClientRect();
  if (!area.height || !area.width || !element.naturalHeight) return;
  swipe = {
    id: ev.pointerId,
    element,
    tabId: tab.value?.id,
    x: ev.clientX,
    y: ev.clientY,
    lastY: ev.clientY,
    point: point(ev),
    scale: element.naturalHeight / area.height,
    scrolling: false,
  };
  // A second finger can land outside the screen. Never capture it or block zoom.
  document.addEventListener("pointerdown", moreTouches, {
    capture: true,
    passive: true,
  });
}
function moveTouch(ev: PointerEvent) {
  const s = swipe;
  if (!s || ev.pointerType !== "touch") return;
  if (!ev.isPrimary || !matchesTouch(s, ev)) return cancelWheel();
  if (!s.scrolling) {
    const dx = Math.abs(ev.clientX - s.x),
      dy = Math.abs(ev.clientY - s.y);
    if (Math.hypot(dx, dy) < touchSlop) return;
    if (dy <= dx || zoomed.value || !s.tabId) return cancelWheel();
    s.scrolling = true;
  }
  // Scroll the element under the original contact even if the finger moves outside it.
  const delta = (s.lastY - ev.clientY) * s.scale;
  s.lastY = ev.clientY;
  if (delta) queueWheel(s.point, 0, delta);
}
function finishTouch(ev: PointerEvent) {
  if (ev.pointerType !== "touch") return;
  moveTouch(ev);
  const s = swipe;
  if (!s) return;
  endGesture();
  if (!s.scrolling) allowedTap = { ...s, expires: performance.now() + 700 };
}
function lostTouch(ev: PointerEvent) {
  if (swipe?.id === ev.pointerId) cancelWheel();
}
function keydown(ev: KeyboardEvent) {
  if (
    !interactive.value ||
    ev.defaultPrevented ||
    ev.isComposing ||
    ev.keyCode === 229 ||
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
  returnDirection = undefined;
  visible.value = false;
  renewal.stop();
  frames.stop();
  cancelInput();
  resetConnection();
  clearFrame();
  state.value = "";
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
    targetTab = undefined;
    missingTab.value = false;
    tab.value = undefined;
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
  window.addEventListener("offline", wentOffline);
  window.addEventListener("blur", cancelWheel);
  window.visualViewport?.addEventListener("resize", viewportChanged);
  document.addEventListener("visibilitychange", visibilityChanged);
  visibilityChanged();
});
onBeforeUnmount(() => {
  window.removeEventListener("online", online);
  window.removeEventListener("offline", wentOffline);
  window.removeEventListener("blur", cancelWheel);
  window.visualViewport?.removeEventListener("resize", viewportChanged);
  document.removeEventListener("visibilitychange", visibilityChanged);
  suspend();
});
</script>

<template>
  <section ref="viewer" class="co-viewer">
    <div v-if="!unavailable" class="viewer-bar">
      <p ref="tabStatus" class="viewer-status" role="status" tabindex="-1">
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
        <div v-if="tab && tab.count > 1" class="viewer-tabs">
          <AButton
            type="text"
            :disabled="sending || !tab.previous"
            data-tab-focus="previous"
            :title="t('上一标签页')"
            :aria-label="t('上一标签页')"
            @click="switchTab(tab.previous)"
          >
            <template #icon
              ><PhCaretLeft :size="16" aria-hidden="true"
            /></template>
          </AButton>
          <span aria-live="polite">{{
            t("标签页 {i} / {n}", { i: tab.position, n: tab.count })
          }}</span>
          <AButton
            type="text"
            :disabled="sending || !tab.next"
            data-tab-focus="next"
            :title="t('下一标签页')"
            :aria-label="t('下一标签页')"
            @click="switchTab(tab.next)"
          >
            <template #icon
              ><PhCaretRight :size="16" aria-hidden="true"
            /></template>
          </AButton>
        </div>
        <AButton
          v-if="!missingTab"
          data-tab-focus="refresh"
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
    <div
      v-if="!unavailable"
      class="screen"
      data-co-no-drawer-swipe="true"
      @pointerdown.capture.passive="resumePreview"
      @wheel.capture.passive="resumePreview"
      @keydown.capture="resumePreview"
    >
      <img
        v-if="image"
        ref="frameImage"
        :key="tab?.id"
        :src="image"
        :class="{ interactive, swipe: interactive && !!tab && !zoomed }"
        :tabindex="interactive ? 0 : undefined"
        :alt="t('实时浏览器画面')"
        draggable="false"
        @load="imageResult"
        @error="imageResult"
        @click="click"
        @wheel="wheel"
        @pointerdown="startTouch"
        @pointermove="moveTouch"
        @pointerup="finishTouch"
        @pointercancel="cancelWheel"
        @lostpointercapture="lostTouch"
        @contextmenu="cancelWheel"
        @keydown="keydown"
      />
      <div v-else-if="missingTab" class="viewer-loading">
        <AButton
          data-tab-focus="recover"
          @click="switchTab(null)"
          :disabled="sending"
          >{{ t("查看首个可用标签页") }}</AButton
        >
      </div>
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
.viewer-tabs {
  display: flex;
  align-items: center;
  border-radius: var(--co-radius);
  background: var(--co-track);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  gap: 4px;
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
.interactive.swipe {
  touch-action: pan-x pinch-zoom;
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
