<!-- SPDX-License-Identifier: GPL-3.0-only -->
<!-- Adapted from ColabOneToastHost.vue for BoringBrowser. -->
<script setup lang="ts">
import { onBeforeUnmount } from "vue";
import { t } from "./i18n";
import {
  PhCheckCircle,
  PhInfo,
  PhWarningCircle,
  PhX,
  PhXCircle,
} from "@phosphor-icons/vue";
import { clearToasts, toasts } from "./toasts";

const icons = {
  success: PhCheckCircle,
  info: PhInfo,
  warning: PhWarningCircle,
  error: PhXCircle,
};

onBeforeUnmount(clearToasts);
</script>

<template>
  <Teleport to="body">
    <section class="co-toast-host" :aria-label="t('操作通知')">
      <TransitionGroup name="co-toast-stack" tag="div" class="co-toast-stack">
        <div
          v-for="item in toasts"
          :key="item.id"
          class="co-toast"
          :class="[`is-${item.kind}`, { 'is-paused': item.paused }]"
          :data-toast-kind="item.kind"
          @pointerenter="item.hold('pointer', $event.pointerType !== 'touch')"
          @pointerleave="item.hold('pointer', false)"
          @pointercancel="item.hold('pointer', false)"
          @focusin="item.hold('focus', true)"
          @focusout="item.hold('focus', false)"
        >
          <component
            :is="icons[item.kind]"
            class="co-toast-icon"
            :size="18"
            weight="fill"
            aria-hidden="true"
          />
          <span
            class="co-toast-message"
            :role="
              item.kind === 'error' || item.kind === 'warning'
                ? 'alert'
                : 'status'
            "
            >{{ item.message }}</span
          >
          <button
            type="button"
            class="co-toast-close"
            :aria-label="t('关闭通知')"
            @click="item.dismiss()"
          >
            <PhX :size="14" weight="bold" aria-hidden="true" />
          </button>
          <span class="co-toast-progress" aria-hidden="true">
            <span :style="{ animationDuration: `${item.duration}ms` }" />
          </span>
        </div>
      </TransitionGroup>
    </section>
  </Teleport>
</template>

<style scoped>
.co-toast-host {
  position: fixed;
  z-index: 1200;
  top: max(112px, calc(env(safe-area-inset-top, 0px) + 10px));
  inset-inline: 0;
  padding-inline: 16px;
  pointer-events: none;
  --co-toast-shift: -10px;
}
.co-toast-stack {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  margin-inline: auto;
  width: min(560px, 100%);
}
.co-toast {
  --co-toast-accent: var(--co-success);
  --co-toast-border: var(--co-success-border);
  position: relative;
  display: inline-flex;
  align-items: flex-start;
  gap: 10px;
  min-width: min(220px, 100%);
  max-width: 100%;
  box-sizing: border-box;
  padding: 11px 12px 13px 14px;
  border-radius: 12px;
  border: 1px solid var(--co-toast-border);
  background: var(--co-toast-bg);
  color: var(--co-text);
  box-shadow: var(--co-toast-shadow);
  backdrop-filter: blur(14px);
  overflow: hidden;
  font-size: 13.5px;
  line-height: 1.5;
  font-weight: 500;
  pointer-events: auto;
}
.co-toast.is-error {
  --co-toast-accent: var(--co-danger);
  --co-toast-border: var(--co-danger-border);
}
.co-toast.is-warning {
  --co-toast-accent: var(--co-warning);
  --co-toast-border: var(--co-warning-border);
}
.co-toast.is-info {
  --co-toast-accent: var(--co-accent);
  --co-toast-border: color-mix(in srgb, var(--co-accent) 32%, transparent);
}
.co-toast-icon {
  flex: none;
  margin-top: 1px;
  color: var(--co-toast-accent);
}
.co-toast-message {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
  max-height: 4.5em;
  overflow: auto;
  user-select: text;
}
.co-toast-close {
  flex: none;
  display: inline-grid;
  place-items: center;
  width: 22px;
  height: 22px;
  margin: -1px -2px 0 2px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--co-muted);
  cursor: pointer;
}
.co-toast-close:hover {
  background: var(--co-soft-hover);
  color: var(--co-text);
}
.co-toast-close:focus-visible {
  outline: 2px solid var(--co-focus);
  outline-offset: 1px;
}
.co-toast-progress {
  position: absolute;
  inset: auto 0 0;
  height: 3px;
  background: color-mix(in srgb, var(--co-toast-accent) 14%, transparent);
  pointer-events: none;
}
.co-toast-progress span {
  display: block;
  height: 100%;
  border-radius: 0 999px 999px 0;
  background: var(--co-toast-accent);
  transform-origin: left;
  animation: co-toast-countdown linear forwards;
  opacity: 0.9;
}
.is-paused .co-toast-progress span {
  opacity: 1;
  animation-play-state: paused;
}
@keyframes co-toast-countdown {
  to {
    transform: scaleX(0);
  }
}
.co-toast-stack-enter-active,
.co-toast-stack-leave-active,
.co-toast-stack-move {
  transition:
    opacity 0.2s ease,
    transform 0.22s cubic-bezier(0.16, 1, 0.3, 1);
}
.co-toast-stack-leave-active {
  position: absolute;
  pointer-events: none;
}
.co-toast-stack-enter-from,
.co-toast-stack-leave-to {
  opacity: 0;
  transform: translateY(var(--co-toast-shift)) scale(0.98);
}
@media (max-width: 768px) {
  .co-toast-host {
    --co-toast-shift: 8px;
    top: auto;
    bottom: calc(
      70px + var(--co-safe-bottom, env(safe-area-inset-bottom, 0px))
    );
  }
}
@media (max-height: 420px) {
  .co-toast-message {
    max-height: 1.5em;
  }
}
@media (prefers-reduced-motion: reduce) {
  .co-toast-stack-enter-active,
  .co-toast-stack-leave-active,
  .co-toast-stack-move {
    transition: none;
  }
  .co-toast-progress span {
    animation: none;
  }
}
</style>
