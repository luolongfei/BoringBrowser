<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import { submitOnEnter } from "./keyboard";
import { ref, computed } from "vue";
import {
  Button as AButton,
  Input as AInput,
  Select as ASelect,
} from "ant-design-vue";
import { PhPlus } from "@phosphor-icons/vue";
import { api, type Tag } from "./api";
import { t } from "./i18n";
import Modal from "./Modal.vue";
import { notify } from "./toasts";
const props = defineProps<{ choices: Tag[]; disabled: boolean }>();
const emit = defineEmits<{ created: [tag: Tag] }>();
const tags = defineModel<string[]>({ required: true });
const options = computed(() =>
  props.choices.map(({ id, tagName, tagColor }) => ({
    color: tagColor,
    label: tagName,
    value: id,
    disabled: tags.value.length >= 3 && !tags.value.includes(id),
  })),
);
const key = (value: string) => value.trim().normalize().toLowerCase();
const creating = ref(false),
  newTag = ref(""),
  color = ref("#3366EF"),
  waiting = ref(false),
  error = ref("");
function cancel() {
  creating.value = false;
  newTag.value = error.value = "";
}
async function create() {
  if (!newTag.value.trim() || waiting.value || props.disabled) return;
  const existing = props.choices.find(
    (item) => key(item.tagName) === key(newTag.value),
  );
  waiting.value = true;
  error.value = "";
  try {
    const tag =
      existing ??
      (await api<Tag>("browserTag/create", {
        tagName: newTag.value.trim(),
        tagColor: color.value,
      }));
    if (!existing) {
      emit("created", tag);
      notify(t("标签已创建。"));
    }
    if (!tags.value.includes(tag.id) && tags.value.length < 3)
      tags.value = [...tags.value, tag.id];
    cancel();
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    waiting.value = false;
  }
}
</script>
<template>
  <div class="preference tag-field">
    <label for="profile-tags">{{ t("标签") }}</label>
    <div class="tag-bar">
      <ASelect
        id="profile-tags"
        mode="multiple"
        v-model:value="tags"
        :options="options"
        option-filter-prop="label"
        :disabled="disabled"
        :placeholder="t('最多选择 3 个标签')"
        :max-tag-count="2"
        :max-tag-text-length="14"
        allow-clear
        :get-popup-container="(node: HTMLElement) => node.parentElement!"
      >
        <template #option="{ label, color: swatch }">
          <i
            class="tag-dot"
            aria-hidden="true"
            :style="{ backgroundColor: swatch }"
          />{{ label }}
        </template>
      </ASelect>
      <AButton
        :aria-label="t('新建标签')"
        :title="t('新建标签')"
        @click="creating = true"
        :disabled="disabled || tags.length >= 3"
        ><template #icon><PhPlus /></template
      ></AButton>
    </div>
    <Modal
      v-if="creating"
      :title="t('新建标签')"
      :busy="waiting"
      @dismiss="cancel"
    >
      <section class="dialog-body">
        <div class="tag-new">
          <input type="color" :aria-label="t('标签颜色')" v-model="color" />
          <AInput
            autofocus
            v-model:value="newTag"
            :aria-label="t('标签名称')"
            :placeholder="t('标签名称')"
            :maxlength="50"
            @keydown.enter.stop="submitOnEnter($event, create)"
          />
        </div>
        <p class="hint">{{ t("标签将立即保存到标签库。") }}</p>
        <p v-if="error" role="alert" class="alert">{{ error }}</p>
      </section>
      <div class="actions">
        <AButton :disabled="waiting" @click="cancel">{{ t("取消") }}</AButton>
        <AButton
          type="primary"
          :loading="waiting"
          :disabled="!newTag.trim()"
          @click="create"
          >{{ t("创建标签") }}</AButton
        >
      </div>
    </Modal>
  </div>
</template>
<style scoped>
.tag-dot {
  display: inline-block;
  margin-inline-end: 8px;
  width: 0.7em;
  height: 0.7em;
  border-radius: 50%;
  box-shadow: inset 0 0 0 1px var(--co-border);
}
.tag-field {
  display: grid;
  min-width: 0;
  gap: 6px;
  align-content: start;
}
.tag-field label {
  font-size: 13px;
  line-height: 1.4;
  font-weight: 500;
  color: var(--co-secondary-text);
}
.tag-bar,
.tag-new {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.tag-bar .ant-select {
  flex: 1;
  min-width: 0;
}
.tag-bar :deep(.ant-select-selector) {
  min-height: 38px;
  align-items: center;
}
.tag-bar button {
  width: 38px;
  height: 38px;
  flex: none;
  display: grid;
  place-items: center;
}
.tag-new input[type="color"] {
  height: 34px;
  width: 46px;
  flex: none;
  padding: 3px;
  border: 1px solid var(--co-border);
  border-radius: var(--co-radius-sm);
  background: var(--co-input-bg);
}
</style>
