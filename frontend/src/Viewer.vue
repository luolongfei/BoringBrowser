<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref } from "vue";
import { api, ApiError, type Env } from "./api";
import {
  PhCursorClick,
  PhHandPalm,
  PhArrowsClockwise,
} from "@phosphor-icons/vue";

const props = defineProps<{ env: Env }>();
const id = props.env.id,
  instanceId = props.env.instance!.instanceId;
const tokenKey = "bb.control." + instanceId;
const token = ref(sessionStorage.getItem(tokenKey) ?? ""),
  state = ref(""),
  image = ref(""),
  warning = ref(""),
  text = ref(""),
  visible = ref(!document.hidden),
  sending = ref(false);
const interactive = computed(
  () => visible.value && !!token.value && state.value === "paused",
);
let generation = 0,
  timer = 0,
  lastFrame = 0,
  heartbeat = 0,
  reading: Promise<void> | undefined;

function action<T = unknown>(op: string, body: Record<string, unknown> = {}) {
  return api<T>("v1/window/" + op, {
    id,
    instanceId,
    ticket: token.value,
    ...body,
  });
}
function forget() {
  sessionStorage.removeItem(tokenKey);
  token.value = "";
  cancelWheel();
}
function failed(e: unknown) {
  if (e instanceof ApiError && e.code === "control_expired") forget();
  warning.value = (e as Error).message;
  state.value = "";
  heartbeat = 0;
  cancelWheel();
}

function schedule(delay: number) {
  clearTimeout(timer);
  if (visible.value) timer = window.setTimeout(update, delay);
}
async function snapshot(turn: number) {
  try {
    if (token.value && Date.now() - heartbeat > 3000) {
      await action("heartbeat");
      if (turn !== generation) return;
      heartbeat = Date.now();
    }
    const snap = await action<{ image: string; state: string }>("snapshot");
    if (turn !== generation) return;
    state.value = snap.state;
    image.value = "data:image/jpeg;base64," + snap.image;
    warning.value = "";
  } catch (e) {
    if (turn === generation) failed(e);
  }
}
async function update() {
  if (!visible.value || reading || sending.value) return;
  const turn = generation;
  reading = snapshot(turn);
  await reading;
  reading = undefined;
  lastFrame = performance.now();
  schedule(turn !== generation ? 0 : token.value ? 800 : 1500);
}
async function send(op: string, body: Record<string, unknown> = {}) {
  if (!visible.value || sending.value) return;
  const turn = generation;
  sending.value = true;
  if (op !== "wheel") cancelWheel();
  try {
    await reading;
    if (turn !== generation) return;
    if (op === "request") {
      const data = await action<{ ticket: string }>(op);
      token.value = data.ticket;
      sessionStorage.setItem(tokenKey, token.value);
      state.value = "pause_requested";
    } else if (op === "release") {
      await action(op);
      forget();
    } else {
      if (!interactive.value) return;
      await action(op, body);
      if (op === "text" && body.text === text.value) text.value = "";
    }
    warning.value = "";
  } catch (e) {
    failed(e);
  } finally {
    sending.value = false;
    // Let scrolling settle before capturing, but keep showing progress on long gestures.
    if (turn !== generation) void update();
    else schedule(performance.now() - lastFrame >= 300 ? 32 : 90);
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
  clearTimeout(timer);
  cancelWheel();
  state.value = image.value = "";
  heartbeat = 0;
}
function visibilityChanged() {
  if (document.hidden) suspend();
  else {
    visible.value = true;
    void update();
  }
}
onMounted(() => {
  document.addEventListener("visibilitychange", visibilityChanged);
  void update();
});
onBeforeUnmount(() => {
  document.removeEventListener("visibilitychange", visibilityChanged);
  suspend();
});
</script>
<template>
  <div class="bar">
    <p role="status" v-if="!token">只读查看 · 自动化继续运行</p>
    <p role="status" v-else-if="interactive">
      可滚动或用方向键 · 关闭画面后限时重连
    </p>
    <p role="status" v-else>等待脚本确认暂停，确认前只能查看。</p>
    <span class="spacer" />
    <button
      title="刷新画面"
      aria-label="刷新画面"
      :disabled="sending"
      @click="update"
    >
      <PhArrowsClockwise />
    </button>
    <button
      v-if="!token"
      class="primary"
      :disabled="sending"
      @click="send('request')"
    >
      <PhHandPalm />申请接管
    </button>
    <button v-else class="primary" :disabled="sending" @click="send('release')">
      <PhCursorClick />{{ interactive ? "交还控制权" : "取消接管" }}
    </button>
  </div>
  <p v-if="warning" class="danger" role="alert">{{ warning }}</p>
  <div class="screen">
    <img
      v-if="image"
      :src="image"
      :class="{ interactive }"
      :tabindex="interactive ? 0 : undefined"
      alt="实时浏览器画面"
      @click="click"
      @wheel="wheel"
      @keydown="keydown"
    />
    <p v-else>正在获取画面…</p>
  </div>
  <form class="bar" v-if="interactive" @submit.prevent="send('text', { text })">
    <button
      type="button"
      :disabled="sending"
      @click="send('key', { key: 'PageUp' })"
    >
      向上翻页
    </button>
    <button
      type="button"
      :disabled="sending"
      @click="send('key', { key: 'PageDown' })"
    >
      向下翻页
    </button>
    <input
      v-model="text"
      class="spacer"
      aria-label="发送到浏览器的文字"
      placeholder="点击输入位置，再发送文字"
      maxlength="2048"
    /><button class="soft" :disabled="!text || sending">发送</button>
    <button
      v-for="key in ['Enter', 'Tab', 'Backspace', 'Escape']"
      :key="key"
      type="button"
      :disabled="sending"
      @click="send('key', { key })"
    >
      {{ key }}
    </button>
  </form>
</template>
<style scoped>
@media (max-width: 780px) {
  form.bar input {
    flex-basis: calc(100% - 72px);
  }
}
</style>
