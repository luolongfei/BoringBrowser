<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- ColabOne ModelDrawer, adapted to profile tasks. See public/assets/NOTICE.txt. -->
<script setup lang="ts">
import {
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  useId,
  watch,
  watchEffect,
} from "vue";
import { Drawer as ADrawer, Button as AButton } from "ant-design-vue";
import {
  PhBrowsers,
  PhCookie,
  PhEyeSlash,
  PhFolders,
  PhTag,
  PhChartBar,
  PhMonitor,
  PhSlidersHorizontal,
  PhX,
} from "@phosphor-icons/vue";
import { t } from "./i18n";
import Modal from "./Modal.vue";
import PrivacyNotice from "./PrivacyNotice.vue";
import { attachDrawerSwipe } from "./drawerSwipe";
import { registerOverlayBack } from "./overlayHistory";

const icons = {
  edit: PhSlidersHorizontal,
  details: PhBrowsers,
  cookies: PhCookie,
  view: PhMonitor,
  organize: PhFolders,
  browsing: PhSlidersHorizontal,
  tags: PhTag,
  resources: PhChartBar,
};
const props = defineProps<{
  title: string;
  kind: keyof typeof icons;
  busy?: boolean;
  dirty?: boolean;
}>();
const emit = defineEmits<{ dismiss: []; closing: []; opened: [] }>();
const masked = defineModel<boolean>("masked", { required: true });
const discard = ref(false);
const label = useId();
const open = ref(true);
const titleEl = ref<HTMLElement>();
const root = () => titleEl.value?.closest<HTMLElement>(".ant-drawer");
// Ant Design Vue 4's portal drops ARIA attributes passed to ADrawer.
watchEffect(
  () => {
    const content = titleEl.value?.closest(".ant-drawer-content");
    if (!content) return;
    content.setAttribute("role", "dialog");
    content.setAttribute("aria-modal", "true");
    content.setAttribute("aria-labelledby", label);
    content.setAttribute("aria-busy", String(!!props.busy));
  },
  { flush: "post" },
);
let stopSwipe: (() => void) | undefined;
let stopBack: (() => void) | undefined;
let timer = 0;
let done = false;

function finish() {
  if (done) return;
  done = true;
  emit("dismiss");
}
function mayDismiss() {
  if (props.busy || !open.value) return false;
  if (props.dirty) {
    discard.value = true;
    return false;
  }
  return true;
}
function dismiss() {
  return mayDismiss() && closeDrawer();
}
function closeDrawer() {
  if (props.busy || !open.value) return false;
  discard.value = false;
  emit("closing");
  open.value = false;
  // Also handle a close requested before the enter transition has mounted.
  timer = window.setTimeout(finish, 450);
  return true;
}
function focusInside() {
  const panel = root();
  if (
    !panel ||
    !open.value ||
    (panel.contains(document.activeElement) && document.activeElement !== panel)
  )
    return;
  const target =
    panel.querySelector<HTMLElement>("[autofocus], [data-initial-focus]") ??
    panel.querySelector<HTMLElement>(".ant-drawer-close");
  target?.focus({ preventScroll: true });
}
let detailsTop = 0;
watch(masked, async (hidden) => {
  discard.value = false;
  if (hidden && props.kind === "details")
    detailsTop = root()?.querySelector(".ant-drawer-body")?.scrollTop ?? 0;
  await nextTick();
  if (hidden !== masked.value || !open.value || done) return;
  if (!hidden && props.kind === "details") {
    const body = root()?.querySelector(".ant-drawer-body");
    if (body) body.scrollTop = detailsTop;
  }
  const focused = document.activeElement;
  if (!focused || focused === document.body || focused === root())
    focusInside();
});
function onTransition(visible: boolean) {
  if (visible) {
    if (!open.value || done) return;
    emit("opened");
    focusInside();
  } else if (!open.value) finish();
}
function keydown(event: KeyboardEvent) {
  if (
    event.isComposing ||
    event.keyCode === 229 ||
    event.defaultPrevented ||
    document.querySelector("dialog:modal")
  )
    return;
  if (event.key === "Escape") {
    if (
      document.querySelector(
        ".ant-select-open, [role='combobox'][aria-expanded='true']",
      )
    )
      return;
    event.preventDefault();
    event.stopPropagation();
    dismiss();
    return;
  }
  if (event.key !== "Tab") return;
  const panel = root();
  if (!panel) return;
  const choices = Array.from(
    panel.querySelectorAll<HTMLElement>(
      "button, input, textarea, select, summary, a[href], [tabindex]",
    ),
  ).filter(
    (el) =>
      el.tabIndex >= 0 &&
      !el.matches(":disabled") &&
      el.getClientRects().length,
  );
  if (!choices.length) {
    event.preventDefault();
    panel.focus();
    return;
  }
  const current = choices.indexOf(document.activeElement as HTMLElement);
  if (
    current < 0 ||
    (event.shiftKey ? current === 0 : current === choices.length - 1)
  ) {
    event.preventDefault();
    choices[event.shiftKey ? choices.length - 1 : 0].focus();
  }
}
onMounted(() => {
  window.addEventListener("keydown", keydown, true);
  stopBack = registerOverlayBack(dismiss);
  stopSwipe = attachDrawerSwipe({
    getDrawerElement: () =>
      root()?.querySelector<HTMLElement>(".ant-drawer-content-wrapper") ?? null,
    getMaskElement: () =>
      root()?.querySelector<HTMLElement>(".ant-drawer-mask") ?? null,
    isOpen: () => open.value && !props.busy,
    beforeClose: mayDismiss,
    onClose: () => {
      if (props.busy || !open.value || done) return;
      emit("closing");
      finish();
    },
  });
  nextTick(focusInside);
});
onBeforeUnmount(() => {
  clearTimeout(timer);
  window.removeEventListener("keydown", keydown, true);
  stopBack?.();
  stopSwipe?.();
});
</script>
<template>
  <ADrawer
    :open="open"
    placement="right"
    :width="
      kind === 'view'
        ? 'min(1140px, 100vw - 48px)'
        : kind === 'edit'
          ? 'min(800px, 100vw - 48px)'
          : 'min(720px, 100vw - 48px)'
    "
    :mask="true"
    :mask-closable="!busy"
    :keyboard="false"
    :closable="false"
    :autofocus="false"
    :destroy-on-close="true"
    :z-index="1010"
    :root-class-name="'bb-drawer bb-drawer-' + kind"
    @close="dismiss"
    @after-open-change="onTransition"
  >
    <template #title>
      <div
        class="bb-drawer-title"
        ref="titleEl"
        @vue:mounted="nextTick(focusInside)"
      >
        <button
          class="ant-drawer-close"
          type="button"
          :disabled="busy"
          :aria-label="t('关闭')"
          :title="t('关闭')"
          @click="dismiss"
        >
          <PhX :size="17" aria-hidden="true" />
        </button>
        <component
          :is="icons[kind]"
          :size="18"
          weight="duotone"
          aria-hidden="true"
        />
        <h2 :id="label" :title="masked ? undefined : title">
          {{ masked ? t("敏感信息已隐藏") : title }}
        </h2>
        <slot v-if="!masked" name="titleActions" />
        <button
          v-if="!masked"
          type="button"
          class="co-nav-circle-btn bb-drawer-privacy"
          :aria-label="t('隐藏敏感信息')"
          :title="t('隐藏敏感信息')"
          aria-keyshortcuts="Control+Shift+M Meta+Shift+M"
          @mousedown.prevent
          @click="masked = true"
        >
          <PhEyeSlash :size="18" weight="duotone" aria-hidden="true" />
        </button>
      </div>
    </template>
    <PrivacyNotice
      v-if="masked"
      :viewer="kind === 'view'"
      @reveal="masked = false"
    />
    <slot v-else-if="kind !== 'view' || open" />
    <template v-if="!masked && $slots.footer" #footer>
      <slot name="footer" :dismiss="dismiss" />
    </template>
  </ADrawer>
  <Modal
    v-if="discard"
    :title="t('放弃未保存的更改？')"
    @dismiss="discard = false"
  >
    <div class="actions">
      <AButton autofocus @click="discard = false">{{ t("继续编辑") }}</AButton>
      <AButton type="primary" danger @click="closeDrawer">{{
        t("放弃更改")
      }}</AButton>
    </div>
  </Modal>
</template>

<style>
.bb-drawer .ant-drawer-mask {
  background: var(--co-overlay) !important;
  backdrop-filter: blur(4px);
  -webkit-backdrop-filter: blur(4px);
}
.bb-drawer .ant-drawer-content-wrapper {
  max-width: 100vw;
}
.bb-drawer .ant-drawer-content {
  background: var(--co-elevated);
  color: var(--co-text);
  border-inline-start: 1px solid var(--co-border-secondary);
}
.bb-drawer .ant-drawer-wrapper-body,
.bb-drawer .ant-drawer-body,
.bb-drawer .ant-drawer-header-title,
.bb-drawer .ant-drawer-title {
  min-width: 0;
  max-width: 100%;
  overflow-x: hidden;
}
.bb-drawer .ant-drawer-header {
  padding: 16px 22px;
  background: transparent;
  border-block-end-color: var(--co-border-secondary);
}
.bb-drawer-title {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: 8px;
}
.bb-drawer-title > svg {
  color: var(--co-accent);
}
.bb-drawer-title h2 {
  color: var(--co-text);
  font-size: 16px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.bb-drawer-title .ant-drawer-close {
  flex: none;
  min-width: 28px;
  min-height: 28px;
  margin: 0 1px 0 0;
  justify-content: center;
  align-items: center;
  border-radius: var(--co-radius-sm);
}
.bb-drawer-title .ant-drawer-close:hover {
  background: var(--co-hover);
}
.bb-drawer-title .bb-drawer-privacy {
  margin-inline-start: auto;
  height: 36px;
  width: 36px;
}
.bb-drawer-title .ant-drawer-close:focus-visible,
.bb-drawer-title .bb-drawer-privacy:focus-visible {
  outline-offset: -2px;
}
@media (pointer: coarse) {
  .bb-drawer-title .bb-drawer-privacy {
    width: 44px;
    height: 44px;
  }
}
.bb-drawer .ant-drawer-body {
  padding: 12px 20px 24px;
  overscroll-behavior: contain;
}
.bb-drawer .ant-drawer-footer {
  padding: 12px 20px;
  background: var(--co-elevated);
  border-top: 1px solid var(--co-border-secondary);
}
.bb-drawer .actions {
  margin: 0;
}
.bb-drawer p {
  overflow-wrap: anywhere;
}
.bb-drawer .alert {
  margin-bottom: 14px;
}
.bb-drawer-edit .ant-drawer-body {
  padding: 16px 9px 0 21px;
  overflow: hidden;
}
/* Keep secondary dialog controls in view when the keyboard reduces the space. */
@media (max-width: 768px), (pointer: coarse) and (max-height: 540px) {
  .bb-drawer .dialog[open],
  .bb-drawer .dialog > form {
    display: flex;
    flex-direction: column;
    min-height: 0;
  }
  .bb-drawer .dialog[open] {
    max-height: calc(
      100dvh - 2 *
        max(
          12px,
          env(safe-area-inset-top, 0px),
          env(safe-area-inset-bottom, 0px)
        )
    );
    padding: 14px 16px;
  }
  .bb-drawer .dialog-heading,
  .bb-drawer .dialog .actions {
    flex: none;
  }
  .bb-drawer .dialog .actions {
    margin-top: 10px;
  }
  .bb-drawer .dialog-body {
    min-height: 0;
    overflow: auto;
    overscroll-behavior: contain;
    /* Leave room for the focus ring inside the scroll area. */
    padding: 3px;
    margin: -3px;
  }
}
@media (hover: none) and (pointer: coarse),
  (pointer: coarse) and (max-width: 1024px) {
  .bb-drawer
    :is(
      input:not([type="color"], [type="checkbox"], [type="radio"]),
      textarea,
      select
    ) {
    font-size: 16px !important;
  }
  .bb-drawer button.ant-btn.ant-btn-sm,
  .bb-drawer .ant-input.ant-input-sm,
  .bb-drawer .ant-input-number-sm .ant-input-number-input {
    min-height: 32px;
  }
  .bb-drawer .ant-btn.ant-btn-sm.ant-btn-icon-only {
    min-width: 32px;
  }
  .bb-drawer button {
    touch-action: manipulation;
  }
}
@media (max-width: 768px) {
  .bb-drawer-edit.bb-drawer
    .ant-drawer-wrapper-body:has(.ant-drawer-footer)
    .ant-drawer-body {
    padding: 8px 8px 0;
  }
}
@media (max-width: 768px) {
  .bb-drawer .ant-drawer-header {
    padding: 12px 14px;
  }
  .bb-drawer .ant-drawer-body {
    padding: 12px 14px calc(20px + env(safe-area-inset-bottom, 0px));
  }
  .bb-drawer .ant-drawer-wrapper-body:has(.ant-drawer-footer) .ant-drawer-body {
    padding-bottom: 16px;
  }
  .bb-drawer .ant-drawer-footer {
    padding: 10px 14px calc(10px + env(safe-area-inset-bottom, 0px));
  }
  .bb-drawer .ant-drawer-close {
    min-width: 32px;
    min-height: 32px;
  }
}
@media (max-width: 560px) {
  .bb-drawer.ant-drawer-right .ant-drawer-content-wrapper {
    width: 100vw !important;
  }
  .bb-drawer .ant-drawer-header {
    padding-top: calc(12px + env(safe-area-inset-top, 0px));
  }
  .bb-drawer .ant-drawer-content {
    border: 0;
  }
}
</style>
