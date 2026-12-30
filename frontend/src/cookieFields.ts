// SPDX-License-Identifier: GPL-3.0-only
export type CookieRow = { text: string; hostname: string };
export type CookieDraft = { cookieRows: CookieRow[]; clearCookies: boolean };
export type CookieIssue = {
  index: number;
  field: keyof CookieRow;
  message: string;
};

type Cookie = Record<string, unknown>;
export const maxCookieGroups = 20;
const invalid = "请输入 Cookie 请求头或有效的 Cookie JSON。";
const scope = "请检查 Cookie 数组中的域名和路径。";
const maxCookies = 5000;

export function cookiePayload(rows: CookieRow[]) {
  return rows.flatMap(({ text, hostname }) => {
    const cookie = text.trim();
    const host = hostname.trim();
    return cookie ? [{ cookie, ...(host ? { hostname: host } : {}) }] : [];
  });
}

function validDomain(value: unknown) {
  if (typeof value !== "string" || /[\s\\/?#%@]/u.test(value)) return false;
  try {
    if (value.startsWith("["))
      return (
        value.endsWith("]") &&
        new URL("https://" + value).hostname.startsWith("[")
      );
    const name = value.replace(/^\./, "");
    if (/[:[\]]/.test(name)) return false;
    const host = /[^\x00-\x7f]/.test(name)
      ? new URL("https://" + name).hostname
      : name;
    return (
      host.length <= 253 &&
      host
        .split(".")
        .every((label) =>
          /^[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?$/i.test(label),
        )
    );
  } catch {
    return false;
  }
}

function validUrl(value: unknown) {
  if (
    typeof value !== "string" ||
    !/^https?:\/\/[^/]/i.test(value) ||
    /[\s\\]/u.test(value)
  )
    return false;
  try {
    const url = new URL(value);
    return (
      !url.username &&
      !url.password &&
      url.port !== "0" &&
      !url.hostname.startsWith(".") &&
      validDomain(url.hostname)
    );
  } catch {
    return false;
  }
}

function records(text: string): unknown[] {
  if (/^[\[{]/.test(text)) {
    const parsed: unknown = JSON.parse(text);
    return Array.isArray(parsed) ? parsed : [parsed];
  }
  return text
    .replace(/^Cookie:[ \t]*/i, "")
    .replace(/;$/, "")
    .split(";", maxCookies + 1)
    .map((part) => {
      const pair = part.replace(/^[ \t]+|[ \t]+$/g, "");
      const equal = pair.indexOf("=");
      const value = pair.slice(equal + 1);
      const inner = value.replace(/^"(.*)"$/, "$1");
      if (
        equal <= 0 ||
        !/^[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]*$/.test(inner)
      )
        return null;
      return { name: pair.slice(0, equal), value };
    });
}

// Check the editable fields locally. The driver enforces the complete cookie
// policy on save. Backups contain only these inputs and can be pasted as JSON.
export function parseCookieRows(rows: CookieRow[]): Cookie[] | CookieIssue {
  const cookies: Cookie[] = [];
  let groups = 0;
  for (const [index, row] of rows.entries()) {
    const text = row.text.trim();
    const host = row.hostname.trim();
    if (!text && !host) continue;
    const issue = (message: string, field: keyof CookieRow = "text") => ({
      index,
      field,
      message,
    });
    if (!text) return issue("请填写 Cookie，或清空域名。");
    if (++groups > maxCookieGroups) return issue("最多添加 20 组 Cookie。");
    if (host && !validDomain(host))
      return issue("请填写域名，不含协议、端口或路径。", "hostname");

    let entries;
    try {
      entries = records(text);
    } catch {
      return issue(invalid);
    }
    if (!entries.length) return issue(invalid);
    if (cookies.length + entries.length > maxCookies)
      return issue("一次最多导入 5000 条 Cookie。");
    for (const entry of entries) {
      if (!entry || typeof entry !== "object" || Array.isArray(entry))
        return issue(invalid);
      const item = entry as Cookie;
      if (
        typeof item.name !== "string" ||
        !/^[!#$%&'*+\-.^_~0-9A-Za-z|\x60]+$/.test(item.name) ||
        typeof item.value !== "string" ||
        /[;\x00-\x1f\x7f\ud800-\udfff]/u.test(item.value)
      )
        return issue(invalid);
      if ("url" in item) {
        if ("domain" in item || "path" in item || !validUrl(item.url))
          return issue(scope);
      } else {
        if (!("domain" in item) && !host)
          return issue("请填写这组 Cookie 的域名。", "hostname");
        if (!("domain" in item)) item.domain = host;
        if (
          !validDomain(item.domain) ||
          ("path" in item &&
            (typeof item.path !== "string" ||
              !item.path.startsWith("/") ||
              /[;\x00-\x1f\x7f]/.test(item.path)))
        )
          return issue(scope);
      }
      cookies.push(item);
    }
  }
  return cookies;
}
