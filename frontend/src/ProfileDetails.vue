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
const fields = computed(() => {
  const e = props.env;
  const active = e.instance;
  const titles = [
    t("生命周期"),
    t("启动策略"),
    t("窗口尺寸"),
    t("代理"),
    t("语言和地区"),
    t("时区（IANA）"),
    t("网页配色"),
    t("动态效果"),
  ];
  const stored = [
    t(modes[e.mode]),
    t(policies[e.policy]),
    e.size.join(" × "),
    e.proxy?.server || t("直连"),
    ...preferences(e),
  ];
  const current = active
    ? [
        t(modes[active.mode]),
        t(policies[active.policy]),
        active.size.join(" × "),
        proxyServer(e) || t("直连"),
        ...preferences(active.preferences),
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
