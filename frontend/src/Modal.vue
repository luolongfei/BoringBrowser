<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, useId } from "vue";
import { t } from "./i18n";
import { registerOverlayBack } from "./overlayHistory";
import { PhX } from "@phosphor-icons/vue";
const titleId = useId();
let stopBack: (() => void) | undefined;
const props = withDefaults(
  defineProps<{
    title?: string;
    busy?: boolean;
    dismissOnBackdrop?: boolean;
  }>(),
  { dismissOnBackdrop: true },
);
const emit = defineEmits<{ dismiss: [] }>();
const panel = ref<HTMLDialogElement>();
const outside = ref(false);
function dismiss() {
  if (!props.busy) emit("dismiss");
}
function backdrop(event: MouseEvent) {
  const box = panel.value!.getBoundingClientRect();
  return (
    event.target === panel.value &&
    (event.clientX < box.left ||
      event.clientX >= box.right ||
      event.clientY < box.top ||
      event.clientY >= box.bottom)
  );
}
function press(event: PointerEvent) {
  outside.value = backdrop(event);
  if (outside.value) event.preventDefault();
}
onMounted(() => {
  panel.value!.showModal();
  stopBack = registerOverlayBack(() => {
    if (props.busy) return false;
    dismiss();
    return true;
  });
});
onBeforeUnmount(() => {
  stopBack?.();
  panel.value?.close();
});
</script>
<template>
  <dialog
    ref="panel"
    class="dialog"
    :aria-labelledby="titleId"
    :aria-busy="busy"
    @cancel.prevent="dismiss"
    @pointerdown="press"
    @click="dismissOnBackdrop && outside && backdrop($event) && dismiss()"
  >
    <div class="bar dialog-heading">
      <h2 :id="titleId">{{ title }}</h2>
      <button
        class="icon-button"
        type="button"
        :aria-label="t('关闭')"
        :title="t('关闭')"
        :disabled="busy"
        @click="dismiss"
      >
        <PhX />
      </button>
    </div>
    <slot />
  </dialog>
</template>
