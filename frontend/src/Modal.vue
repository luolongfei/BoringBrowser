<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import { t } from "./i18n";
import { PhX } from "@phosphor-icons/vue";
const props = defineProps<{
  title?: string;
  busy?: boolean;
}>();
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
onMounted(() => panel.value!.showModal());
onBeforeUnmount(() => panel.value?.close());
</script>
<template>
  <dialog
    ref="panel"
    class="dialog"
    aria-labelledby="dialog-title"
    :aria-busy="busy"
    @cancel.prevent="dismiss"
    @pointerdown="outside = backdrop($event)"
    @click="outside && backdrop($event) && dismiss()"
  >
    <div class="bar dialog-heading">
      <h2 id="dialog-title">{{ title }}</h2>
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
