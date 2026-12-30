export type Mode = "persistent" | "temporary" | "resident";
export type Policy = "auto" | "fixed" | "random";
export interface Group {
  id: string;
  groupName: string;
}
export interface WebPreferences {
  locale: string;
  timezoneId: string;
  colorScheme: "system" | "light" | "dark";
  reducedMotion: "system" | "reduce" | "no-preference";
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
  urls: string[];
  effectivePolicy: Policy;
  size: number[];
  proxy: null | { server: string; authenticated: boolean };
  instance: null | {
    instanceId: string;
    state: string;
    size: number[];
    contexts: string[];
    pid: number;
    proxyServer: string | null;
  };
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
  environment_busy: "环境已占用，请在停止后编辑。",
  invalid_proxy: "代理地址格式无效，请检查协议、主机和端口。",
  invalid_proxy_credentials: "请完整填写代理用户名和密码。",
  invalid_url: "启动网址需以 http:// 或 https:// 开头。",
  invalid_cookies: "请检查 Cookie 数组中的域名和路径。",
  not_running: "实例已停止。",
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
    super(messages[code] ?? code ?? "请求失败");
  }
}
export async function api<T = unknown>(
  path: string,
  data: unknown = {},
): Promise<T> {
  const response = await fetch("/api/" + path, {
    method: "POST",
    headers: { "X-BB-Request": "1", "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  if (response.status === 401) {
    window.dispatchEvent(new Event("signed-out"));
    throw new Error("请检查管理员密码或重新登录。");
  }
  if (response.status === 429) throw new Error("尝试次数过多，请稍后再试。");
  if (!response.headers.get("content-type")?.includes("application/json"))
    throw new Error("服务暂不可用。");
  const body = await response.json();
  if (!body.success) throw new ApiError(body.code);
  return body.data;
}
