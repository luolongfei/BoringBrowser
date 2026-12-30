<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import { Button as AButton } from "ant-design-vue";
import { PhEyeSlash } from "@phosphor-icons/vue";
import { t } from "./i18n";

defineProps<{ viewer?: boolean }>();
defineEmits<{ reveal: [] }>();
</script>

<template>
  <div class="privacy-notice">
    <PhEyeSlash :size="36" aria-hidden="true" />
    <p v-if="viewer">{{ t("画面已暂停，请在重连期限内返回。") }}</p>
    <AButton type="primary" data-initial-focus @click="$emit('reveal')">{{
      t("显示敏感信息")
    }}</AButton>
  </div>
</template>

<style scoped>
.privacy-notice {
  display: grid;
  justify-items: center;
  gap: 14px;
  margin: 32px auto;
  color: var(--co-secondary-text);
  text-align: center;
}
</style>
