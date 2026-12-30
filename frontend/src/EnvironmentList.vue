<script setup lang="ts">
import { t } from "./i18n";
import { computed, ref, watch } from "vue";
import {
  PhEye,
  PhPlay,
  PhStop,
  PhTrash,
  PhPencilSimple,
  PhCookie,
  PhCopy,
  PhBroom,
  PhCaretLeft,
  PhCaretRight,
  PhArrowDown,
  PhArrowUp,
} from "@phosphor-icons/vue";
import { modes, policies, proxyServer, type Env } from "./api";
const props = defineProps<{
  rows: Env[];
  starting: string;
  loading: boolean;
}>();
const emit = defineEmits<{
  show: [
    env: Env,
    action:
      "details" | "view" | "cookies" | "stop" | "edit" | "cache" | "delete",
  ];
  start: [env: Env];
  copy: [env: Env];
}>();
const perPage = 50;
const page = ref(1);
const pages = computed(() =>
  Math.max(1, Math.ceil(props.rows.length / perPage)),
);
watch(pages, (n) => {
  page.value = Math.min(page.value, n);
});
const descending = ref(false);
const table = ref<HTMLDivElement>();
const sorted = computed(() =>
  [...props.rows].sort((a, b) =>
    descending.value ? b.seq - a.seq : a.seq - b.seq,
  ),
);
const visible = computed(() =>
  sorted.value.slice((page.value - 1) * perPage, page.value * perPage),
);
function reverseOrder() {
  descending.value = !descending.value;
  page.value = 1;
}
function go(n: number) {
  page.value = n;
  table.value?.scrollIntoView({ block: "start" });
  table.value?.focus({ preventScroll: true });
}
function state(e: Env) {
  return (
    (
      {
        running: "运行中",
        starting: "启动中",
        stopping: "停止中",
        paused: "人工接管",
        pause_requested: "等待暂停",
        ended: "任务已结束",
      } as Record<string, string>
    )[e.instance?.state || ""] ?? "已停止"
  );
}
</script>
<template>
  <div class="compact-order" v-if="rows.length > 1">
    <span>{{ t("{n} 个环境", { n: rows.length }) }}</span><button
      class="sort"
      :title="t('切换排列顺序')"
      @click="reverseOrder"
    >
      {{ descending ? t("序号降序") : t("序号升序")
      }}<component :is="descending ? PhArrowDown : PhArrowUp" />
    </button>
  </div>
  <div class="table profiles" ref="table" tabindex="-1">
    <table :aria-label="t('浏览器环境')">
      <thead>
        <tr>
          <th :aria-sort="descending ? 'descending' : 'ascending'">
            <button class="sort" :title="t('按序号排序')" @click="reverseOrder">
              {{ t("序号 / 环境名称") }}
              <component :is="descending ? PhArrowDown : PhArrowUp" />
            </button>
          </th>
          <th>{{ t("状态") }}</th>
          <th>{{ t("生命周期") }}</th>
          <th>{{ t("窗口尺寸") }}</th>
          <th>{{ t("代理") }}</th>
          <th>{{ t("操作") }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="e in visible" :key="e.id" :aria-busy="starting === e.id">
          <td>
            <button
              class="profile-link"
              :title="e.name"
              @click="emit('show', e, 'details')"
            >
              {{ e.name }}
            </button>
            <div class="identity">
              <small :title="e.groupName"
                >#{{ e.seq }} · {{ e.groupName }}</small
              >
              <button
                class="copy"
                :title="t('复制环境 ID')"
                :aria-label="t('复制环境 ID')"
                @click="emit('copy', e)"
              >
                <PhCopy />
              </button>
            </div>
          </td>
          <td>
            <span
              class="status"
              :class="{ inactive: !e.instance && starting !== e.id }"
              ><i></i>{{ t(starting === e.id ? "启动中" : state(e)) }}</span
            >
          </td>
          <td>{{ t(modes[e.instance?.mode ?? e.mode]) }}</td>
          <td>
            {{ t(policies[e.instance?.policy ?? e.effectivePolicy])
            }}<small>{{ (e.instance?.size || e.size).join(" × ") }}</small>
          </td>
          <td :data-label="t('代理')">
            <span class="clip" :title="proxyServer(e)">{{
              proxyServer(e) || t("直连")
            }}</span>
          </td>
          <td>
            <div class="buttons">
              <template v-if="e.instance">
                <button
                  :title="t('查看与接管')"
                  class="link"
                  :disabled="loading"
                  @click="emit('show', e, 'view')"
                >
                  <PhEye />{{ t("查看") }}
                </button>
                <button
                  :title="t('管理 Cookie')"
                  :aria-label="t('管理 Cookie')"
                  :disabled="loading"
                  @click="emit('show', e, 'cookies')"
                >
                  <PhCookie />
                </button>
                <button
                  :title="t('停止实例')"
                  :aria-label="t('停止实例')"
                  :disabled="loading"
                  class="destructive"
                  @click="emit('show', e, 'stop')"
                >
                  <PhStop />
                </button>
              </template>
              <template v-else>
                <button
                  class="link"
                  :disabled="loading"
                  @click="emit('start', e)"
                >
                  <PhPlay weight="fill" />{{
                    t(starting === e.id ? "启动中" : "启动")
                  }}
                </button>
                <button
                  :title="t('编辑环境')"
                  :aria-label="t('编辑环境')"
                  :disabled="loading"
                  @click="emit('show', e, 'edit')"
                >
                  <PhPencilSimple />
                </button>
                <button
                  :title="t('清理缓存')"
                  :aria-label="t('清理缓存')"
                  :disabled="loading"
                  @click="emit('show', e, 'cache')"
                >
                  <PhBroom />
                </button>
                <button
                  :title="t('删除环境')"
                  :aria-label="t('删除环境')"
                  :disabled="loading"
                  class="destructive"
                  @click="emit('show', e, 'delete')"
                >
                  <PhTrash />
                </button>
              </template>
            </div>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
  <nav v-if="pages > 1" class="pagination" :aria-label="t('环境分页')">
    <span>{{ t("{n} 个环境", { n: rows.length }) }}</span><span
      class="spacer"
    ></span>
    <button
      class="soft"
      :aria-label="t('上一页')"
      :disabled="page <= 1"
      @click="go(page - 1)"
    >
      <PhCaretLeft />
    </button>
    <span aria-live="polite">{{ page }} / {{ pages }}</span>
    <button
      class="soft"
      :aria-label="t('下一页')"
      :disabled="page >= pages"
      @click="go(page + 1)"
    >
      <PhCaretRight />
    </button>
  </nav>
</template>
