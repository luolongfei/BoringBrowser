<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref } from "vue";
import { api, type Env } from "./api";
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
  text = ref("");
let disposed = false,
  timer = 0,
  reading = false,
  heartbeat = 0;
async function action<T = unknown>(
  op: string,
  body: Record<string, unknown> = {},
) {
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
}
async function update() {
  if (disposed || reading || document.hidden) return;
  reading = true;
  try {
    if (token.value && Date.now() - heartbeat > 3000) {
      try {
        await action("heartbeat");
        heartbeat = Date.now();
      } catch (e) {
        if ((e as Error).message.includes("已过期")) forget();
        throw e;
      }
    }
    const snap = await action<{ image: string; state: string }>("snapshot");
    state.value = snap.state;
    image.value = "data:image/jpeg;base64," + snap.image;
    warning.value = "";
  } catch (e) {
    warning.value = (e as Error).message;
  } finally {
    reading = false;
  }
}
async function send(op: string, body: Record<string, unknown> = {}) {
  try {
    await action(op, body);
    warning.value = "";
    await update();
    return true;
  } catch (e) {
    warning.value = (e as Error).message;
    return false;
  }
}
async function request() {
  try {
    const data = await action<{ ticket: string }>("request");
    token.value = data.ticket;
    sessionStorage.setItem(tokenKey, token.value);
    state.value = "pause_requested";
    await update();
  } catch (e) {
    warning.value = (e as Error).message;
  }
}
async function release() {
  if (await send("release")) forget();
}
function click(ev: MouseEvent) {
  if (!token.value || state.value !== "paused") return;
  const r = (ev.target as HTMLImageElement).getBoundingClientRect();
  void send("click", {
    x: (ev.clientX - r.x) / r.width,
    y: (ev.clientY - r.y) / r.height,
  });
}
onMounted(() => {
  void update();
  timer = window.setInterval(update, 800);
});
onBeforeUnmount(() => {
  disposed = true;
  clearInterval(timer);
});
</script>
<template>
  <div class="bar">
    <p v-if="!token">只读查看 · 自动化继续运行</p>
    <p v-else-if="state === 'paused'">由你操作 · 关闭画面后进入限时重连</p>
    <p v-else>已请求接管，等待脚本确认暂停。未接入暂停检查的脚本仅可查看。</p>
    <span class="spacer" /><button title="刷新画面" @click="update">
      <PhArrowsClockwise />
    </button>
    <button v-if="!token" class="primary" @click="request">
      <PhHandPalm />申请接管
    </button>
    <button v-else class="primary" @click="release">
      <PhCursorClick />{{ state === "paused" ? "交还控制权" : "取消接管" }}
    </button>
  </div>
  <p v-if="warning" class="danger">{{ warning }}</p>
  <div class="screen">
    <img
      v-if="image"
      :src="image"
      :class="{ interactive: token && state === 'paused' }"
      alt="实时浏览器画面"
      @click="click"
    />
    <p v-else>正在获取画面…</p>
  </div>
  <form
    class="bar"
    v-if="token && state === 'paused'"
    @submit.prevent="
      send('text', { text }).then((ok) => {
        if (ok) text = '';
      })
    "
  >
    <input
      v-model="text"
      class="spacer"
      placeholder="点击画面中的输入位置，再发送文字"
      maxlength="2048"
    /><button class="soft" :disabled="!text">发送</button>
    <button
      v-for="key in ['Enter', 'Tab', 'Backspace', 'Escape']"
      :key="key"
      type="button"
      @click="send('key', { key })"
    >
      {{ key }}
    </button>
  </form>
</template>
