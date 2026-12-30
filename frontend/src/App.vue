<script setup lang="ts">
const confirm = (message: string) => window.confirm(message);
import {
  computed,
  ref,
  nextTick,
  onMounted,
  onBeforeUnmount,
  watch,
} from "vue";
import {
  PhSmileyMeh,
  PhBrowsers,
  PhSidebarSimple,
  PhMagnifyingGlass,
  PhFolderSimple,
  PhPlus,
  PhPlay,
  PhStop,
  PhPencilSimple,
  PhTrash,
  PhSun,
  PhMoon,
  PhDesktop,
  PhSignOut,
  PhArrowsClockwise,
  PhX,
  PhEye,
  PhCookie,
  PhShuffle,
  PhArrowRight,
  PhCheckCircle,
  PhInfo,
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
import Viewer from "./Viewer.vue";
const auth = ref(false),
  password = ref(""),
  loading = ref(false),
  error = ref(""),
  collapsed = ref(false);
const groups = ref<Group[]>([]),
  envs = ref<Env[]>([]),
  section = ref("all"),
  group = ref(""),
  query = ref("");
const modal = ref(""),
  selected = ref<Env>(),
  groupName = ref(""),
  groupEdit = ref("");
const theme = ref(localStorage.getItem("theme") || "system");
const tabs = [
  ["all", "全部环境", PhBrowsers],
  ["running", "运行中", PhPlay],
  ["groups", "分组管理", PhFolderSimple],
] as const;
const themeOptions = [
  ["system", "跟随系统", PhDesktop],
  ["light", "浅色", PhSun],
  ["dark", "深色", PhMoon],
] as const;
watch(
  theme,
  (v) => {
    document.documentElement.dataset.theme = v;
    localStorage.setItem("theme", v);
  },
  { immediate: true },
);
const rows = computed(() =>
  envs.value.filter(
    (e) =>
      (section.value !== "running" || e.instance) &&
      (!group.value || group.value === e.groupId) &&
      [e.name, e.groupName, e.remark, String(e.seq)].some((v) =>
        v.toLowerCase().includes(query.value.trim().toLowerCase()),
      ),
  ),
);
const running = computed(() => envs.value.filter((e) => e.instance).length);
const label = computed(
  () =>
    groups.value.find((g) => g.id === group.value)?.groupName ??
    tabs.find((t) => t[0] === section.value)?.[1],
);
function navigate(k: string, g = "") {
  section.value = k;
  group.value = g;
  error.value = "";
  query.value = "";
}
async function refresh() {
  const [nextGroups, nextEnvs] = await Promise.all([
    api<Group[]>("v1/groups"),
    api<Env[]>("v1/environments"),
  ]);
  groups.value = nextGroups;
  envs.value = nextEnvs;
  auth.value = true;
}
function close() {
  modal.value = "";
  error.value = "";
  selected.value = undefined;
  cookies.value = "";
  draft.value = empty();
}
function signOut() {
  close();
  auth.value = false;
  envs.value = [];
  groups.value = [];
  password.value = "";
}
window.addEventListener("signed-out", signOut);
async function run(task: () => Promise<unknown>, reload = true) {
  if (loading.value) return;
  loading.value = true;
  error.value = "";
  try {
    await task();
    if (reload) await refresh();
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    loading.value = false;
  }
}
let timer: number;
onMounted(async () => {
  try {
    await refresh();
  } catch {
    auth.value = false;
  }
  timer = window.setInterval(() => {
    if (auth.value && !loading.value && !document.hidden && !modal.value)
      refresh().catch(() => {});
  }, 8000);
});
onBeforeUnmount(() => {
  clearInterval(timer);
  window.removeEventListener("signed-out", signOut);
});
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
function empty() {
  return {
    ...preferences(),
    name: "",
    groupId: group.value || "default",
    mode: "persistent" as Mode,
    policy: "auto" as Policy,
    remark: "",
    urls: "",
    server: "",
    user: "",
    pass: "",
    size: [1280, 720],
    keep: true,
  };
}
const draft = ref(empty()),
  tab = ref("基础设置"),
  cookies = ref(""),
  context = ref("default"),
  confirmClear = ref(false);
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
function edit(e?: Env) {
  error.value = "";
  selected.value = e;
  tab.value = "基础设置";
  draft.value = e
    ? {
        ...empty(),
        ...preferences(e),
        name: e.name,
        groupId: e.groupId,
        mode: e.mode,
        policy: e.policy,
        remark: e.remark,
        urls: e.urls.join("\n"),
        server: e.proxy?.server || "",
        size: [...e.size],
      }
    : empty();
  modal.value = "edit";
}
async function save() {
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
  if (!name.trim()) {
    tab.value = "基础设置";
    await nextTick();
    document.getElementById("env-name")?.focus();
    throw new Error("请填写环境名称。");
  }
  const fields: Record<string, unknown> = {
    name: name.trim(),
    groupId,
    policy,
    mode,
    size,
    remark,
    urls: urls.trim() ? urls.trim().split(/\s+/) : [],
  };
  if (selected.value) fields.id = selected.value.id;
  // Omit untouched preferences, including defaults absent on older profiles.
  const saved = preferences(selected.value);
  for (const key of Object.keys(saved) as (keyof WebPreferences)[]) {
    const value = draft.value[key].trim();
    if (!selected.value || value !== saved[key]) fields[key] = value;
  }
  if (!keep || !selected.value?.proxy)
    fields.proxy = server.trim()
      ? { server: server.trim(), username: user, password: pass }
      : null;
  try {
    await api(
      "v1/environments/" + (selected.value ? "edit" : "create"),
      fields,
    );
  } catch (err) {
    if (err instanceof ApiError && preferenceErrors[err.code]) {
      tab.value = "网页偏好";
      await nextTick();
      document.getElementById(preferenceErrors[err.code])?.focus();
    }
    throw err;
  }
  close();
}
function show(e: Env, key: string) {
  selected.value = e;
  modal.value = key;
  error.value = "";
  context.value = "default";
  confirmClear.value = false;
  cookies.value = "";
}
function groupForm(g?: Group) {
  groupEdit.value = g?.id || "";
  groupName.value = g?.groupName || "";
  modal.value = "group";
  error.value = "";
}
async function cookieOp(action: string) {
  const payload = {
    id: selected.value!.id,
    instanceId: selected.value!.instance!.instanceId,
    context: context.value,
  };
  if (action === "get") {
    const values = await api("v1/cookies/get", payload);
    const link = document.createElement("a");
    link.href = URL.createObjectURL(
      new Blob([JSON.stringify(values, null, 2)], { type: "application/json" }),
    );
    link.download = "cookies.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  } else {
    await api("v1/cookies/" + action, {
      ...payload,
      cookies: action === "set" ? JSON.parse(cookies.value) : undefined,
    });
    close();
  }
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
  <main class="login" v-if="!auth">
    <form
      class="auth"
      @submit.prevent="
        run(async () => {
          await api('login', { password });
          password = '';
        })
      "
    >
      <div class="brand"><PhSmileyMeh weight="fill" />BoringBrowser</div>
      <h1>登录管理后台</h1>
      <p>使用部署时设置的管理员密码。</p>
      <label
        >管理员密码<input
          v-model="password"
          required
          type="password"
          autocomplete="current-password"
          placeholder="输入密码"
      /></label>
      <p class="danger" role="alert" v-if="error">{{ error }}</p>
      <button class="primary" :disabled="loading">登录 <PhArrowRight /></button>
    </form>
  </main>
  <div v-else class="shell" :class="{ collapsed }">
    <aside>
      <div class="brand">
        <PhSmileyMeh weight="fill" /><span>无聊浏览器</span>
      </div>
      <small>工作区</small>
      <nav>
        <button
          v-for="[key, name, icon] in tabs"
          :key="key"
          :title="name"
          :class="{ active: section === key && !group }"
          @click="navigate(key)"
        >
          <component :is="icon" /><span>{{ name }}</span
          ><b v-if="key === 'running'">{{ running }}</b>
        </button>
      </nav>
      <div class="groupTitle">
        <small>环境分组</small
        ><button title="新建分组" @click="groupForm()"><PhPlus /></button>
      </div>
      <nav class="groupNav">
        <button
          v-for="g in groups"
          :key="g.id"
          :title="g.groupName"
          :class="{ active: g.id === group }"
          @click="navigate('all', g.id)"
        >
          <PhFolderSimple /><span>{{ g.groupName }}</span
          ><b>{{ envs.filter((e) => e.groupId === g.id).length }}</b>
        </button>
      </nav>
      <footer>
        <div class="themes">
          <button
            v-for="[k, n, icon] in themeOptions"
            :key="k"
            :title="n"
            :class="{ active: theme === k }"
            @click="theme = k"
          >
            <component :is="icon" />
          </button>
        </div>
        <button
          title="退出登录"
          @click="
            run(async () => {
              await api('logout');
              signOut();
            }, false)
          "
        >
          <PhSignOut /><span>退出登录</span>
        </button>
      </footer>
    </aside>
    <div class="workspace">
      <header>
        <button title="切换侧栏" @click="collapsed = !collapsed">
          <PhSidebarSimple /></button
        ><span>BoringBrowser</span><span class="spacer"></span
        ><span class="status"><i></i>{{ running }} 个实例运行中</span
        ><button title="刷新" @click="run(refresh, false)" :disabled="loading">
          <PhArrowsClockwise />
        </button>
      </header>
      <section class="body">
        <div class="bar">
          <h1>{{ label }}</h1>
          <span class="spacer"></span>
          <label v-if="section !== 'groups'" class="search"
            ><PhMagnifyingGlass /><input
              type="search"
              aria-label="搜索环境"
              placeholder="搜索名称、分组或备注"
              v-model="query"
          /></label>
          <button
            class="primary"
            @click="section === 'groups' ? groupForm() : edit()"
          >
            <PhPlus weight="bold" />{{
              section === "groups" ? "新建分组" : "新建环境"
            }}
          </button>
        </div>
        <p class="danger" v-if="error && !modal" role="alert">{{ error }}</p>
        <div class="table" v-if="section === 'groups'">
          <table>
            <thead>
              <tr>
                <th>分组名称</th>
                <th>环境数</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="g in groups" :key="g.id">
                <td>
                  <button @click="navigate('all', g.id)">
                    <PhFolderSimple />{{ g.groupName }}
                  </button>
                </td>
                <td>{{ envs.filter((e) => e.groupId === g.id).length }}</td>
                <td>
                  <button title="编辑分组" @click="groupForm(g)">
                    <PhPencilSimple /></button
                  ><button
                    v-if="g.id !== 'default'"
                    title="删除空分组"
                    @click="
                      run(async () => {
                        if (confirm('删除此空分组？'))
                          await api('group/delete', { id: g.id });
                      })
                    "
                  >
                    <PhTrash />
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="table" v-else-if="rows.length">
          <table>
            <thead>
              <tr>
                <th>环境名称</th>
                <th>状态</th>
                <th>生命周期</th>
                <th>指纹策略</th>
                <th>代理</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="e in rows" :key="e.id">
                <td>
                  <strong>{{ e.name }}</strong><small
                    >#{{ e.seq }} · {{ e.groupName }}</small
                  >
                </td>
                <td>
                  <span class="status" :class="{ inactive: !e.instance }"
                    ><i></i>{{ state(e) }}</span
                  >
                </td>
                <td>{{ modes[e.mode] }}</td>
                <td>
                  {{ policies[e.effectivePolicy]
                  }}<small>{{
                    (e.instance?.size || e.size).join(" × ")
                  }}</small>
                </td>
                <td>
                  <span
                    class="clip"
                    :title="e.instance?.proxyServer || e.proxy?.server || ''"
                    >{{
                      e.instance?.proxyServer || e.proxy?.server || "直连"
                    }}</span
                  >
                </td>
                <td>
                  <div class="buttons">
                    <template v-if="e.instance"
                      ><button
                        title="查看与接管"
                        class="link"
                        @click="show(e, 'view')"
                      >
                        <PhEye />查看</button
                      ><button title="管理 Cookie" @click="show(e, 'cookies')">
                        <PhCookie /></button
                      ><button
                        title="停止实例"
                        :disabled="loading"
                        @click="
                          run(async () => {
                            if (confirm('停止当前实例？正在执行的任务将中断。'))
                              await api('v1/stop', {
                                id: e.id,
                                instanceId: e.instance?.instanceId,
                              });
                          })
                        "
                      >
                        <PhStop /></button
                    ></template>
                    <template v-else
                      ><button
                        class="link"
                        :disabled="loading"
                        @click="run(() => api('v1/start', { id: e.id }))"
                      >
                        <PhPlay weight="fill" />启动</button
                      ><button title="编辑环境" @click="edit(e)">
                        <PhPencilSimple /></button
                      ><button title="删除环境" @click="show(e, 'delete')">
                        <PhTrash /></button
                    ></template>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="empty" v-else>
          <PhBrowsers />
          <h2>
            {{
              query
                ? "没有匹配的环境"
                : section === "running"
                  ? "暂无运行实例"
                  : "此处还没有环境"
            }}
          </h2>
          <p>
            {{
              query
                ? "换个关键词，或清空搜索。"
                : section === "running"
                  ? "在环境列表中启动浏览器后，可以在这里查看。"
                  : "创建环境，保存启动网址、代理和显示配置。"
            }}
          </p>
          <button v-if="query" class="soft" @click="query = ''">清空搜索</button
          ><button
            class="soft"
            v-else-if="section === 'running'"
            @click="navigate('all')"
          >
            查看全部环境</button
          ><button v-else class="soft" @click="edit()">
            <PhPlus />创建第一个环境
          </button>
        </div>
      </section>
    </div>
    <div v-if="modal" class="overlay" @keydown.esc="close()">
      <section
        class="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="dialog-title"
        :class="{ wide: modal === 'view', editor: modal === 'edit' }"
      >
        <div class="bar">
          <h2 id="dialog-title">
            {{
              modal === "edit"
                ? selected
                  ? "编辑环境"
                  : "新建环境"
                : modal === "group"
                  ? groupEdit
                    ? "编辑分组"
                    : "新建分组"
                  : modal === "delete"
                    ? "删除环境"
                    : modal === "cookies"
                      ? "管理 Cookie"
                      : selected?.name
            }}
          </h2>
          <span class="spacer"></span
          ><button title="关闭" @click="close"><PhX /></button>
        </div>
        <p v-if="error" role="alert" class="danger">{{ error }}</p>
        <form v-if="modal === 'edit'" @submit.prevent="run(save)">
          <nav class="tabs" aria-label="环境设置">
            <button
              v-for="n in ['基础设置', '代理设置', '指纹设置', '网页偏好']"
              :key="n"
              type="button"
              :aria-pressed="tab === n"
              :class="{ chosen: tab === n }"
              @click="tab = n"
            >
              {{ n }}
            </button>
          </nav>
          <div class="fields" v-if="tab === '基础设置'">
            <label
              >环境名称<input
                id="env-name"
                v-model="draft.name"
                placeholder="例如，网页回归测试"
                maxlength="100"
                required
            /></label>
            <label
              >分组<select v-model="draft.groupId">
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
                placeholder="每行一个 http 或 https 网址"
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
                @input="draft.keep = false"
                placeholder="http://host:port 或 socks5://host:port"
            /></label>
            <label
              >代理用户名<input
                v-model="draft.user"
                autocomplete="off"
                @input="draft.keep = false"
            /></label>
            <label
              >代理密码<input
                v-model="draft.pass"
                type="password"
                autocomplete="new-password"
                @input="draft.keep = false"
            /></label>
            <p class="full note">
              <PhInfo />{{
                selected?.proxy?.authenticated && draft.keep
                  ? "已保存认证信息。更换代理时请重新输入用户名和密码。"
                  : "留空表示直连。代理用户名和密码需同时填写。"
              }}
            </p>
          </div>
          <div v-else-if="tab === '网页偏好'" class="fields">
            <label for="locale"
              >语言和地区
              <input
                id="locale"
                v-model="draft.locale"
                list="locales"
                autocomplete="off"
                autocapitalize="none"
                spellcheck="false"
                aria-describedby="region-help"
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
                v-model="draft.timezoneId"
                list="time-zones"
                maxlength="128"
                autocomplete="off"
                autocapitalize="none"
                spellcheck="false"
                aria-describedby="region-help"
                placeholder="如 Asia/Shanghai"
              />
            </label>
            <datalist id="time-zones">
              <option v-for="zone in timeZones" :key="zone" :value="zone" />
            </datalist>
            <div class="preference">
              <label for="colorScheme">网页配色</label>
              <select id="colorScheme" v-model="draft.colorScheme">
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
              <select id="reducedMotion" v-model="draft.reducedMotion">
                <option value="system">跟随系统</option>
                <option value="reduce">减少动态效果</option>
                <option value="no-preference">无偏好</option>
              </select>
            </div>
            <p id="region-help" class="note full">
              <PhInfo />语言和时区留空时跟随浏览器所在系统。网页偏好在下次启动该环境时生效。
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
              {{
                policies[effective]
              }}。当前仅调整测试视口，保留原生浏览器特征。
            </p>
            <label
              >固定宽度（px）<input
                type="number"
                min="320"
                max="4096"
                v-model.number="draft.size[0]" /></label
            ><label
              >固定高度（px）<input
                type="number"
                min="320"
                max="4096"
                v-model.number="draft.size[1]"
            /></label>
            <button
              class="soft full"
              type="button"
              @click="
                run(async () => {
                  draft.size = (
                    await api<{ size: number[] }>('v1/preview')
                  ).size;
                }, false)
              "
            >
              <PhShuffle />一键随机生成窗口尺寸
            </button>
            <p class="full">
              保存后在固定模式下使用此尺寸。每次启动随机只影响当次实例，重连和刷新会沿用原尺寸。
            </p>
          </div>
          <div class="actions">
            <button type="button" @click="close">取消</button
            ><button class="primary" :disabled="loading" type="submit">
              保存环境
            </button>
          </div>
        </form>
        <form
          v-else-if="modal === 'group'"
          @submit.prevent="
            run(async () => {
              await api(groupEdit ? 'group/edit' : 'group/add', {
                id: groupEdit,
                groupName,
              });
              close();
            })
          "
        >
          <label
            >分组名称<input required v-model="groupName" maxlength="100"
          /></label>
          <div class="actions">
            <button type="button" @click="close">取消</button
            ><button class="primary" :disabled="loading">保存</button>
          </div>
        </form>
        <div v-else-if="modal === 'delete'">
          <p>
            确定删除「{{ selected?.name }}」及其本地浏览数据？此操作无法撤销。
          </p>
          <div class="actions">
            <button @click="close">取消</button
            ><button
              class="remove"
              :disabled="loading"
              @click="
                run(async () => {
                  await api('v1/environments/delete', { id: selected!.id });
                  close();
                })
              "
            >
              确认删除
            </button>
          </div>
        </div>
        <div v-else-if="modal === 'cookies'">
          <label
            >目标上下文<select
              v-model="context"
              @change="
                cookies = '';
                confirmClear = false;
              "
            >
              <option v-for="id in selected?.instance?.contexts" :key="id">
                {{ id }}
              </option>
            </select></label
          >
          <label
            >导入 JSON 数组<textarea
              rows="6"
              v-model="cookies"
              placeholder="仅限获准使用的测试数据"
            ></textarea>
          </label>
          <p>导出文件可能包含登录凭据，请妥善保管。</p>
          <div class="actions">
            <button
              class="danger"
              @click="
                confirmClear
                  ? run(() => cookieOp('clear'))
                  : (confirmClear = true)
              "
            >
              {{ confirmClear ? "确认清理所选上下文" : "清理" }}</button><button
              @click="run(() => cookieOp('get'), false)"
            >
              导出</button
            ><button
              class="primary"
              :disabled="!cookies.trim() || loading"
              @click="run(() => cookieOp('set'))"
            >
              导入
            </button>
          </div>
        </div>
        <Viewer v-else-if="modal === 'view' && selected" :env="selected" />
      </section>
    </div>
  </div>
</template>
