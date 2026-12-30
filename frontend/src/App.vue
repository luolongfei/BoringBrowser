<script setup lang="ts">
import { computed, ref, onMounted, onBeforeUnmount, nextTick } from "vue";
import {
  PhBrowsers,
  PhSidebarSimple,
  PhMagnifyingGlass,
  PhFolderSimple,
  PhPlus,
  PhPlay,
  PhPencilSimple,
  PhTrash,
  PhSignOut,
  PhArrowsClockwise,
  PhX,
  PhList,
  PhArrowRight,
  PhCheck,
  PhWarningCircle,
} from "@phosphor-icons/vue";
import { api, type Env, type Group } from "./api";
import markUrl from "./mark.svg?no-inline";
import Viewer from "./Viewer.vue";
import Modal from "./Modal.vue";
import EnvironmentEditor from "./EnvironmentEditor.vue";
import EnvironmentList from "./EnvironmentList.vue";
import { collapsed, theme, themeOptions } from "./appearance";

const auth = ref(false),
  checking = ref(true),
  password = ref(""),
  loading = ref(false),
  starting = ref("");
const error = ref(""),
  stale = ref(false),
  toast = ref("");
const groups = ref<Group[]>([]),
  envs = ref<Env[]>([]),
  section = ref("all"),
  group = ref(""),
  query = ref("");
const search = ref<HTMLInputElement>(),
  page = ref<HTMLElement>();
const media = matchMedia("(max-width: 780px)");
const compact = ref(media.matches),
  drawer = ref(false);
function resize() {
  compact.value = media.matches;
  drawer.value = false;
}
type Action = "view" | "cookies" | "stop" | "cache" | "delete" | "edit" | "id";
const modal = ref<Action | "group" | "deleteGroup" | "">(""),
  selected = ref<Env>(),
  groupName = ref(""),
  groupEdit = ref("");
const cookies = ref(""),
  context = ref("default"),
  confirmClear = ref(false),
  cleared = ref<number>();
const tabs = [
  ["all", "全部环境", PhBrowsers],
  ["running", "运行中", PhPlay],
  ["groups", "分组管理", PhFolderSimple],
] as const;
const rows = computed(() => {
  const q = query.value.trim().toLowerCase();
  return envs.value.filter(
    (e) =>
      (section.value !== "running" || e.instance) &&
      (!group.value || group.value === e.groupId) &&
      (!q ||
        [e.name, e.groupName, e.remark, e.id, String(e.seq), "#" + e.seq].some(
          (v) => v.toLowerCase().includes(q),
        )),
  );
});
const counts = computed(() => {
  const totals = new Map<string, number>();
  for (const e of envs.value)
    totals.set(e.groupId, (totals.get(e.groupId) ?? 0) + 1);
  return totals;
});
const running = computed(() => envs.value.filter((e) => e.instance).length);
const label = computed(
  () =>
    groups.value.find((g) => g.id === group.value)?.groupName ??
    tabs.find((t) => t[0] === section.value)?.[1],
);
const heading = computed(
  () =>
    ({
      group: groupEdit.value ? "编辑分组" : "新建分组",
      deleteGroup: "删除分组",
      id: "环境 ID",
      stop: "停止实例",
      cache: "清理缓存",
      delete: "删除环境",
      cookies: "管理 Cookie",
      view: selected.value?.name,
      edit: "",
      "": "",
    })[modal.value],
);
function navigate(k: string, g = "") {
  section.value = k;
  group.value = g;
  error.value = query.value = "";
  drawer.value = false;
  page.value?.scrollTo(0, 0);
}
let toastTimer = 0;
function notify(message: string) {
  clearTimeout(toastTimer);
  toast.value = message;
  toastTimer = window.setTimeout(() => (toast.value = ""), 3500);
}
function close() {
  modal.value = "";
  error.value = "";
  selected.value = undefined;
  groupName.value = groupEdit.value = cookies.value = "";
  confirmClear.value = false;
  cleared.value = undefined;
}
function show(e: Env | undefined, key: Action) {
  close();
  selected.value = e;
  modal.value = key;
  context.value = "default";
}
function groupForm(g?: Group, remove = false) {
  close();
  drawer.value = false;
  groupEdit.value = g?.id || "";
  groupName.value = g?.groupName || "";
  modal.value = remove ? "deleteGroup" : "group";
}

let refreshController: AbortController | undefined;
function cancelRefresh() {
  refreshController?.abort();
  refreshController = undefined;
}
async function refresh() {
  cancelRefresh();
  const read = new AbortController();
  refreshController = read;
  const deadline = window.setTimeout(() => read.abort(), 15000);
  try {
    const [nextGroups, nextEnvs] = await Promise.all([
      api<Group[]>("v1/groups", {}, read.signal),
      api<Env[]>("v1/environments", {}, read.signal),
    ]);
    if (read !== refreshController) return;
    groups.value = nextGroups;
    envs.value = nextEnvs;
    if (group.value && !nextGroups.some((g) => g.id === group.value))
      navigate("all");
    auth.value = true;
    stale.value = false;
  } catch (e) {
    if (read === refreshController) {
      stale.value = true;
      throw e;
    }
  } finally {
    clearTimeout(deadline);
    if (read === refreshController) refreshController = undefined;
  }
}
function signOut() {
  cancelRefresh();
  close();
  auth.value = stale.value = false;
  envs.value = [];
  groups.value = [];
  toast.value = password.value = "";
  navigate("all");
}
async function run(task: () => Promise<unknown>, reload = true, success = "") {
  if (loading.value) return;
  cancelRefresh();
  loading.value = true;
  error.value = "";
  try {
    await task();
    if (success && auth.value) notify(success);
    if (reload) await refresh();
  } catch (e) {
    error.value =
      (e as Error).name === "AbortError"
        ? "连接超时，请重试。"
        : (e as Error).message;
  } finally {
    loading.value = false;
  }
}
function sync() {
  if (
    auth.value &&
    !loading.value &&
    !document.hidden &&
    !modal.value &&
    !refreshController
  )
    void refresh().catch(() => {
      /* The connection indicator offers a retry. */
    });
}
function shortcut(event: KeyboardEvent) {
  if (
    event.key !== "/" ||
    event.metaKey ||
    event.ctrlKey ||
    event.altKey ||
    event.isComposing ||
    !auth.value ||
    modal.value ||
    drawer.value ||
    event.target instanceof HTMLInputElement ||
    event.target instanceof HTMLTextAreaElement ||
    !search.value
  )
    return;
  event.preventDefault();
  search.value.focus();
  search.value.select();
}
let timer = 0;
onMounted(async () => {
  window.addEventListener("signed-out", signOut);
  window.addEventListener("keydown", shortcut);
  document.addEventListener("visibilitychange", sync);
  media.addEventListener("change", resize);
  timer = window.setInterval(sync, 8000);
  try {
    await refresh();
  } catch {
    error.value = "服务暂不可用，请检查连接。";
  } finally {
    checking.value = false;
  }
});
onBeforeUnmount(() => {
  cancelRefresh();
  clearTimeout(toastTimer);
  clearInterval(timer);
  window.removeEventListener("signed-out", signOut);
  window.removeEventListener("keydown", shortcut);
  document.removeEventListener("visibilitychange", sync);
  media.removeEventListener("change", resize);
});
async function start(e: Env) {
  if (loading.value) return;
  starting.value = e.id;
  try {
    await run(
      () => api("v1/start", { id: e.id }),
      true,
      "已启动「" + e.name + "」",
    );
  } finally {
    starting.value = "";
  }
}
async function copyId(e: Env) {
  try {
    await navigator.clipboard.writeText(e.id);
    if (auth.value) notify("已复制环境 ID");
  } catch {
    if (!auth.value || modal.value) return;
    show(e, "id");
    await nextTick();
    document.querySelector<HTMLInputElement>("#copy-id")?.select();
  }
}
function saved() {
  const message = selected.value ? "已保存环境" : "已创建环境";
  close();
  notify(message);
  void run(refresh, false);
}
async function saveGroup() {
  if (!groupName.value.trim()) throw new Error("请填写分组名称。");
  await api(groupEdit.value ? "group/edit" : "group/add", {
    id: groupEdit.value,
    groupName: groupName.value.trim(),
  });
  close();
}
async function confirmAction() {
  if (modal.value === "deleteGroup")
    await api("group/delete", { id: groupEdit.value });
  else if (modal.value === "stop")
    await api("v1/stop", {
      id: selected.value!.id,
      instanceId: selected.value!.instance!.instanceId,
    });
  else if (modal.value === "delete")
    await api("v1/environments/delete", { id: selected.value!.id });
  close();
}
async function clearCache() {
  const profile = selected.value;
  if (!profile) return;
  const result = await api<{ directories: number }>(
    "v1/environments/clear-cache",
    { ids: [profile.id] },
  );
  if (selected.value === profile && modal.value === "cache") {
    cleared.value = result.directories;
  }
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
    let values: unknown;
    if (action === "set") {
      try {
        values = JSON.parse(cookies.value);
      } catch {
        throw new Error("Cookie 格式有误，请输入 JSON 数组。");
      }
      if (!Array.isArray(values)) throw new Error("请使用 JSON 数组。");
    }
    await api("v1/cookies/" + action, {
      ...payload,
      cookies: values,
    });
    close();
  }
}
</script>
<template>
  <main v-if="checking" class="login"><p role="status">正在连接…</p></main>
  <main class="login" v-else-if="!auth">
    <form
      class="auth"
      @submit.prevent="
        run(async () => {
          await api('login', { password });
          password = '';
        })
      "
    >
      <div class="brand">
        <img :src="markUrl" width="33" height="33" alt="" />BoringBrowser
      </div>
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

  <div v-else class="shell" :class="{ collapsed: collapsed && !compact }">
    <component
      v-if="!compact || drawer"
      :is="compact ? Modal : 'aside'"
      :drawer="compact || undefined"
      class="sidebar"
      @dismiss="drawer = false"
    >
      <div class="brand">
        <img :src="markUrl" width="36" height="36" alt="" />
        <span>无聊浏览器</span>
      </div>
      <button
        v-if="compact"
        class="icon-button drawer-close"
        aria-label="关闭导航"
        @click="drawer = false"
      >
        <PhX />
      </button>
      <button
        v-else
        class="icon-button sidebar-toggle"
        :title="collapsed ? '展开导航' : '收起导航'"
        :aria-label="collapsed ? '展开导航' : '收起导航'"
        :aria-expanded="!collapsed"
        @click="collapsed = !collapsed"
      >
        <PhSidebarSimple />
      </button>
      <small>工作空间</small>
      <nav aria-label="主导航">
        <button
          v-for="[key, name, icon] in tabs"
          :key="key"
          :title="name"
          :aria-label="name"
          :class="{ active: section === key && !group }"
          :aria-current="section === key && !group ? 'page' : undefined"
          @click="navigate(key)"
        >
          <component :is="icon" /><span>{{ name }}</span
          ><b v-if="key === 'running'">{{ running }}</b>
        </button>
      </nav>
      <div class="groupTitle">
        <small>环境分组</small>
        <button
          class="icon-button"
          title="新建分组"
          aria-label="新建分组"
          :disabled="loading"
          @click="groupForm()"
        >
          <PhPlus />
        </button>
      </div>
      <nav class="groupNav" aria-label="环境分组">
        <button
          v-for="g in groups"
          :key="g.id"
          :title="g.groupName"
          :class="{ active: g.id === group }"
          :aria-current="g.id === group ? 'page' : undefined"
          @click="navigate('all', g.id)"
        >
          <PhFolderSimple /><span>{{ g.groupName }}</span
          ><b>{{ counts.get(g.id) ?? 0 }}</b>
        </button>
      </nav>
      <footer>
        <div class="themes segmented" role="group" aria-label="后台外观">
          <button
            v-for="[k, n, icon] in themeOptions"
            :key="k"
            :aria-label="n"
            :title="n"
            :aria-pressed="theme === k"
            @click="theme = k"
          >
            <component :is="icon" />
          </button>
        </div>
        <button
          title="退出登录"
          aria-label="退出登录"
          :disabled="loading"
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
    </component>
    <div class="workspace">
      <header>
        <button
          v-if="compact"
          class="icon-button"
          aria-label="打开导航"
          :aria-expanded="drawer"
          @click="drawer = true"
        >
          <PhList />
        </button>
        <div class="connection" role="status" :class="{ offline: stale }">
          <i></i><strong>{{ stale ? "同步失败" : "已连接" }}</strong>
          <span class="divider"></span><span>BoringBrowser</span>
        </div>
        <span class="spacer"></span>
        <button class="running-count" @click="navigate('running')">
          <span>{{ running }}</span> 个实例运行中
        </button>
        <button
          class="icon-button"
          title="刷新"
          aria-label="刷新"
          @click="run(refresh, false, '已刷新环境列表')"
          :disabled="loading"
        >
          <PhArrowsClockwise :class="{ spin: loading && !starting }" />
        </button>
      </header>
      <main class="body" ref="page">
        <div class="bar page-heading">
          <h1 :title="label">{{ label }}</h1>
          <span class="spacer"></span>
          <div v-if="section !== 'groups'" class="search">
            <PhMagnifyingGlass />
            <input
              ref="search"
              type="search"
              aria-label="搜索环境"
              aria-keyshortcuts="/"
              placeholder="搜索名称、分组或备注"
              v-model="query"
              @keydown.esc.prevent="query = ''"
            />
            <button
              v-if="query"
              class="icon-button"
              aria-label="清空关键词"
              @click="
                query = '';
                search?.focus();
              "
            >
              <PhX />
            </button>
            <kbd v-else aria-hidden="true">/</kbd>
          </div>
          <button
            class="primary"
            :disabled="loading"
            @click="
              section === 'groups' ? groupForm() : show(undefined, 'edit')
            "
          >
            <PhPlus weight="bold" />{{
              section === "groups" ? "新建分组" : "新建环境"
            }}
          </button>
        </div>
        <p v-if="!modal && (error || stale)" role="alert" class="alert">
          <PhWarningCircle />{{ error || "同步失败，当前显示上次加载的数据。"
          }}<button
            type="button"
            class="icon-button"
            aria-label="关闭提示"
            v-if="error"
            @click="error = ''"
          >
            <PhX />
          </button>
        </p>
        <div class="table groups" v-if="section === 'groups'">
          <table aria-label="分组管理">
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
                  <button :title="g.groupName" @click="navigate('all', g.id)">
                    <PhFolderSimple /><span>{{ g.groupName }}</span>
                  </button>
                </td>
                <td>{{ counts.get(g.id) ?? 0 }}</td>
                <td>
                  <button
                    title="编辑分组"
                    aria-label="编辑分组"
                    :disabled="loading"
                    @click="groupForm(g)"
                  >
                    <PhPencilSimple />
                  </button>
                  <button
                    v-if="g.id !== 'default'"
                    class="destructive"
                    :title="
                      counts.get(g.id) ? '请先移走组内环境' : '删除空分组'
                    "
                    aria-label="删除空分组"
                    :disabled="loading || !!counts.get(g.id)"
                    @click="groupForm(g, true)"
                  >
                    <PhTrash />
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <EnvironmentList
          v-else-if="rows.length"
          :key="JSON.stringify([section, group, query])"
          :rows="rows"
          :loading="loading"
          :starting="starting"
          @show="show"
          @start="start"
          @copy="copyId"
        />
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
          ><button
            v-else
            class="soft"
            @click="show(undefined, 'edit')"
            :disabled="loading"
          >
            <PhPlus />创建第一个环境
          </button>
        </div>
      </main>
    </div>
    <div v-if="toast && !modal && !drawer" class="toast" role="status">
      <PhCheck weight="bold" />{{ toast }}
    </div>
    <EnvironmentEditor
      v-if="modal === 'edit'"
      :selected="selected"
      :groups="groups"
      :group="group"
      @dismiss="close"
      @saved="saved"
    />
    <Modal
      v-else-if="modal"
      :title="heading"
      :busy="loading"
      :class="{ wide: modal === 'view' }"
      @dismiss="close"
    >
      <p v-if="error" role="alert" class="alert">
        <PhWarningCircle />{{ error }}
      </p>
      <form
        v-if="modal === 'group'"
        @submit.prevent="
          run(saveGroup, true, groupEdit ? '已保存分组' : '已创建分组')
        "
      >
        <label
          >分组名称<input
            required
            v-model="groupName"
            maxlength="100"
            autofocus
            @input="error = ''"
        /></label>
        <div class="actions">
          <button type="button" class="soft" :disabled="loading" @click="close">
            取消
          </button>
          <button class="primary" :disabled="loading || !groupName.trim()">
            保存
          </button>
        </div>
      </form>
      <div v-else-if="modal === 'id'">
        <label
          >复制「{{ selected?.name }}」的环境 ID<input
            readonly
            id="copy-id"
            :value="selected?.id"
            @focus="($event.target as HTMLInputElement).select()"
        /></label>
        <div class="actions">
          <button class="primary" @click="close">完成</button>
        </div>
      </div>
      <div
        v-else-if="
          modal === 'delete' || modal === 'stop' || modal === 'deleteGroup'
        "
      >
        <p v-if="modal === 'delete'">
          删除「{{ selected?.name }}」及其本地浏览数据？此操作无法撤销。
        </p>
        <p v-else-if="modal === 'stop'">
          停止「{{ selected?.name }}」？正在执行的任务将中断。
        </p>
        <p v-else>删除空分组「{{ groupName }}」？此操作无法撤销。</p>
        <div class="actions">
          <button class="soft" autofocus :disabled="loading" @click="close">
            取消
          </button>
          <button
            class="remove"
            :disabled="loading"
            @click="
              run(
                confirmAction,
                true,
                modal === 'stop'
                  ? '已停止实例'
                  : modal === 'deleteGroup'
                    ? '已删除分组'
                    : '已删除环境',
              )
            "
          >
            {{ modal === "stop" ? "确认停止" : "确认删除" }}
          </button>
        </div>
      </div>
      <div v-else-if="modal === 'cache'">
        <template v-if="cleared === undefined">
          <p>
            清理「{{
              selected?.name
            }}」的网页和图形缓存？Cookie、站点数据和扩展设置会保留。
          </p>
          <div class="actions">
            <button
              class="soft"
              type="button"
              autofocus
              :disabled="loading"
              @click="close"
            >
              取消
            </button>
            <button
              class="primary"
              :disabled="loading"
              @click="run(clearCache, false)"
            >
              确认清理缓存
            </button>
          </div>
        </template>
        <template v-else>
          <p role="status">
            {{
              cleared
                ? "已清理 " + cleared + " 个缓存目录。"
                : "没有可清理的缓存。"
            }}
          </p>
          <div class="actions">
            <button class="primary" @click="close">完成</button>
          </div>
        </template>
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
            @input="
              error = '';
              confirmClear = false;
            "
            spellcheck="false"
            autocomplete="off"
            placeholder="仅限获准使用的测试数据"
          ></textarea>
        </label>
        <p>导出文件可能包含登录凭据，请妥善保管。</p>
        <div class="actions">
          <button
            class="danger"
            :disabled="loading"
            @click="
              confirmClear
                ? run(() => cookieOp('clear'), false, '已清理 Cookie')
                : (confirmClear = true)
            "
          >
            {{ confirmClear ? "确认清理所选上下文" : "清理" }}</button><button
            class="soft"
            :disabled="loading"
            @click="run(() => cookieOp('get'), false)"
          >
            导出</button
          ><button
            class="primary"
            :disabled="!cookies.trim() || loading"
            @click="run(() => cookieOp('set'), false, '已导入 Cookie')"
          >
            导入
          </button>
        </div>
      </div>
      <Viewer v-else-if="modal === 'view' && selected" :env="selected" />
    </Modal>
  </div>
</template>
