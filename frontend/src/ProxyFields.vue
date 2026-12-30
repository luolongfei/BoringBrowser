<script setup lang="ts">
// SPDX-License-Identifier: GPL-3.0-only
import { computed, nextTick, ref } from "vue";
import {
  Button as AButton,
  Input as AInput,
  Select as ASelect,
} from "ant-design-vue";
import { PhArrowCounterClockwise, PhCopy, PhInfo } from "@phosphor-icons/vue";
import ProxyLibrary from "./ProxyLibrary.vue";
import type { Env, NamedProxy } from "./api";
import { t } from "./i18n";
import { notify } from "./toasts";
import {
  direct,
  editProxyDraft,
  librarySource,
  selectedProxyId,
  formatProxyServer,
  fourPartProxy,
  hostLiteral,
  newProxyDraft,
  parseProxyPaste,
  parseProxyServer,
  validateProxyDraft,
  type ProxyAddress,
  type ProxyDraft,
  type ProxyIssue,
} from "./proxyFields";

const props = defineProps<{
  selected?: Env;
  draft: ProxyDraft;
  disabled: boolean;
  invalid: string;
  profiles: Env[];
  libraryReady: boolean;
}>();
const library = defineModel<NamedProxy[]>("library", { required: true });
const chosen = computed(() =>
  library.value.find((r) => r.id === selectedProxyId(props.draft)),
);
const emit = defineEmits<{ clearError: [] }>();
const root = ref<HTMLElement>();
const address = computed(() => props.draft.proxyFields.address);
const safeAddress = computed(() => formatProxyServer(address.value));
const copyFallback = ref("");
async function copyAddress() {
  const server = safeAddress.value;
  if (props.disabled || !server || badPaste.value) return;
  try {
    await navigator.clipboard.writeText(server);
    notify(t("已复制代理地址，不含认证信息。"));
  } catch {
    if (server !== safeAddress.value) return;
    copyFallback.value = server;
    await nextTick();
    root.value?.querySelector<HTMLInputElement>("#proxy-copy")?.select();
  }
}
const source = computed(() => props.draft.proxyFields.source);
const missing = computed(() => !!selectedProxyId(props.draft) && !chosen.value);
const isDirect = computed(() => address.value.protocol === "direct");
const savedAuth = computed(
  () =>
    chosen.value?.authenticated ||
    (props.draft.keep &&
      !!props.draft.server &&
      props.selected?.proxy?.authenticated),
);
const errorField = ref("");
const badPaste = computed(() => props.draft.proxyFields.badPaste);
const protocols = computed(() => [
  { label: t("直连"), value: "direct" },
  { label: "HTTP", value: "http" },
  { label: "HTTPS", value: "https" },
  { label: "SOCKS5", value: "socks5" },
]);
const sources = computed(() => {
  const custom = { label: t("自定义代理"), value: "" };
  const options = props.profiles
    .filter(
      (p) =>
        p.id !== props.selected?.id &&
        p.proxy &&
        parseProxyServer(p.proxy.server),
    )
    .map((p) => ({ label: "#" + p.seq + " · " + p.name, value: p.id }));
  const entries = library.value.map((r) => ({
    label: r.name + " · " + r.server,
    value: librarySource(r.id),
  }));
  return [
    custom,
    ...(missing.value
      ? [
          {
            value: source.value,
            label: t("代理已删除，请重新选择。"),
            disabled: true,
          },
        ]
      : []),
    ...(entries.length ? [{ label: t("代理库"), options: entries }] : []),
    ...(options.length ? [{ label: t("复用现有环境的地址"), options }] : []),
  ];
});

function clearError() {
  copyFallback.value = "";
  errorField.value = "";
  emit("clearError");
}
function openWithEnter(event: KeyboardEvent) {
  if (event.key !== "Enter") return;
  if (event.isComposing || event.keyCode === 229) {
    event.stopPropagation();
    return;
  }
  // The Ant input opens the list. Don't let the same key also select a row.
  if ((event.target as HTMLElement).getAttribute("aria-expanded") !== "true") {
    event.preventDefault();
    event.stopPropagation();
  }
}
function update(next: ProxyDraft) {
  if (props.disabled) return;
  Object.assign(props.draft, next);
  clearError();
}
function apply(next: ProxyAddress) {
  update(
    next.protocol === "direct" && !props.selected?.proxy
      ? newProxyDraft()
      : editProxyDraft(next),
  );
}
function chooseLibrary(route: NamedProxy) {
  const address = parseProxyServer(route.server);
  if (address) update(editProxyDraft(address, librarySource(route.id)));
}
function reuse(id: unknown) {
  const entry = library.value.find((r) => librarySource(r.id) === id);
  if (entry) return chooseLibrary(entry);
  if (id === "") {
    if (source.value) apply({ ...direct(), protocol: address.value.protocol });
    return;
  }
  const profile = props.profiles.find(
    (p) => p.id === id && p.id !== props.selected?.id,
  );
  if (!profile?.proxy) return;
  const next = parseProxyServer(profile.proxy.server);
  if (next) update(editProxyDraft(next, profile.id));
}
function restore() {
  const server = props.selected?.proxy?.server;
  if (server) update(newProxyDraft(server));
}
function protocol(value: unknown) {
  if (value === "direct") apply(direct());
  else if (value === "http" || value === "https" || value === "socks5")
    apply({ ...address.value, protocol: value });
}
function host(event: Event) {
  const input = event.target as HTMLInputElement;
  const value = input.value;
  if (value.includes("@") || value.includes("://") || fourPartProxy(value)) {
    importAddress(value);
    input.value = address.value.host;
    return;
  }
  const next = { ...address.value, host: value };
  if (value && isDirect.value) next.protocol = "http";
  apply(next);
}
function credential(field: "user" | "pass", value: string) {
  if (props.disabled || isDirect.value) return;
  props.draft.keep = false;
  if (selectedProxyId(props.draft)) props.draft.proxyFields.source = "";
  props.draft[field] = value;
  clearError();
}
function importAddress(text: string) {
  if (props.disabled) return;
  const parsed = parseProxyPaste(text, address.value.protocol);
  if (parsed) update({ ...editProxyDraft(parsed.address), ...parsed.draft });
  else {
    if (isDirect.value) apply({ ...direct(), protocol: "http" });
    else clearError();
    props.draft.proxyFields.badPaste = true;
  }
}
function paste(event: ClipboardEvent | DragEvent) {
  const data =
    "clipboardData" in event ? event.clipboardData : event.dataTransfer;
  const text = data?.getData("text/plain");
  // A plain host can be inserted at the cursor. Never render a pasted URI with userinfo.
  if (text && hostLiteral(text)) return;
  event.preventDefault();
  if (text) importAddress(text);
}
function state(id: ProxyIssue["field"]) {
  const invalid =
    (badPaste.value ? "server" : errorField.value || props.invalid) === id;
  return {
    "aria-invalid": invalid,
    "aria-describedby": invalid
      ? badPaste.value
        ? "proxy-paste-error"
        : "editor-error"
      : "proxy-help",
  };
}
function validate(): string {
  if (missing.value) {
    nextTick(() =>
      root.value?.querySelector<HTMLElement>("#proxy-source")?.focus(),
    );
    return "代理已删除，请重新选择。";
  }
  const issue = validateProxyDraft(props.draft);
  errorField.value = issue?.field ?? "";
  if (issue) {
    nextTick(() =>
      root.value?.querySelector<HTMLElement>("#" + issue.field)?.focus(),
    );
    return issue.message;
  }
  return "";
}
defineExpose({ validate });
</script>

<template>
  <div ref="root" class="fields proxy-fields">
    <div class="preference">
      <label for="proxy-source">{{ t("代理来源") }}</label>
      <ASelect
        id="proxy-source"
        :value="source"
        :options="sources"
        :disabled="disabled"
        show-search
        option-filter-prop="label"
        @input-key-down="openWithEnter"
        @change="reuse"
      />
    </div>
    <div class="preference">
      <label for="proxy-protocol">{{ t("代理类型") }}</label>
      <ASelect
        id="proxy-protocol"
        :value="address.protocol"
        :options="protocols"
        :disabled="disabled"
        @input-key-down="openWithEnter"
        @change="protocol"
      />
    </div>
    <div class="preference">
      <label for="server">{{ t("主机或 IP 地址") }}</label>
      <AInput
        id="server"
        v-bind="state('server')"
        :value="address.host"
        :disabled="disabled"
        autocomplete="off"
        spellcheck="false"
        autocapitalize="none"
        :placeholder="t('输入主机名或粘贴代理地址')"
        @input="host"
        @paste="paste"
        @drop="paste"
      />
    </div>
    <div class="preference">
      <label for="proxy-port">{{ t("端口") }}</label>
      <AInput
        id="proxy-port"
        v-bind="state('proxy-port')"
        inputmode="numeric"
        autocomplete="off"
        placeholder="1–65535"
        :disabled="disabled || isDirect"
        :value="address.port"
        @update:value="apply({ ...address, port: $event })"
      />
    </div>
    <template v-if="!isDirect">
      <div class="preference">
        <label for="user">{{ t("代理用户名") }}</label>
        <AInput
          id="user"
          v-bind="state('user')"
          :value="draft.user"
          :disabled="disabled"
          :placeholder="savedAuth ? t('已保存') : ''"
          autocomplete="off"
          autocapitalize="none"
          spellcheck="false"
          @update:value="credential('user', $event)"
        />
      </div>
      <div class="preference">
        <label for="pass">{{ t("代理密码") }}</label>
        <AInput
          id="pass"
          v-bind="state('pass')"
          type="password"
          :value="draft.pass"
          :disabled="disabled"
          :placeholder="savedAuth ? t('已保存') : ''"
          autocomplete="new-password"
          @update:value="credential('pass', $event)"
        />
      </div>
    </template>
    <p v-if="badPaste" id="proxy-paste-error" class="full alert" role="alert">
      {{ t("代理地址格式无效，请检查协议、主机和端口。") }}
      <AButton
        html-type="button"
        size="small"
        type="link"
        :disabled="disabled"
        @click="
          draft.proxyFields.badPaste = false;
          clearError();
        "
        >{{ t("关闭") }}</AButton
      >
    </p>
    <p id="proxy-help" class="full proxy-help">
      <PhInfo aria-hidden="true" :size="15" />
      <span v-if="missing">{{ t("代理已删除，请重新选择。") }}</span>
      <span v-else-if="chosen">{{
        t("保存环境时会复制代理配置，后续互不影响。")
      }}</span>
      <span v-else-if="savedAuth">{{
        t("已保存认证信息。更换代理时请重新输入用户名和密码。")
      }}</span>
      <span v-else-if="source">{{
        t("只复制代理地址，请单独填写认证信息。")
      }}</span>
      <span v-else-if="isDirect">{{
        t("可粘贴主机和端口，未指定协议时使用 HTTP。")
      }}</span>
      <span v-else>{{
        t("输入 IPv6 地址时可省略方括号。用户名和密码需同时填写。")
      }}</span>
    </p>
    <div class="full proxy-actions">
      <slot name="check" />
      <AButton
        v-if="!isDirect"
        :disabled="disabled || !safeAddress || badPaste"
        html-type="button"
        :aria-label="t('复制代理地址')"
        :title="t('复制代理地址')"
        @click="copyAddress"
      >
        <template #icon><PhCopy aria-hidden="true" :size="16" /></template>
      </AButton>
      <ProxyLibrary
        v-model="library"
        :profile-id="selected?.id"
        :revision="selected?.revision"
        :draft="draft"
        :disabled="disabled || !libraryReady"
        @choose="chooseLibrary"
      />
      <AButton
        v-if="selected?.proxy && !draft.keep"
        type="link"
        size="small"
        html-type="button"
        :disabled="disabled"
        @click="restore"
      >
        <template #icon
          ><PhArrowCounterClockwise aria-hidden="true"
        /></template>
        {{ t("恢复已保存的代理") }}
      </AButton>
      <AButton
        v-if="savedAuth"
        type="link"
        size="small"
        html-type="button"
        :disabled="disabled"
        @click="apply(address)"
        >{{ t("移除认证信息") }}</AButton
      >
      <AButton
        v-if="!isDirect"
        type="link"
        size="small"
        html-type="button"
        danger
        :disabled="disabled"
        @click="apply(direct())"
        >{{ t("清空代理") }}</AButton
      >
    </div>
    <label
      v-if="copyFallback && copyFallback === safeAddress"
      class="full preference"
      for="proxy-copy"
    >
      {{ t("请手动复制代理地址。") }}
      <AInput id="proxy-copy" :value="copyFallback" readonly />
    </label>
  </div>
</template>

<style scoped>
.proxy-fields {
  gap: 14px 16px;
}
.preference {
  align-content: start;
  gap: 6px;
  grid-template-columns: minmax(0, 1fr);
}
.preference label {
  font-size: 12.5px;
  line-height: 1.4;
}
.preference .ant-select {
  width: 100%;
}
.preference [aria-invalid="true"] {
  border-color: var(--co-danger) !important;
  box-shadow: 0 0 0 3px var(--co-danger-bg) !important;
}
.proxy-help,
.proxy-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}
.proxy-help {
  color: var(--co-secondary-text);
  font-size: 12.5px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.proxy-help svg {
  color: var(--co-accent);
}
.proxy-actions {
  flex-wrap: wrap;
  gap: 6px 12px;
}
.proxy-actions:empty {
  display: none;
}
.proxy-actions button {
  padding-inline: 0;
  white-space: normal;
  height: auto;
}
.proxy-actions .ant-btn-dangerous {
  margin-inline-start: auto;
}
@media (max-width: 680px) {
  .proxy-fields {
    gap: 12px;
  }
}
</style>
