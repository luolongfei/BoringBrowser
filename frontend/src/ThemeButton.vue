<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from "vue";
import { PhMoon, PhSun } from "@phosphor-icons/vue";
import { Tooltip } from "ant-design-vue";
import { changeTheme, effectiveTheme } from "./appearance";

const props = withDefaults(
  defineProps<{
    lightLabel?: string;
    darkLabel?: string;
    systemLabel?: string;
  }>(),
  { lightLabel: "切换浅色", darkLabel: "切换深色", systemLabel: "跟随系统" },
);
const label = computed(() =>
  effectiveTheme.value === "dark" ? props.lightLabel : props.darkLabel,
);
const hint = computed(() => `⇧ ↵ · ${props.systemLabel}`);
const tooltip = ref<"hover" | "focus" | null>(null);
let timer: number | undefined;
let held = false;

function cancelHold() {
  window.clearTimeout(timer);
}
onBeforeUnmount(cancelHold);

function press(event: PointerEvent) {
  cancelHold();
  tooltip.value = null;
  held = false;
  if (event.pointerType !== "touch" || !event.isPrimary) return;
  const { clientX, clientY } = event;
  timer = window.setTimeout(() => {
    held = true;
    changeTheme("system", clientX, clientY);
  }, 500);
}

function activate(event: MouseEvent | KeyboardEvent, system = false) {
  cancelHold();
  tooltip.value = null;
  if (held && (event.type === "contextmenu" || event.detail)) return;
  if (event.type === "contextmenu") held = true;
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect();
  const pointer = "clientX" in event && (event.clientX || event.clientY);
  const x = pointer ? event.clientX : rect.left + rect.width / 2;
  const y = pointer ? event.clientY : rect.top + rect.height / 2;
  changeTheme(system ? "system" : "toggle", x, y);
}
</script>

<template>
  <Tooltip
    placement="bottom"
    :title="tooltip === 'focus' ? `${label} · ${hint}` : label"
    :trigger="[]"
    :open="!!tooltip"
    :destroy-tooltip-on-hide="true"
    transition-name=""
  >
    <button
      type="button"
      class="co-nav-circle-btn"
      :aria-label="label"
      :aria-description="hint"
      aria-keyshortcuts="Shift+Enter Shift+F10"
      @pointerenter="if ($event.pointerType === 'mouse') tooltip = 'hover';"
      @pointerdown="press"
      @pointerup="cancelHold"
      @pointercancel="cancelHold"
      @pointerleave="
        cancelHold();
        tooltip = null;
      "
      @focus="tooltip = 'focus'"
      @blur="tooltip = null"
      @keydown.esc="tooltip = null"
      @click="activate($event)"
      @contextmenu.prevent="activate($event, true)"
      @keydown.shift.enter.prevent="activate($event, true)"
      @keydown.shift.f10.prevent="activate($event, true)"
    >
      <PhSun v-if="effectiveTheme === 'dark'" :size="17" />
      <PhMoon v-else :size="17" />
    </button>
  </Tooltip>
</template>
