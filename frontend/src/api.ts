import { t } from "./i18n";

export type Mode = "persistent" | "temporary" | "resident";
export type Policy = "auto" | "fixed" | "random";
export interface Group {
  id: string;
  groupName: string;
  sortNum?: number;
}
export interface WebPreferences {
  locale: string;
  timezoneId: string;
  colorScheme: "system" | "light" | "dark";
  reducedMotion: "system" | "reduce" | "no-preference";
}
export type Browsing = Record<string, boolean | number | undefined> & {
  imageLimitKiB?: number;
  diskCacheMiB?: number;
};
export interface Startup {
  restoreTabs?: boolean;
  clearHistory?: boolean;
  clearCookies?: boolean;
  showHome?: boolean;
  requireNetwork?: boolean;
  cache?: "keep" | "resources" | "all";
  waitMs?: number;
  windowSize?: [number, number];
}
export interface NamedProxy {
  id: string;
  name: string;
  server: string;
  authenticated: boolean;
}
export interface Tag {
  id: string;
  tagName: string;
  tagColor: string;
}
export interface Account {
  username?: string;
  password?: string;
  totpSecret?: string;
}
export interface Env extends Partial<WebPreferences> {
  id: string;
  seq: number;
  groupId: string;
  groupName: string;
  name: string;
  mode: Mode;
  policy: Policy;
  remark: string;
  tags?: string[];
  tagNames?: string[];
  platform?: string;
  hasAccount?: boolean;
  revision?: string;
  pendingCookieCount?: number;
  browsing?: Browsing;
  startup?: Startup;
  urls: string[];
  effectivePolicy: Policy;
  size: number[];
  proxy: null | { server: string; authenticated: boolean };
  instance: null | {
    instanceId: string;
    headed?: boolean;
    mode: Mode;
    policy: Exclude<Policy, "auto">;
    preferences: WebPreferences;
    browsing?: Browsing;
    state: string;
    size: number[];
    contexts: string[];
    pid: number;
    proxyServer: string | null;
  };
}
export function proxyServer(e: Env) {
  return (e.instance ? e.instance.proxyServer : e.proxy?.server) || "";
}
export const modes: Record<Mode, string> = {
  persistent: "持久化按需启动",
  temporary: "临时实例",
  resident: "长期常驻",
};
export const policies: Record<Policy, string> = {
  auto: "跟随生命周期",
  fixed: "固定配置",
  random: "每次启动随机",
};
export const messages: Record<string, string> = {
  startup_limit: "同时启动的实例已达上限，请稍后再试。",
  instance_limit: "实例数已达上限，请先停止其他实例。",
  environment_busy: "环境已占用，请先停止实例。",
  cache_usage_busy: "缓存正在统计，请稍后再试。",
  cache_directory_unavailable: "缓存目录不可用，请检查路径和权限。",
  cache_cleanup_failed: "未能清理所有缓存，请检查磁盘和目录权限。",
  verification_failed: "管理员密码错误。",
  too_many_requests: "尝试次数过多，请稍后再试。",
  proxy_check_unavailable: "需先配置自有检测地址 BB_PROXY_CHECK_URL。",
  proxy_check_busy: "请稍后再检测。",
  network_check_failed: "网络检测未通过，已停止启动。",
  proxy_check_failed: "代理检测失败，请核对地址与认证信息。",
  invalid_account: "请检查平台账号信息。",
  account_name_taken: "已有相同的平台用户名，请核对。",
  invalid_startup: "请检查启动与清理设置。",
  invalid_browsing: "此浏览器未能应用浏览设置。",
  native_image_limit_unavailable: "当前内核无法启用原生图片限制。",
  tag_name_taken: "标签名称已存在。",
  tag_in_use: "标签已被使用，无法删除。",
  tag_limit: "最多创建 20 个标签。",
  invalid_tag_name: "请输入 1 至 50 个字符。",
  invalid_tag_color: "请输入 #RRGGBB 格式的颜色。",
  group_name_taken: "分组名称已存在。",
  invalid_sort_number: "排序值应为整数。",
  invalid_tags: "标签已失效或超过了 3 个。",
  invalid_platform: "平台名称格式无效。",
  invalid_wait: "等待时间应为 0 至 3600 秒。",
  history_unavailable: "浏览历史无法安全清理。",
  create_conflict: "创建状态已变化，请返回列表核对。",
  profile_changed: "环境已变更。请重新打开后再操作。",
  proxy_missing: "代理已删除，请重新选择。",
  invalid_proxy_name: "请输入有效的代理名称。",
  proxy_name_taken: "代理名称已存在。",
  proxy_library_full: "代理库已满。",
  invalid_proxy: "代理地址格式无效，请检查协议、主机和端口。",
  invalid_proxy_credentials: "请完整填写代理用户名和密码。",
  invalid_url: "启动网址需以 http:// 或 https:// 开头，且不能包含登录凭据。",
  invalid_request: "请检查输入内容。",
  group_forbidden: "分组不可用，请刷新列表后重试。",
  group_missing: "分组不可用，请刷新列表后重试。",
  instance_mismatch: "实例已变更，请刷新列表后重试。",
  instance_changed: "实例已变更，请刷新列表后重试。",
  instance_busy: "实例忙，请稍后重试。",
  control_busy: "实例正在接管中。",
  context_not_found: "找不到该上下文，请刷新列表后重试。",
  proxy_conflict: "请先停止实例再更换代理。",
  not_found: "找不到该环境，请刷新列表后重试。",
  invalid_cookies: "请检查 Cookie 数组中的域名和路径。",
  not_running: "实例已停止。",
  tab_missing: "原标签页已关闭。",
  group_not_empty: "请先移走组内环境。",
  control_expired: "接管已过期，请重新申请。",
  operation_failed: "操作未完成，请检查浏览器与代理配置。",
  driver_unavailable: "暂时无法连接驱动。",
  invalid_size: "宽度和高度请填写 320 到 4096 之间的整数。",
  invalid_locale: "请使用有效的语言标签，如 zh-CN 或 en-US。",
  invalid_timezone: "请填写有效的 IANA 时区，注意大小写，如 Asia/Shanghai。",
  invalid_color_scheme: "请选择跟随系统、浅色或深色。",
  invalid_reduced_motion: "请选择跟随系统、减少动态效果或无偏好。",
  invalid_preferences: "请检查网页偏好设置。",
};
export class ApiError extends Error {
  constructor(readonly code: string) {
    super(t(Object.hasOwn(messages, code) ? messages[code] : "请求失败"));
  }
}
export async function api<T = unknown>(
  path: string,
  data: unknown = {},
  signal?: AbortSignal,
): Promise<T> {
  const cancelled = () => new DOMException(t("请求已取消"), "AbortError");
  const response = await fetch("/api/" + path, {
    method: "POST",
    redirect: "error",
    headers: { "X-BB-Request": "1", "Content-Type": "application/json" },
    signal,
    body: JSON.stringify(data),
  }).catch(() => {
    if (signal?.aborted) throw cancelled();
    throw new Error(t("无法连接服务，请检查网络。"));
  });
  if (signal?.aborted) throw cancelled();
  if (response.status === 401) {
    window.dispatchEvent(new Event("signed-out"));
    throw new Error(t("请检查管理员密码或重新登录。"));
  }
  if (
    response.status === 429 &&
    (path === "login" || path === "v1/environments/account")
  )
    throw new Error(t("尝试次数过多，请稍后再试。"));
  if (!response.headers.get("content-type")?.includes("application/json"))
    throw new Error(t("服务暂不可用。"));
  const body = await response.json().catch(() => null);
  if (signal?.aborted) throw cancelled();
  if (response.ok && body?.success === true && Object.hasOwn(body, "data"))
    return body.data;
  // A truncated response cannot establish whether a write took effect.
  if (
    body?.success !== false ||
    typeof body.code !== "string" ||
    !/^[a-z][a-z0-9_]{0,79}$/.test(body.code)
  )
    throw new Error(t("服务暂不可用。"));
  if (body.code === "profile_changed")
    window.dispatchEvent(new Event("profile-changed"));
  throw new ApiError(body.code);
}
