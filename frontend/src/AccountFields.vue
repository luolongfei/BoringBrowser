<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import { submitOnEnter } from "./keyboard";
import { ref, nextTick, onBeforeUnmount, onMounted } from "vue";
import {
  Button as AButton,
  Checkbox as ACheckbox,
  Input as AInput,
  InputPassword as AInputPassword,
} from "ant-design-vue";
import { PhLockKey } from "@phosphor-icons/vue";
import { api, type Env, type Account } from "./api";
import { t } from "./i18n";
import Modal from "./Modal.vue";

const props = defineProps<{
  selected?: Env;
  draft: {
    account: Account;
    accountMode: "keep" | "replace" | "clear";
    checkUsername: boolean;
  };
  disabled: boolean;
  invalid: boolean;
}>();
const emit = defineEmits<{ keep: []; confirmCheck: [password: string] }>();
const accountState = ref<HTMLElement>();
const challenge = ref<"reveal" | "save">();
const password = ref("");
const waiting = ref(false);
const error = ref("");
const revealed = ref<Account>();
let controller: AbortController | undefined;
let lockTimer: number | undefined;
function lock() {
  window.clearTimeout(lockTimer);
  revealed.value = undefined;
}
function onVisibilityChange() {
  if (document.hidden) {
    lock();
    cancel();
  }
}
onMounted(() =>
  document.addEventListener("visibilitychange", onVisibilityChange),
);
onBeforeUnmount(() => {
  document.removeEventListener("visibilitychange", onVisibilityChange);
  lock();
});
function cancel() {
  challenge.value = undefined;
  error.value = password.value = "";
  controller?.abort();
}
onBeforeUnmount(cancel);
function edit(mode: "replace" | "keep" | "clear") {
  if (props.disabled) return;
  const restoring = mode === "keep" && props.draft.accountMode === "replace";
  lock();
  props.draft.checkUsername = false;
  props.draft.account = {};
  props.draft.accountMode = mode;
  if (restoring) {
    emit("keep");
    nextTick(() => {
      if (document.activeElement === document.body)
        accountState.value
          ?.querySelector<HTMLButtonElement>(".replace-account")
          ?.focus();
    });
  }
}
function verifySave() {
  if (props.disabled || waiting.value || challenge.value || document.hidden)
    return;
  lock();
  cancel();
  challenge.value = "save";
}
defineExpose({ verifySave });
function confirm() {
  if (
    !challenge.value ||
    waiting.value ||
    !password.value ||
    document.hidden ||
    props.disabled
  )
    return;
  if (challenge.value === "reveal") return unlock();
  const entered = password.value;
  cancel();
  emit("confirmCheck", entered);
}
async function unlock() {
  if (waiting.value || !password.value || !props.selected) return;
  waiting.value = true;
  error.value = "";
  controller = new AbortController();
  const { signal } = controller;
  try {
    const info = await api<Account>(
      "v1/environments/account",
      { id: props.selected.id, password: password.value },
      signal,
    );
    if (!signal.aborted) {
      revealed.value = info;
      lockTimer = window.setTimeout(lock, 60000);
      challenge.value = undefined;
    }
  } catch (e) {
    if (!signal.aborted) error.value = (e as Error).message;
  } finally {
    password.value = "";
    waiting.value = false;
  }
}
</script>
<template>
  <div
    v-if="selected?.hasAccount && draft.accountMode !== 'replace'"
    ref="accountState"
    class="account-state full"
  >
    <div class="account-controls">
      <span
        ><PhLockKey :size="16" aria-hidden="true" />{{
          draft.accountMode === "clear"
            ? t("保存后移除账号")
            : t("已加密保存平台账号")
        }}</span
      >
      <AButton
        v-if="draft.accountMode === 'clear'"
        size="small"
        @click="edit('keep')"
        >{{ t("撤销移除") }}</AButton
      >
      <template v-else>
        <AButton
          size="small"
          @click="revealed ? lock() : (challenge = 'reveal')"
          >{{ revealed ? t("隐藏敏感信息") : t("查看账号") }}</AButton
        >
        <AButton
          class="replace-account"
          size="small"
          @click="edit('replace')"
          >{{ t("替换账号") }}</AButton
        >
        <AButton size="small" danger @click="edit('clear')">{{
          t("移除账号")
        }}</AButton>
      </template>
    </div>
    <div class="fields" v-if="revealed" data-account-reveal>
      <div class="preference">
        <label for="saved-username">{{ t("平台用户名") }}</label><AInput
          id="saved-username"
          readonly
          :value="revealed.username"
          autocomplete="off"
        />
      </div>
      <div class="preference">
        <label for="saved-password">{{ t("平台密码") }}</label><AInputPassword
          id="saved-password"
          readonly
          :value="revealed.password"
          autocomplete="off"
        />
      </div>
      <div class="preference full">
        <label for="saved-totp">{{ t("2FA 密钥") }}</label><AInputPassword
          id="saved-totp"
          readonly
          :value="revealed.totpSecret"
          autocomplete="off"
        />
      </div>
    </div>
  </div>
  <template v-else>
    <div class="preference">
      <label for="platform-user">{{ t("平台用户名") }}</label>
      <AInput
        id="platform-user"
        :aria-invalid="invalid"
        :aria-describedby="invalid ? 'editor-error' : undefined"
        autocomplete="off"
        :maxlength="1024"
        :value="draft.account.username"
        @update:value="
          (value: string) => {
            draft.account.username = value;
            if (!value?.trim()) draft.checkUsername = false;
          }
        "
      />
      <ACheckbox
        id="check-username"
        v-model:checked="draft.checkUsername"
        :disabled="disabled || !draft.account.username?.trim()"
        >{{ t("保存时检查用户名是否重复") }}</ACheckbox
      >
    </div>
    <div class="preference">
      <label for="platform-password">{{ t("平台密码") }}</label>
      <AInputPassword
        id="platform-password"
        :maxlength="1024"
        autocomplete="new-password"
        v-model:value="draft.account.password"
      />
    </div>
    <div class="preference full">
      <label for="platform-totp">{{ t("2FA 密钥") }}</label>
      <AInputPassword
        id="platform-totp"
        autocomplete="new-password"
        :maxlength="1024"
        v-model:value="draft.account.totpSecret"
      />
      <small>{{
        draft.accountMode === "replace"
          ? t("替换整个账号。留空的字段不会保留原值。")
          : t("本地加密保存，仅管理员验证后可查看。不会自动登录。")
      }}</small>
      <AButton v-if="selected?.hasAccount" size="small" @click="edit('keep')">{{
        t("保留原账号")
      }}</AButton>
    </div>
  </template>
  <Modal v-if="challenge" :title="t('验证管理员身份')" @dismiss="cancel">
    <section class="dialog-body">
      <p v-if="challenge === 'save'">
        {{ t("检查所有分组和平台，区分大小写。发现同名时不会保存。") }}
      </p>
      <label for="verify-account">{{ t("管理员密码") }}</label>
      <AInputPassword
        id="verify-account"
        v-model:value="password"
        autofocus
        autocomplete="off"
        :disabled="waiting"
        @keydown.enter.stop="submitOnEnter($event, confirm)"
      />
      <p class="alert" role="alert" v-if="error">{{ error }}</p>
    </section>
    <div class="actions">
      <AButton @click="cancel">{{ t("取消") }}</AButton>
      <AButton
        type="primary"
        :loading="waiting"
        :disabled="!password"
        @click="confirm"
        >{{ challenge === "save" ? t("检查并保存") : t("查看账号") }}</AButton
      >
    </div>
  </Modal>
</template>
<style scoped>
.account-state,
.preference {
  display: grid;
  gap: 6px;
  min-width: 0;
  align-content: start;
}
.account-state {
  gap: 14px;
}
.account-controls,
.account-controls span {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.account-controls span {
  margin-inline-end: auto;
  color: var(--co-secondary-text);
  font-size: 13px;
}
.preference label {
  font-weight: 500;
  line-height: 1.4;
  color: var(--co-secondary-text);
  font-size: 13px;
}
.preference small {
  color: var(--co-secondary-text);
}
.preference :is(.ant-input, .ant-input-affix-wrapper) {
  height: 38px;
}
.preference .ant-input-affix-wrapper :deep(input) {
  height: auto;
}
.preference button {
  justify-self: start;
}
.fields {
  gap: 14px;
}
</style>
