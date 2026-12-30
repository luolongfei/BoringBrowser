<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, useId, watch } from "vue";
import { Dropdown, Menu, MenuItem, Tooltip } from "ant-design-vue";
import { PhCheck, PhTranslate } from "@phosphor-icons/vue";
import { currentLanguage, languages, locale, t, type Locale } from "./i18n";

const button = ref<HTMLButtonElement>();
const open = ref(false);
const tip = ref(false);
const id = useId();

function close() {
  open.value = false;
  tip.value = false;
}

function pick(value: Locale) {
  locale.value = value;
  close();
  button.value?.focus({ preventScroll: true });
}

function focus(index: number) {
  document.getElementById(`${id}-${index}`)?.focus();
}

function navigate(event: Event, index: number) {
  if (!(event instanceof KeyboardEvent)) return;
  const count = languages.length;
  switch (event.key) {
    case "ArrowDown":
      focus((index + 1) % count);
      break;
    case "ArrowUp":
      focus((index + count - 1) % count);
      break;
    case "Home":
      focus(0);
      break;
    case "End":
      focus(count - 1);
      break;
    case " ":
      pick(languages[index].code);
      break;
    case "Enter":
      // MenuItem selects on keydown. Suppress a second click on the restored focus.
      break;
    case "Escape":
    case "Tab":
      close();
      button.value?.focus({ preventScroll: true });
      if (event.key === "Tab") return;
      break;
    default:
      return;
  }
  event.preventDefault();
}

let observer: ResizeObserver | undefined;
function releaseObserver() {
  observer?.disconnect();
  observer = undefined;
}
function focusCurrent() {
  const index = languages.indexOf(currentLanguage.value);
  const item = document.getElementById(`${id}-${index}`);
  if (!item) return;
  // Ant mounts the menu before its portal becomes visible.
  releaseObserver();
  observer = new ResizeObserver(() => {
    if (!item.offsetHeight || !open.value) return;
    releaseObserver();
    item.focus({ preventScroll: true });
  });
  observer.observe(item);
}
watch(open, (visible) => {
  tip.value = false;
  if (visible) focusCurrent();
  else releaseObserver();
});
onMounted(() => window.addEventListener("blur", close));
onBeforeUnmount(() => {
  releaseObserver();
  window.removeEventListener("blur", close);
});
</script>

<template>
  <Dropdown
    v-model:open="open"
    :trigger="['click']"
    placement="bottomRight"
    overlay-class-name="co-locale-dropdown"
    :destroy-popup-on-hide="true"
  >
    <span class="co-locale-dropdown-anchor">
      <Tooltip
        placement="bottom"
        :open="tip && !open"
        :title="`${t('切换语言')} · ${currentLanguage.label}`"
        :destroy-tooltip-on-hide="true"
        @update:open="tip = $event && !open"
      >
        <button
          type="button"
          ref="button"
          class="co-nav-circle-btn co-locale-trigger"
          data-testid="topbar-locale-trigger"
          :aria-label="t('切换语言')"
          :aria-expanded="open"
          aria-haspopup="menu"
          @keydown.down.prevent="open = true"
          @keydown.up.prevent="open = true"
          @keydown.esc="close"
        >
          <PhTranslate :size="18" aria-hidden="true" />
        </button>
      </Tooltip>
    </span>
    <template #overlay>
      <Menu
        class="co-locale-menu"
        @vue:mounted="focusCurrent"
        :selected-keys="[locale]"
        :selectable="true"
        :aria-label="t('切换语言')"
      >
        <MenuItem
          v-for="(item, index) in languages"
          :id="`${id}-${index}`"
          :key="item.code"
          :data-locale="item.code"
          role="menuitemradio"
          :aria-checked="locale === item.code"
          @click="pick(item.code)"
          @keydown="navigate($event, index)"
        >
          <span class="co-locale-option" :lang="item.code">
            {{ item.label }}
            <PhCheck
              v-if="locale === item.code"
              :size="14"
              weight="bold"
              aria-hidden="true"
            />
          </span>
        </MenuItem>
      </Menu>
    </template>
  </Dropdown>
</template>

<style scoped>
.co-locale-dropdown-anchor {
  display: inline-flex;
  flex-shrink: 0;
}
.co-locale-trigger[aria-expanded="true"] {
  background: var(--co-hover);
  color: var(--co-text);
}
.co-locale-option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  min-width: 152px;
  padding: 2px;
  font-size: 13.5px;
  font-weight: 500;
  white-space: nowrap;
}
.co-locale-option svg {
  color: var(--co-accent);
}
.co-locale-menu :deep([data-locale]:focus-visible) {
  outline: 2px solid var(--co-focus);
  outline-offset: -2px;
}
</style>
