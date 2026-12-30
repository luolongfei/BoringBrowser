<script setup lang="ts">
import { computed, nextTick, ref } from "vue";
import {
  PhShuffle,
  PhCheckCircle,
  PhInfo,
  PhWarningCircle,
} from "@phosphor-icons/vue";
import {
  api,
  ApiError,
  modes,
  policies,
  type Env,
  type Group,
  type Mode,
  type Policy,
  type WebPreferences,
} from "./api";
import { themeOptions } from "./appearance";
import Modal from "./Modal.vue";

const props = defineProps<{ selected?: Env; groups: Group[]; group: string }>();
const emit = defineEmits<{ dismiss: []; saved: [] }>();
const loading = ref(false),
  error = ref(""),
  invalid = ref("");
function preferences(e?: Env): WebPreferences {
  return {
    locale: e?.locale ?? "",
    timezoneId: e?.timezoneId ?? "",
    colorScheme: e?.colorScheme ?? "system",
    reducedMotion: e?.reducedMotion ?? "system",
  };
}
const preferenceErrors: Record<string, keyof WebPreferences> = {
  invalid_locale: "locale",
  invalid_timezone: "timezoneId",
  invalid_color_scheme: "colorScheme",
  invalid_reduced_motion: "reducedMotion",
  invalid_preferences: "locale",
};

function makeDraft(e?: Env) {
  return {
    ...preferences(e),
    name: e?.name || "",
    groupId: e?.groupId || props.group || "default",
    mode: e?.mode ?? ("persistent" as Mode),
    policy: e?.policy ?? ("auto" as Policy),
    remark: e?.remark || "",
    urls: e?.urls.join("\n") || "",
    server: e?.proxy?.server || "",
    user: "",
    pass: "",
    size: e ? [...e.size] : [1280, 720],
    keep: true,
  };
}
const draft = ref(makeDraft(props.selected));
const tabs = ["基础设置", "代理设置", "窗口尺寸", "网页偏好"] as const;
const tab = ref<(typeof tabs)[number]>("基础设置");
const commonZones = [
  "UTC",
  "Asia/Shanghai",
  "Asia/Tokyo",
  "Europe/London",
  "America/New_York",
];
const allZones = computed(() =>
  Intl.supportedValuesOf
    ? ["UTC", ...Intl.supportedValuesOf("timeZone")]
    : commonZones,
);
const timeZones = computed(() => {
  const query = draft.value.timezoneId.trim().toLowerCase();
  if (!query) return commonZones;
  return allZones.value
    .filter((zone) => zone.toLowerCase().includes(query))
    .slice(0, 20);
});
const effective = computed(() =>
  draft.value.policy === "auto"
    ? draft.value.mode === "temporary"
      ? "random"
      : "fixed"
    : draft.value.policy,
);

async function report(message: string, index?: number, field?: string) {
  if (index !== undefined) tab.value = tabs[index];
  error.value = message;
  invalid.value = field || "";
  await nextTick();
  document.getElementById(field || "editor-error")?.focus();
}
function clearError() {
  error.value = invalid.value = "";
}
async function randomize() {
  if (loading.value) return;
  clearError();
  loading.value = true;
  try {
    draft.value.size = (await api<{ size: number[] }>("v1/preview")).size;
  } catch (err) {
    await report((err as Error).message);
  } finally {
    loading.value = false;
  }
}
async function save() {
  if (loading.value) return;
  clearError();
  const {
    name,
    groupId,
    policy,
    mode,
    size,
    remark,
    urls,
    server,
    user,
    pass,
    keep,
  } = draft.value;
  const addresses = urls.trim() ? urls.trim().split(/\s+/) : [];
  if (!name.trim()) return report("请填写环境名称。", 0, "env-name");
  if (addresses.length > 12)
    return report("最多填写 12 个启动网址。", 0, "urls");
  if (!server.trim() && (user || pass))
    return report("请填写代理地址，或移除用户名和密码。", 1, "server");
  if (Boolean(user) !== Boolean(pass))
    return report(
      new ApiError("invalid_proxy_credentials").message,
      1,
      user ? "pass" : "user",
    );
  const bad = size.findIndex(
    (n) => !Number.isInteger(n) || n < 320 || n > 4096,
  );
  if (bad >= 0)
    return report(
      new ApiError("invalid_size").message,
      2,
      bad === 0 ? "width" : "height",
    );
  const fields: Record<string, unknown> = {
    name: name.trim(),
    groupId,
    policy,
    mode,
    size,
    remark,
    urls: addresses,
  };
  if (props.selected) fields.id = props.selected.id;
  // Omit untouched preferences, including defaults absent on older profiles.
  const saved = preferences(props.selected);
  for (const key of Object.keys(saved) as (keyof WebPreferences)[]) {
    const value = draft.value[key].trim();
    if (!props.selected || value !== saved[key]) fields[key] = value;
  }
  if (!keep || !props.selected?.proxy)
    fields.proxy = server.trim()
      ? { server: server.trim(), username: user, password: pass }
      : null;

  loading.value = true;
  try {
    await api(
      "v1/environments/" + (props.selected ? "edit" : "create"),
      fields,
    );
    emit("saved");
  } catch (err) {
    if (err instanceof ApiError) {
      if (preferenceErrors[err.code])
        return report(err.message, 3, preferenceErrors[err.code]);
      if (err.code === "invalid_url") return report(err.message, 0, "urls");
      if (
        err.code === "invalid_proxy" ||
        err.code === "invalid_proxy_credentials"
      )
        return report(
          err.message,
          1,
          err.code === "invalid_proxy" ? "server" : "user",
        );
      if (err.code === "group_forbidden")
        return report(err.message, 0, "env-group");
    }
    await report((err as Error).message);
  } finally {
    loading.value = false;
  }
}
</script>
<template>
  <Modal
    class="editor"
    :title="selected ? '编辑环境' : '新建环境'"
    :busy="loading"
    @dismiss="emit('dismiss')"
  >
    <form @submit.prevent="save" @input="clearError" novalidate>
      <nav class="tabs segmented" aria-label="环境设置">
        <button
          type="button"
          v-for="n in tabs"
          :key="n"
          :aria-pressed="tab === n"
          @click="tab = n"
        >
          {{ n }}
        </button>
      </nav>
      <p
        v-if="error"
        id="editor-error"
        tabindex="-1"
        class="alert"
        role="alert"
      >
        <PhWarningCircle />{{ error }}
      </p>
      <div class="fields" v-if="tab === '基础设置'">
        <label
          >环境名称<input
            id="env-name"
            :aria-invalid="invalid === 'env-name'"
            :aria-describedby="
              invalid === 'env-name' ? 'editor-error' : undefined
            "
            autofocus
            v-model="draft.name"
            placeholder="例如，网页回归测试"
            maxlength="100"
            required
        /></label>
        <label
          >分组<select
            v-model="draft.groupId"
            id="env-group"
            :aria-invalid="invalid === 'env-group'"
            :aria-describedby="
              invalid === 'env-group' ? 'editor-error' : undefined
            "
          >
            <option v-for="g in groups" :key="g.id" :value="g.id">
              {{ g.groupName }}
            </option>
          </select></label
        >
        <label class="full"
          >生命周期<select v-model="draft.mode">
            <option v-for="(name, k) in modes" :value="k" :key="k">
              {{ name }}
            </option>
          </select></label
        >
        <label class="full"
          >启动网址<textarea
            rows="3"
            v-model="draft.urls"
            id="urls"
            :aria-invalid="invalid === 'urls'"
            :aria-describedby="invalid === 'urls' ? 'editor-error' : undefined"
            placeholder="每行一个 HTTP 或 HTTPS 网址，最多 12 个"
          ></textarea>
        </label>
        <label class="full"
          >备注<textarea
            v-model="draft.remark"
            maxlength="4096"
            rows="2"
          ></textarea>
        </label>
      </div>
      <div class="fields" v-else-if="tab === '代理设置'">
        <label class="full"
          >代理地址<input
            v-model="draft.server"
            id="server"
            :aria-invalid="invalid === 'server'"
            :aria-describedby="
              invalid === 'server' ? 'editor-error' : undefined
            "
            @input="draft.keep = false"
            placeholder="http://host:port 或 socks5://host:port"
        /></label>
        <label
          >代理用户名<input
            v-model="draft.user"
            id="user"
            :aria-invalid="invalid === 'user'"
            :aria-describedby="invalid === 'user' ? 'editor-error' : undefined"
            autocomplete="off"
            @input="draft.keep = false"
        /></label>
        <label
          >代理密码<input
            v-model="draft.pass"
            id="pass"
            :aria-invalid="invalid === 'pass'"
            :aria-describedby="invalid === 'pass' ? 'editor-error' : undefined"
            type="password"
            autocomplete="new-password"
            @input="draft.keep = false"
        /></label>
        <p class="full note">
          <PhInfo />{{
            selected?.proxy?.authenticated && draft.keep
              ? "已保存认证信息。更换代理时请重新输入用户名和密码。"
              : "代理地址留空时直连。用户名和密码需同时填写。"
          }}
        </p>
      </div>
      <div v-else-if="tab === '网页偏好'" class="fields">
        <label for="locale"
          >语言和地区
          <input
            id="locale"
            :aria-invalid="invalid === 'locale'"
            :aria-describedby="
              invalid === 'locale' ? 'editor-error' : 'region-help'
            "
            v-model="draft.locale"
            list="locales"
            autocomplete="off"
            autocapitalize="none"
            spellcheck="false"
            placeholder="如 zh-CN 或 en-US"
          />
        </label>
        <datalist id="locales">
          <option value="zh-CN">简体中文</option>
          <option value="zh-TW">繁体中文</option>
          <option value="en-US">英语（美国）</option>
          <option value="en-GB">英语（英国）</option>
          <option value="ja-JP">日语</option>
          <option value="ko-KR">韩语</option>
          <option value="fr-FR">法语</option>
          <option value="de-DE">德语</option>
        </datalist>
        <label for="timezoneId"
          >时区（IANA）
          <input
            id="timezoneId"
            :aria-invalid="invalid === 'timezoneId'"
            :aria-describedby="
              invalid === 'timezoneId' ? 'editor-error' : 'region-help'
            "
            v-model="draft.timezoneId"
            list="time-zones"
            maxlength="128"
            autocomplete="off"
            autocapitalize="none"
            spellcheck="false"
            placeholder="如 Asia/Shanghai"
          />
        </label>
        <datalist id="time-zones">
          <option v-for="zone in timeZones" :key="zone" :value="zone" />
        </datalist>
        <div class="preference">
          <label for="colorScheme">网页配色</label>
          <select
            id="colorScheme"
            :aria-invalid="invalid === 'colorScheme'"
            :aria-describedby="
              invalid === 'colorScheme' ? 'editor-error' : undefined
            "
            v-model="draft.colorScheme"
          >
            <option
              v-for="[value, label] in themeOptions"
              :key="value"
              :value="value"
            >
              {{ label }}
            </option>
          </select>
        </div>
        <div class="preference">
          <label for="reducedMotion">动态效果</label>
          <select
            id="reducedMotion"
            :aria-invalid="invalid === 'reducedMotion'"
            :aria-describedby="
              invalid === 'reducedMotion' ? 'editor-error' : undefined
            "
            v-model="draft.reducedMotion"
          >
            <option value="system">跟随系统</option>
            <option value="reduce">减少动态效果</option>
            <option value="no-preference">无偏好</option>
          </select>
        </div>
        <p id="region-help" class="note full">
          <PhInfo />留空时跟随浏览器所在系统，下次启动生效。
        </p>
        <button
          type="button"
          class="soft full"
          @click="Object.assign(draft, preferences())"
        >
          恢复网页偏好默认值
        </button>
      </div>
      <div v-else class="fields">
        <label class="full"
          >启动策略<select v-model="draft.policy">
            <option v-for="(name, k) in policies" :value="k" :key="k">
              {{ name }}
            </option>
          </select></label
        >
        <p class="note full">
          <PhCheckCircle />{{ modes[draft.mode] }} ·
          {{ policies[effective] }}。只调整测试视口。
        </p>
        <label
          >固定宽度（px）<input
            type="number"
            min="320"
            max="4096"
            v-model.number="draft.size[0]"
            id="width"
            :aria-invalid="invalid === 'width'"
            :aria-describedby="
              invalid === 'width' ? 'editor-error' : undefined
            " /></label
        ><label
          >固定高度（px）<input
            type="number"
            min="320"
            max="4096"
            v-model.number="draft.size[1]"
            id="height"
            :aria-invalid="invalid === 'height'"
            :aria-describedby="
              invalid === 'height' ? 'editor-error' : undefined
            "
        /></label>
        <button
          class="soft full"
          type="button"
          :disabled="loading"
          @click="randomize"
        >
          <PhShuffle />一键随机生成窗口尺寸
        </button>
        <p class="full">
          固定模式使用此尺寸。随机模式在启动时选择尺寸，重连时保持不变。
        </p>
      </div>
      <div class="actions">
        <button
          type="button"
          class="soft"
          :disabled="loading"
          @click="emit('dismiss')"
        >
          取消
        </button>
        <button class="primary" :disabled="loading" type="submit">
          保存环境
        </button>
      </div>
    </form>
  </Modal>
</template>
