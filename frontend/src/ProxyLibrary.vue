<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import { submitOnEnter } from "./keyboard";
import {
  computed,
  nextTick,
  onBeforeUnmount,
  ref,
  shallowRef,
  watch,
} from "vue";
import { Button as AButton, Input as AInput } from "ant-design-vue";
import { PhBookmarkSimple, PhLockKey, PhTrash } from "@phosphor-icons/vue";
import { api, type NamedProxy } from "./api";
import {
  proxySelection,
  selectedProxyId,
  validateProxyDraft,
  type ProxyDraft,
} from "./proxyFields";
import { t } from "./i18n";
import Modal from "./Modal.vue";
import { registerOverlayBack } from "./overlayHistory";
import { notify } from "./toasts";
const props = defineProps<{
  draft: ProxyDraft;
  disabled: boolean;
  profileId?: string;
  revision?: string;
}>();
const library = defineModel<NamedProxy[]>({ required: true });
const emit = defineEmits<{ choose: [route: NamedProxy] }>();
const page = ref<"browse" | "save">();
const selected = computed(() => selectedProxyId(props.draft));
const available = computed(
  () =>
    !props.disabled &&
    !!props.draft.server &&
    !selected.value &&
    !validateProxyDraft(props.draft),
);
const name = ref(""),
  query = ref(""),
  error = ref(""),
  busy = ref(false);
const deleting = shallowRef<{ item: NamedProxy; trigger: HTMLElement }>();
const controller = new AbortController();
onBeforeUnmount(() => controller.abort());
const filtered = computed(() => {
  const q = query.value.trim().toLowerCase();
  return library.value.filter((r) =>
    (r.name + " " + r.server).toLowerCase().includes(q),
  );
});
function close() {
  page.value = undefined;
  deleting.value = undefined;
  name.value = query.value = error.value = "";
}
function cancelDelete() {
  const trigger = deleting.value?.trigger;
  deleting.value = undefined;
  error.value = "";
  nextTick(() => trigger?.focus());
}
// Repeated native dialog cancel events can be non-cancelable. Handle the
// inner step before Escape attempts to close the entire dialog.
function escapeDelete(event: KeyboardEvent) {
  if (
    !deleting.value ||
    event.defaultPrevented ||
    event.isComposing ||
    event.keyCode === 229
  )
    return;
  event.preventDefault();
  if (!busy.value) cancelDelete();
}
// The confirmation shares the dialog, but Back should only pop this step.
watch(deleting, (target, _, cleanup) => {
  if (!target) return;
  cleanup(
    registerOverlayBack(() => {
      if (busy.value) return false;
      cancelDelete();
    }),
  );
  nextTick(() => document.getElementById("cancel-proxy-delete")?.focus());
});
function choose(item: NamedProxy) {
  if (props.disabled || busy.value) return;
  emit("choose", item);
  close();
}
async function save() {
  if (!name.value.trim() || !available.value || busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    const source =
      props.profileId && props.draft.keep
        ? { profileId: props.profileId, revision: props.revision }
        : proxySelection(props.draft);
    const entry = await api<NamedProxy>(
      "v1/proxies/create",
      { name: name.value.trim(), ...source },
      controller.signal,
    );
    library.value = [...library.value, entry];
    // Saving an unchanged profile route shouldn't mark that profile as edited.
    if (!props.draft.keep) emit("choose", entry);
    notify(t("已存入代理库。"));
    close();
  } catch (e) {
    if (!controller.signal.aborted) error.value = (e as Error).message;
  } finally {
    busy.value = false;
  }
}
async function remove() {
  const item = deleting.value?.item;
  if (busy.value || !item || item.id === selected.value) return;
  busy.value = true;
  error.value = "";
  try {
    await api("v1/proxies/delete", { id: item.id }, controller.signal);
    const remaining = library.value.filter((r) => r.id !== item.id);
    library.value = remaining;
    deleting.value = undefined;
    if (!remaining.length) close();
    else {
      await nextTick();
      document.getElementById("library-search")?.focus();
    }
  } catch (e) {
    if (!controller.signal.aborted) error.value = (e as Error).message;
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <AButton
    v-if="draft.proxyFields.address.protocol !== 'direct' && !selected"
    :disabled="!available"
    @click="page = 'save'"
  >
    <template #icon><PhBookmarkSimple aria-hidden="true" :size="16" /></template
    >{{ t("存入代理库") }}
  </AButton>
  <AButton
    v-if="library.length"
    :disabled="disabled"
    @click="page = 'browse'"
    >{{ t("管理代理库") }}</AButton
  >
  <Modal
    v-if="page"
    :title="
      deleting
        ? t('删除代理')
        : page === 'save'
          ? t('存入代理库')
          : t('管理代理库')
    "
    :busy="busy"
    @keydown.esc="escapeDelete"
    @dismiss="deleting ? cancelDelete() : close()"
  >
    <template v-if="page === 'save'">
      <section class="dialog-body">
        <label for="library-name">{{ t("代理名称") }}</label>
        <AInput
          id="library-name"
          v-model:value="name"
          :maxlength="80"
          :disabled="busy"
          autocomplete="off"
          autofocus
          @keydown.enter.stop="submitOnEnter($event, save)"
        />
        <p class="server">{{ draft.server }}</p>
        <p class="hint">
          {{ t("地址和认证信息立即加密保存。取消编辑不会撤销。") }}
        </p>
        <p v-if="error" role="alert" class="alert">{{ error }}</p>
      </section>
      <div class="actions">
        <AButton :disabled="busy" @click="close">{{ t("取消") }}</AButton>
        <AButton
          type="primary"
          :disabled="!name.trim() || !available"
          :loading="busy"
          @click="save"
          >{{ t("保存") }}</AButton
        >
      </div>
    </template>
    <template v-else-if="deleting">
      <section class="dialog-body" tabindex="0" :aria-label="t('删除代理')">
        <p>
          {{
            t("从代理库删除「{name}」？已保存的环境不受影响。", {
              name: deleting.item.name,
            })
          }}
        </p>
        <p v-if="error" role="alert" class="alert">{{ error }}</p>
      </section>
      <div class="actions">
        <AButton
          id="cancel-proxy-delete"
          :disabled="busy"
          @click="cancelDelete"
          >{{ t("取消") }}</AButton
        >
        <AButton danger type="primary" :loading="busy" @click="remove">{{
          t("确认删除")
        }}</AButton>
      </div>
    </template>
    <div v-if="page === 'browse'" v-show="!deleting" class="library-browse">
      <AInput
        id="library-search"
        :aria-label="t('搜索名称或地址')"
        :placeholder="t('搜索名称或地址')"
        v-model:value="query"
        allow-clear
        autocomplete="off"
        autofocus
        @keydown.enter.stop="submitOnEnter($event)"
      />
      <ul class="library-list" tabindex="0" :aria-label="t('管理代理库')">
        <li v-for="route in filtered" :key="route.id">
          <div>
            <b>{{ route.name }}</b><PhLockKey
              v-if="route.authenticated"
              :size="14"
              :aria-label="t('已保存认证信息')"
            />
            <p class="server">{{ route.server }}</p>
          </div>
          <AButton
            size="small"
            :disabled="route.id === selected"
            @click="choose(route)"
            >{{ t("选用") }}</AButton
          >
          <AButton
            size="small"
            danger
            type="text"
            :disabled="route.id === selected"
            :aria-label="t('删除代理')"
            :title="route.id === selected ? t('请先切换代理。') : t('删除代理')"
            @click="
              deleting = {
                item: route,
                trigger: $event.currentTarget as HTMLElement,
              }
            "
            ><template #icon><PhTrash :size="16" /></template
          ></AButton>
        </li>
      </ul>
      <p v-if="!filtered.length" class="hint">{{ t("没有匹配的代理") }}</p>
    </div>
  </Modal>
</template>
<style scoped>
.library-browse {
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.library-browse > :not(.library-list) {
  flex: none;
}
.library-list {
  margin: 12px 0 0;
  padding: 0;
  max-height: min(54dvh, 440px);
  overflow: auto;
  overscroll-behavior: contain;
  list-style: none;
}
.library-list li {
  display: flex;
  gap: 8px;
  align-items: center;
  padding: 12px 0;
  border-bottom: 1px solid var(--co-border-secondary);
}
.library-list li:last-child {
  border-bottom: 0;
}
.library-list li > div {
  flex: 1;
  overflow-wrap: anywhere;
  min-width: 0;
}
.library-list b {
  font-weight: 600;
}
.library-list li :deep(svg) {
  vertical-align: middle;
}
.library-list li > div :deep(svg) {
  margin-left: 5px;
  color: var(--co-muted);
}
.server {
  color: var(--co-muted);
  font-size: 12.5px;
  line-height: 1.5;
  margin: 4px 0 0;
  overflow-wrap: anywhere;
}
</style>
