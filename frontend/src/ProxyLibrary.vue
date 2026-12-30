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
import {
  PhBookmarkSimple,
  PhLockKey,
  PhPencilSimple,
  PhSwap,
  PhTrash,
} from "@phosphor-icons/vue";
import { api, type NamedProxy } from "./api";
import {
  formatProxyServer,
  parseProxyServer,
  proxySelection,
  selectedProxyId,
  validateProxyDraft,
  type ProxyDraft,
} from "./proxyFields";
import {
  applyLibraryChange,
  libraryWrite,
  recordIndex,
  type LibraryChange,
} from "./proxyLibrary";
import { locale, t } from "./i18n";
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
    (!props.draft.keep || !!(props.profileId && props.revision)) &&
    !validateProxyDraft(props.draft),
);
const name = ref(""),
  query = ref(""),
  error = ref(""),
  busy = ref(false);
type Action = LibraryChange | { kind: "delete"; item: NamedProxy };
const step = shallowRef<Action & { trigger: HTMLElement }>();
const title = computed(() => {
  if (step.value?.kind === "rename") return t("重命名代理");
  if (step.value?.kind === "replace") return t("替换代理");
  if (step.value?.kind === "delete") return t("删除代理");
  return page.value === "save" ? t("存入代理库") : t("管理代理库");
});
const locked = computed(() => props.disabled || busy.value);
const canSaveName = computed(() => {
  if (locked.value || !name.value.trim()) return false;
  if (step.value?.kind === "rename")
    return name.value.trim() !== step.value.item.name;
  return page.value === "save" && available.value;
});
const controller = new AbortController();
onBeforeUnmount(() => controller.abort());
const filtered = computed(() => {
  const q = query.value.trim().toLowerCase();
  return library.value.filter((r) =>
    (r.name + " " + r.server).toLowerCase().includes(q),
  );
});
function address(server: string) {
  const parsed = parseProxyServer(server);
  return parsed ? formatProxyServer(parsed) : "";
}
function close() {
  page.value = undefined;
  step.value = undefined;
  name.value = query.value = error.value = "";
}
function begin(kind: Action["kind"], item: NamedProxy, event: Event) {
  if (locked.value || step.value || page.value !== "browse") return;
  if (kind === "replace" && !available.value) return;
  if (kind === "delete" && item.id === selected.value) return;
  name.value = kind === "rename" ? item.name : "";
  error.value = "";
  step.value = {
    kind,
    item: { ...item },
    trigger: event.currentTarget as HTMLElement,
  };
}
function finishStep(updatedId?: string) {
  const previous = step.value;
  if (!previous) return;
  step.value = undefined;
  name.value = error.value = "";
  nextTick(() => {
    if (page.value !== "browse" || step.value) return;
    const button = updatedId
      ? document.getElementById(`library-${previous.kind}-${updatedId}`)
      : previous.trigger;
    if (button?.isConnected && !button.matches(":disabled")) button.focus();
    else document.getElementById("library-search")?.focus();
  });
}
function dismiss() {
  if (busy.value) return;
  if (step.value) finishStep();
  else close();
}
function escapeStep(event: KeyboardEvent) {
  if (
    !step.value ||
    event.defaultPrevented ||
    event.isComposing ||
    event.keyCode === 229
  )
    return;
  event.preventDefault();
  dismiss();
}
function focusStep() {
  if (step.value?.kind === "rename" || page.value === "save") {
    const field = document.getElementById(
      "library-name",
    ) as HTMLInputElement | null;
    field?.focus();
    field?.select();
  } else if (step.value) {
    document.getElementById("cancel-proxy-" + step.value.kind)?.focus();
  }
}
// Keep the search and scroll position mounted behind the confirmation.
watch(step, (target, _, cleanup) => {
  if (!target) return;
  cleanup(
    registerOverlayBack(() => {
      if (busy.value) return false;
      finishStep();
    }),
  );
  nextTick(focusStep);
});
// A confirmation applies only to the source the user reviewed.
watch(
  () =>
    step.value?.kind === "replace"
      ? [
          props.profileId,
          props.revision,
          props.draft.keep,
          props.draft.server,
          props.draft.user,
          props.draft.pass,
          props.draft.proxyFields.source,
          available.value,
        ]
      : undefined,
  (next, previous) => {
    if (next && previous && !busy.value) finishStep();
  },
  { flush: "sync" },
);
function choose(item: NamedProxy) {
  if (locked.value || step.value || item.id === selected.value) return;
  emit("choose", item);
  close();
}
async function save() {
  const change = step.value;
  if (locked.value || change?.kind === "delete") return;
  if (change?.kind === "replace" ? !available.value : !canSaveName.value)
    return;
  const source =
    change?.kind === "rename"
      ? undefined
      : props.draft.keep
        ? { profileId: props.profileId ?? "", revision: props.revision }
        : proxySelection(props.draft);
  const body = libraryWrite(change, name.value, source);
  if (!body) {
    error.value = t("请输入有效的代理名称。");
    return;
  }
  const expected = address(
    change?.kind === "rename" ? change.item.server : props.draft.server,
  );
  if (!expected || (change && recordIndex(library.value, change.item) < 0)) {
    error.value = t("代理库已变更，请重新打开编辑器。");
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    const entry = await api<NamedProxy>(
      change ? "v1/proxies/update" : "v1/proxies/create",
      body,
      controller.signal,
    );
    if (controller.signal.aborted) return;
    if (
      !entry ||
      address(entry.server) !== expected ||
      entry.name !== body.name
    )
      throw new Error(t("代理库已变更，请重新打开编辑器。"));
    if (change) {
      const result = applyLibraryChange(
        library.value,
        change,
        entry,
        selected.value,
      );
      if (!result) throw new Error(t("代理库已变更，请重新打开编辑器。"));
      library.value = result.records;
      if (
        result.migrate &&
        !props.disabled &&
        !validateProxyDraft(props.draft) &&
        address(props.draft.server) === expected
      )
        emit("choose", result.migrate);
      notify(
        change.kind === "rename" ? t("代理已重命名。") : t("代理已替换。"),
      );
      finishStep(entry.id);
    } else {
      library.value = [...library.value, entry];
      // Saving an unchanged profile route shouldn't mark that profile as edited.
      if (!props.draft.keep) emit("choose", entry);
      notify(t("已存入代理库。"));
      close();
    }
  } catch (e) {
    if (!controller.signal.aborted) error.value = (e as Error).message;
  } finally {
    busy.value = false;
    if (error.value) nextTick(focusStep);
  }
}
async function remove() {
  const target = step.value;
  if (
    locked.value ||
    target?.kind !== "delete" ||
    target.item.id === selected.value
  )
    return;
  busy.value = true;
  error.value = "";
  try {
    await api("v1/proxies/delete", { id: target.item.id }, controller.signal);
    if (controller.signal.aborted) return;
    const remaining = library.value.filter((r) => r.id !== target.item.id);
    library.value = remaining;
    if (!remaining.length) close();
    else finishStep();
  } catch (e) {
    if (!controller.signal.aborted) error.value = (e as Error).message;
  } finally {
    busy.value = false;
    if (error.value) nextTick(focusStep);
  }
}
</script>
<template>
  <AButton
    v-if="draft.proxyFields.address.protocol !== 'direct' && !selected"
    :disabled="locked || !available"
    @click="page = 'save'"
  >
    <template #icon><PhBookmarkSimple aria-hidden="true" :size="16" /></template
    >{{ t("存入代理库") }}
  </AButton>
  <AButton v-if="library.length" :disabled="locked" @click="page = 'browse'">{{
    t("管理代理库")
  }}</AButton>
  <Modal
    v-if="page"
    :title="title"
    :busy="busy"
    @keydown.esc="escapeStep"
    @dismiss="dismiss"
  >
    <template v-if="page === 'save' || step">
      <section
        class="dialog-body"
        :tabindex="step && step.kind !== 'rename' ? 0 : undefined"
        :aria-label="title"
      >
        <template v-if="page === 'save' || step?.kind === 'rename'">
          <label for="library-name">{{ t("代理名称") }}</label>
          <AInput
            id="library-name"
            v-model:value="name"
            :maxlength="80"
            :disabled="locked"
            autocomplete="off"
            autofocus
            @keydown.enter.stop="submitOnEnter($event, save)"
          />
          <p class="server" dir="ltr">
            {{ address(step?.item.server ?? draft.server) }}
          </p>
          <p class="hint">
            {{
              step
                ? t("仅修改名称，地址和认证信息保持不变。")
                : t("地址和认证信息立即加密保存。取消编辑不会撤销。")
            }}
          </p>
        </template>
        <template v-else-if="step?.kind === 'replace'">
          <strong
            ><bdi>{{ step.item.name }}</bdi></strong
          >
          <dl class="comparison">
            <div class="previous">
              <dt>{{ t("原地址") }}</dt>
              <dd dir="ltr">{{ address(step.item.server) }}</dd>
            </div>
            <div class="incoming">
              <dt>{{ t("新地址") }}</dt>
              <dd dir="ltr">{{ address(draft.server) }}</dd>
            </div>
          </dl>
          <p>
            {{
              t(
                "当前代理的地址和认证信息将立即覆盖库中配置。已保存的环境不受影响。",
              )
            }}
          </p>
        </template>
        <p v-else-if="step">
          {{
            t("从代理库删除「{name}」？已保存的环境不受影响。", {
              name: step.item.name,
            })
          }}
        </p>
        <p v-if="error" role="alert" class="alert">{{ error }}</p>
      </section>
      <div class="actions">
        <AButton
          :id="step ? 'cancel-proxy-' + step.kind : undefined"
          :disabled="busy"
          @click="dismiss"
          >{{ t("取消") }}</AButton
        >
        <AButton
          v-if="step?.kind === 'delete'"
          danger
          type="primary"
          :disabled="locked || selected === step.item.id"
          :loading="busy"
          @click="remove"
          >{{ t("确认删除") }}</AButton
        >
        <AButton
          v-else-if="step?.kind === 'replace'"
          danger
          type="primary"
          :disabled="locked || !available"
          :loading="busy"
          @click="save"
          >{{ t("确认替换") }}</AButton
        >
        <AButton
          v-else
          type="primary"
          :disabled="!canSaveName"
          :loading="busy"
          @click="save"
          >{{ t("保存") }}</AButton
        >
      </div>
    </template>
    <div v-if="page === 'browse'" v-show="!step" class="library-browse">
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
      <p v-if="!available && !disabled" class="hint">
        {{ t("如需替换，请先填写代理或使用当前环境已保存的代理。") }}
      </p>
      <!-- Keep the hidden list stable while the name input changes. -->
      <ul
        v-memo="[filtered, selected, available, locked, locale]"
        class="library-list"
        tabindex="0"
        :aria-label="t('管理代理库')"
      >
        <li v-for="route in filtered" :key="route.id">
          <div class="route-info">
            <b :id="'library-name-' + route.id"
              ><bdi>{{ route.name }}</bdi></b
            ><PhLockKey
              v-if="route.authenticated"
              :size="14"
              :aria-label="t('已保存认证信息')"
            />
            <p class="server" dir="ltr">{{ address(route.server) }}</p>
          </div>
          <div class="row-actions">
            <AButton
              size="small"
              :disabled="locked || route.id === selected"
              :aria-describedby="'library-name-' + route.id"
              @click="choose(route)"
              >{{ t("选用") }}</AButton
            >
            <AButton
              :id="'library-rename-' + route.id"
              size="small"
              type="text"
              :disabled="locked"
              :aria-label="t('重命名代理')"
              :aria-describedby="'library-name-' + route.id"
              :title="t('重命名代理')"
              @click="begin('rename', route, $event)"
              ><template #icon
                ><PhPencilSimple :size="16" aria-hidden="true" /></template
            ></AButton>
            <AButton
              :id="'library-replace-' + route.id"
              size="small"
              type="text"
              :disabled="locked || !available"
              :aria-label="t('替换代理')"
              :aria-describedby="'library-name-' + route.id"
              :title="t('替换代理')"
              @click="begin('replace', route, $event)"
              ><template #icon
                ><PhSwap :size="16" aria-hidden="true" /></template
            ></AButton>
            <AButton
              size="small"
              danger
              type="text"
              :disabled="locked || route.id === selected"
              :aria-label="t('删除代理')"
              :aria-describedby="'library-name-' + route.id"
              :title="
                route.id === selected ? t('请先切换代理。') : t('删除代理')
              "
              @click="begin('delete', route, $event)"
              ><template #icon
                ><PhTrash :size="16" aria-hidden="true" /></template
            ></AButton>
          </div>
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
.route-info {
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
.route-info :deep(svg) {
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
.row-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}
.dialog-body strong {
  overflow-wrap: anywhere;
}
.comparison {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin: 12px 0;
}
.comparison > div {
  border-radius: var(--co-radius-md);
  padding: 10px 12px;
}
.comparison dt {
  font-size: 12px;
}
.comparison dd {
  margin: 4px 0 0;
  font-weight: 600;
  overflow-wrap: anywhere;
  unicode-bidi: isolate;
}
.previous {
  color: var(--co-warning-text);
  background: var(--co-warning-bg);
  border: 1px solid var(--co-warning-border);
}
.incoming {
  color: var(--co-success-text);
  background: var(--co-success-bg);
  border: 1px solid var(--co-success-border);
}
@media (max-width: 480px) {
  .comparison {
    grid-template-columns: minmax(0, 1fr);
  }
  .library-list li {
    align-items: stretch;
    flex-direction: column;
  }
  .row-actions {
    justify-content: flex-end;
  }
  .row-actions :deep(.ant-btn) {
    min-height: 32px;
    min-width: 32px;
  }
}
</style>
