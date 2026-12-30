<!-- SPDX-License-Identifier: GPL-3.0-only -->
<script setup lang="ts">
import { computed } from "vue";
import { PhFolderSimple } from "@phosphor-icons/vue";
import {
  modes,
  policies,
  proxyServer,
  type Env,
  type WebPreferences,
} from "./api";
import { t } from "./i18n";
import ResourceUsage from "./ResourceUsage.vue";
const props = defineProps<{ env: Env }>();

function preferences(config: Partial<WebPreferences>) {
  return [
    config.locale || t("跟随系统"),
    config.timezoneId || t("跟随系统"),
    t(
      config.colorScheme === "light"
        ? "浅色"
        : config.colorScheme === "dark"
          ? "深色"
          : "跟随系统",
    ),
    t(
      config.reducedMotion === "reduce"
        ? "减少动态效果"
        : config.reducedMotion === "no-preference"
          ? "无偏好"
          : "跟随系统",
    ),
  ];
}
function browsing(options: Env["browsing"]) {
  const labels: Record<string, string> = {
    blockImages: options?.imageLimitKiB
      ? t("拦截 ≥ {n} KiB 的图片", { n: options.imageLimitKiB })
      : t("禁止加载图片"),
    blockMedia: t("禁止音视频请求"),
    muteAudio: t("静音"),
    blockTranslation: t("禁止翻译提示"),
    blockPasswordPrompt: t("禁止保存密码弹窗"),
    blockNotifications: t("禁止消息通知"),
    blockClipboardRead: t("禁止读取剪贴板"),
    limitAutoplay: t("限制有声自动播放"),
    blockClipboard: t("禁止读写剪贴板"),
    blockLocation: t("禁止获取位置"),
    blockCamera: t("禁止使用摄像头"),
    blockMicrophone: t("禁止使用麦克风"),
    doNotTrack: t("发送 Do Not Track 请求"),
    disableGpu: t("禁用硬件加速"),
    memorySaver: t("省内存模式"),
    diskCacheMiB: t("磁盘缓存建议 {n} MiB", { n: options?.diskCacheMiB ?? 0 }),
  };
  return (
    Object.keys(labels)
      .filter((key) => options?.[key])
      .map((key) => labels[key])
      .join(" · ") || t("默认设置")
  );
}
const startup = computed(() => {
  const settings = props.env.startup;
  const temporary = props.env.mode === "temporary";
  return [
    settings?.showHome && t("显示本地工作台"),
    settings?.requireNetwork && t("网络不通时停止启动"),
    !temporary && settings?.restoreTabs && t("恢复上次标签页"),
    !temporary && settings?.clearHistory && t("清除浏览历史"),
    settings?.clearCookies && t("清除 Cookie"),
    !temporary &&
      settings?.cache &&
      settings.cache !== "keep" &&
      t("启动时清理缓存") +
        " · " +
        (settings.cache === "all" ? t("资源及扩展包缓存") : t("仅资源缓存")),
    settings?.waitMs && t("占用时等待（秒）") + " · " + settings.waitMs / 1000,
    settings?.windowSize &&
      t("桌面窗口尺寸") + " · " + settings.windowSize.join(" × ") + " px",
    props.env.pendingCookieCount &&
      t("待导入 {n} 条 Cookie，内容已隐藏。", {
        n: props.env.pendingCookieCount,
      }),
  ].filter(Boolean);
});
const fields = computed(() => {
  const e = props.env;
  const active = e.instance;
  const titles = [
    t("生命周期"),
    t("启动策略"),
    t("测试视口"),
    t("代理"),
    t("语言和地区"),
    t("时区（IANA）"),
    t("网页配色"),
    t("动态效果"),
    t("常用设置"),
  ];
  const stored = [
    t(modes[e.mode]),
    t(policies[e.policy]),
    e.size.join(" × "),
    e.proxy?.server || t("直连"),
    ...preferences(e),
    browsing(e.browsing),
  ];
  const current = active
    ? [
        t(modes[active.mode]),
        t(policies[active.policy]),
        active.headed ? t("跟随窗口") : active.size.join(" × "),
        proxyServer(e) || t("直连"),
        ...preferences(active.preferences),
        browsing(active.browsing),
      ]
    : [];
  return titles.map((label, i) => ({
    label,
    stored: stored[i],
    current: current[i],
  }));
});
</script>
<template>
  <div class="details">
    <div>
      <h3>{{ env.name }}</h3>
      <div class="profile-group">
        <PhFolderSimple :size="16" /> {{ env.groupName }} <span>·</span> #{{
          env.seq
        }}
      </div>
    </div>
    <dl>
      <dt>{{ t("环境 ID") }}</dt>
      <dd>
        <code>{{ env.id }}</code>
      </dd>
    </dl>
    <dl v-if="env.platform">
      <dt>{{ t("平台") }}</dt>
      <dd>{{ env.platform }}</dd>
    </dl>
    <dl v-if="env.tagNames?.length">
      <dt>{{ t("标签") }}</dt>
      <dd>{{ env.tagNames.join(" · ") }}</dd>
    </dl>
    <ResourceUsage
      v-if="
        env.instance?.instanceId &&
        ['running', 'pause_requested', 'paused'].includes(env.instance.state)
      "
      :key="env.id + ':' + env.instance.instanceId"
      :id="env.id"
      :instance-id="env.instance.instanceId"
    />
    <div class="settings">
      <table>
        <thead>
          <tr>
            <th scope="col">{{ t("环境设置") }}</th>
            <th scope="col">{{ t("已保存的配置") }}</th>
            <th scope="col" v-if="env.instance">{{ t("本次启动") }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="field in fields" :key="field.label">
            <th scope="row">{{ field.label }}</th>
            <td>{{ field.stored }}</td>
            <td
              v-if="env.instance"
              :class="{ changed: field.current !== field.stored }"
            >
              {{ field.current }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <dl v-if="startup.length">
      <dt>{{ t("启动与清理") }}</dt>
      <dd v-for="(action, index) in startup" :key="index">{{ action }}</dd>
    </dl>
    <dl v-if="env.urls.length">
      <dt>{{ t("启动网址") }}</dt>
      <dd v-for="(url, i) in env.urls" :key="i">
        <code>{{ url }}</code>
      </dd>
    </dl>
    <dl v-if="env.remark">
      <dt>{{ t("备注") }}</dt>
      <dd>{{ env.remark }}</dd>
    </dl>
  </div>
</template>
<style scoped>
.details {
  display: grid;
  gap: 18px;
  overflow-wrap: anywhere;
  padding: 6px 0;
}
h3 {
  font-size: 20px;
  line-height: 1.4;
  font-weight: 650;
}
.profile-group {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--co-secondary-text);
  margin-top: 6px;
}
dl,
dt,
dd {
  margin: 0;
}
dt {
  color: var(--co-muted);
  font-size: 12.5px;
  margin-bottom: 4px;
}
dd {
  white-space: pre-wrap;
}
code {
  font-family: var(--co-font-mono);
  font-size: 13px;
}
.settings {
  border: 1px solid var(--co-border-secondary);
  border-radius: var(--co-radius-md);
  overflow: hidden;
}
table {
  table-layout: fixed;
  white-space: normal;
}
table :is(th, td) {
  text-align: left;
  padding: 10px 13px;
}
tbody th {
  background: none;
  color: var(--co-secondary-text);
  border-top: 1px solid var(--co-border-secondary);
}
th:first-child {
  width: 28%;
}
.changed {
  color: var(--co-accent-strong);
  font-weight: 600;
}
@media (max-width: 560px) {
  table :is(th, td) {
    font-size: 12.5px;
    padding: 10px 7px;
  }
  h3 {
    font-size: 18px;
  }
}
</style>
