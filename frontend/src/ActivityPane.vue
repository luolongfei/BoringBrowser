<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, watch } from "vue";
import { Button as AButton } from "ant-design-vue";
import { attachDrawerSwipe } from "./drawerSwipe";
import { registerOverlayBack } from "./overlayHistory";
import { PhX, PhTrash, PhTerminalWindow } from "@phosphor-icons/vue";
import { activity } from "./activity";
import { locale, t } from "./i18n";
const props = defineProps<{ covered: boolean }>();
const emit = defineEmits<{ close: [] }>();
const widthKey = "boringbrowser.logsWidth";
function savedWidth() {
  try {
    const value = Number(localStorage.getItem(widthKey));
    if (value >= 320 && value <= 640) return Math.round(value);
  } catch {
    /* In-memory preferences only. */
  }
  return 420;
}
const width = ref(savedWidth()),
  panel = ref<HTMLDialogElement>();
const compact = matchMedia("(max-width: 768px)");
const list = ref<HTMLOListElement>(),
  follow = ref(true);
const chronological = computed(() => activity.value.slice().reverse());
let stopSwipe: (() => void) | undefined;
let stopBack: (() => void) | undefined;

function atEnd() {
  const el = list.value;
  return !el || el.scrollHeight - el.scrollTop - el.clientHeight <= 8;
}
function latest() {
  follow.value = true;
  if (list.value) list.value.scrollTop = list.value.scrollHeight;
}
watch(
  activity,
  () => {
    if (follow.value || !activity.value.length) latest();
  },
  { flush: "post" },
);
const formatter = computed(
  () =>
    new Intl.DateTimeFormat(locale.value, {
      hourCycle: "h23",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    }),
);
function display() {
  if (!panel.value) return;
  stopSwipe?.();
  stopBack?.();
  panel.value.close();
  if (compact.matches) {
    // A narrow viewport cannot promote the background log over an active form.
    if (props.covered) return emit("close");
    panel.value.showModal();
    stopBack = registerOverlayBack(() => emit("close"));
    stopSwipe = attachDrawerSwipe({
      getDrawerElement: () => panel.value ?? null,
      getMaskElement: () => null,
      isOpen: () => !!panel.value?.open,
      onClose: () => emit("close"),
    });
  } else panel.value.show();
  if (follow.value) latest();
}
function resize(value: number) {
  width.value = Math.round(Math.min(640, Math.max(320, value)));
}
function drag(event: PointerEvent) {
  const handle = event.currentTarget as HTMLElement;
  if (handle.hasPointerCapture(event.pointerId))
    resize(innerWidth - event.clientX);
}
onMounted(() => {
  display();
  compact.addEventListener("change", display);
});
onBeforeUnmount(() => {
  stopSwipe?.();
  stopBack?.();
  compact.removeEventListener("change", display);
  panel.value?.close();
  try {
    localStorage.setItem(widthKey, String(width.value));
  } catch {
    /* Storage is optional. */
  }
});
</script>
<template>
  <dialog
    ref="panel"
    class="co-log-drawer"
    :style="{ '--pane-width': width + 'px' }"
    :aria-label="t('操作日志')"
    @cancel.prevent="emit('close')"
    @click.self="emit('close')"
  >
    <div
      class="resizer"
      role="separator"
      aria-orientation="vertical"
      tabindex="0"
      :aria-valuenow="width"
      :aria-valuemin="320"
      :aria-valuemax="640"
      :aria-label="t('调整日志宽度')"
      @pointerdown="
        ($event.currentTarget as HTMLElement).setPointerCapture(
          $event.pointerId,
        )
      "
      @pointermove="drag"
      @dblclick="width = 420"
      @keydown.left.prevent="resize(width + 20)"
      @keydown.right.prevent="resize(width - 20)"
    ></div>
    <div class="content">
      <div class="bar">
        <PhTerminalWindow :size="19" />
        <h2>{{ t("操作日志") }}</h2>
        <span class="spacer"></span>
        <button
          class="icon-button"
          :title="t('清空日志')"
          :aria-label="t('清空日志')"
          :disabled="!activity.length"
          @click="activity = []"
        >
          <PhTrash />
        </button>
        <button
          class="icon-button"
          :aria-label="t('关闭日志')"
          autofocus
          @click="emit('close')"
        >
          <PhX />
        </button>
      </div>
      <p>{{ t("仅显示本次登录后的操作，最多 100 条。") }}</p>
      <ol
        v-if="activity.length"
        ref="list"
        @scroll.passive="follow = atEnd()"
        tabindex="0"
        :aria-label="t('操作日志')"
      >
        <li
          v-for="(event, i) in chronological"
          :key="event.time + '-' + i"
          :class="{ failed: event.failed }"
        >
          <time>{{ formatter.format(event.time) }}</time><span>{{
            t(event.label)
          }}</span>
        </li>
      </ol>
      <div class="no-activity" v-else>{{ t("暂无操作记录") }}</div>
    </div>
    <footer>
      <AButton size="small" @click="emit('close')">{{ t("关闭") }}</AButton>
      <span class="spacer" />
      <AButton
        size="small"
        :type="follow ? 'primary' : 'default'"
        :ghost="follow"
        :disabled="!activity.length"
        @click="latest"
      >
        {{ follow ? t("跟随最新") : t("跳到最新") }}
      </AButton>
    </footer>
  </dialog>
</template>
<style scoped>
.co-log-drawer {
  position: relative;
  margin: 0;
  padding: 0;
  flex: none;
  width: min(var(--pane-width), 46vw);
  min-width: 300px;
  max-width: 640px;
  height: 100dvh;
  max-height: none;
  border: 0;
  border-left: 1px solid var(--co-border);
  color: var(--co-text);
  background: var(--co-elevated);
  overflow: hidden;
  z-index: 2;
}
.co-log-drawer[open] {
  display: flex;
  flex-direction: column;
}
footer {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  border-top: 1px solid var(--co-border-secondary);
  background: var(--co-elevated);
}
.co-log-drawer::backdrop {
  background: var(--co-overlay);
  backdrop-filter: blur(4px);
}
.content {
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  flex: 1;
  min-height: 0;
}
.bar {
  gap: 8px;
}
h2 {
  font-size: 16px;
}
p,
.no-activity {
  color: var(--co-muted);
  font-size: 13px;
}
ol {
  padding: 0;
  margin: 0;
  list-style: none;
  font-size: 13px;
  overflow: auto;
}
li {
  display: flex;
  align-items: baseline;
  gap: 12px;
  border-top: 1px solid var(--co-border-secondary);
  padding: 10px 4px;
}
time {
  flex: none;
  color: var(--co-muted);
  font: 12px var(--co-font-mono);
}
.failed {
  color: var(--co-danger-text);
}
.resizer {
  width: 7px;
  position: absolute;
  inset: 0 auto 0 0;
  cursor: col-resize;
  touch-action: none;
}
.resizer:hover,
.resizer:focus-visible {
  border-left: 2px solid var(--co-focus);
}
@media (max-width: 768px) {
  .co-log-drawer {
    position: fixed;
    inset: 0;
    width: 100vw;
    max-width: 100vw;
    border: 0;
    padding-top: env(safe-area-inset-top, 0px);
    background: var(--co-canvas);
    min-width: 0;
    margin: 0;
  }
  .resizer {
    display: none;
  }
  footer {
    padding: 8px 14px calc(8px + env(safe-area-inset-bottom, 0px));
  }
  footer .ant-btn {
    height: 32px;
    padding-inline: 11px;
  }
}
</style>
