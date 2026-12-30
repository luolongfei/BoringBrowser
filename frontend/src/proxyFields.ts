// SPDX-License-Identifier: GPL-3.0-only
export type Protocol = "direct" | "http" | "https" | "socks5";
export type ProxyAddress = { protocol: Protocol; host: string; port: string };
type ProxyValues = {
  server: string;
  user: string;
  pass: string;
  keep: boolean;
};
export type ProxyDraft = ProxyValues & {
  proxyFields: { address: ProxyAddress; source: string; badPaste: boolean };
};
export type ProxyIssue = {
  field: "server" | "proxy-port" | "user" | "pass";
  message: string;
};

export function direct(): ProxyAddress {
  return { protocol: "direct", host: "", port: "" };
}

export function hostLiteral(input: string) {
  const host = input.trim();
  if (!host || host.length > 1024 || /[\s\x00-\x1f\x7f/?#\\@%]/.test(host))
    return "";
  const literal =
    host.includes(":") && !host.startsWith("[") ? "[" + host + "]" : host;
  // Use the browser's IPv6 parser without allowing a host to supply a port.
  if (literal.startsWith("[") && !literal.endsWith("]")) return "";
  try {
    const parsed = new URL("http://" + literal);
    if (!parsed.hostname || parsed.port) return "";
    return literal;
  } catch {
    return "";
  }
}

function validPort(port: string) {
  return /^\d+$/.test(port) && Number(port) >= 1 && Number(port) <= 65535;
}

export function formatProxyServer({ protocol, host, port }: ProxyAddress) {
  if (!["http", "https", "socks5"].includes(protocol)) return "";
  const literal = hostLiteral(host);
  if (!literal || !validPort(port)) return "";
  const server = protocol + "://" + literal + ":" + port;
  return server.length <= 1024 ? server : "";
}

// Only explicit ports are valid. URL.port would erase HTTP :80 and HTTPS :443.
export function parseProxyServer(server: string): ProxyAddress | null {
  if (typeof server !== "string" || server.length > 1024 || /\s/.test(server))
    return null;
  const parts = /^(https?|socks5):\/\/(\[[^\]]+\]|[^:/@?#\s]+):(\d+)\/?$/i.exec(
    server,
  );
  if (!parts) return null;
  const address = {
    protocol: parts[1].toLowerCase() as Protocol,
    host: parts[2],
    port: parts[3],
  };
  return formatProxyServer(address) ? address : null;
}

// The privacy screen unmounts the drawer body. The parent keeps unfinished
// fields in memory, independently of the validated server sent to the API.
export function newProxyDraft(server?: string): ProxyDraft {
  const address = server === undefined ? direct() : parseProxyServer(server);
  return {
    server: address && server ? server : "",
    user: "",
    pass: "",
    keep: true,
    proxyFields: {
      // An unreadable saved address needs correction or an explicit switch to direct.
      address: address ?? { protocol: "http", host: "", port: "" },
      source: "",
      badPaste: false,
    },
  };
}

export function validateProxy(
  address: ProxyAddress,
  { user, pass }: Pick<ProxyValues, "user" | "pass">,
): ProxyIssue | null {
  if (address.protocol === "direct") {
    return address.host || address.port || user || pass
      ? { field: "server", message: "请填写代理地址，或移除用户名和密码。" }
      : null;
  }
  if (!hostLiteral(address.host))
    return { field: "server", message: "请输入有效的主机名或 IP 地址。" };
  if (!validPort(address.port))
    return { field: "proxy-port", message: "端口需为 1 到 65535 之间的整数。" };
  if (!formatProxyServer(address))
    return {
      field: "server",
      message: "代理地址格式无效，请检查协议、主机和端口。",
    };
  if (Boolean(user) !== Boolean(pass))
    return {
      field: user ? "pass" : "user",
      message: "请完整填写代理用户名和密码。",
    };
  for (const field of ["user", "pass"] as const) {
    const value = field === "user" ? user : pass;
    if (/[\0\r\n]/.test(value) || new TextEncoder().encode(value).length > 255)
      return {
        field,
        message: "用户名和密码各限 255 字节，不能包含换行或空字符。",
      };
  }
  return null;
}

// Profile IDs cannot contain a colon. Library entries are administrator-only.
export function librarySource(id: string) {
  return "library:" + id;
}
export function selectedProxyId(draft: ProxyDraft) {
  const source = draft.proxyFields.source;
  return source.startsWith("library:") ? source.slice(8) : "";
}
export function proxySelection(draft: ProxyDraft) {
  const proxyId = selectedProxyId(draft);
  if (proxyId) return { proxyId };
  const { server, user, pass } = draft;
  return {
    proxy: server.trim()
      ? { server: server.trim(), username: user, password: pass }
      : null,
  };
}
export function validateProxyDraft(draft: ProxyDraft): ProxyIssue | null {
  const { address, source, badPaste } = draft.proxyFields;
  if (draft.keep && !draft.server && address.protocol !== "direct")
    return {
      field: "server",
      message: "已保存的代理地址无效，请重新填写或选择直连。",
    };
  const issue = validateProxy(address, draft);
  if (!badPaste && issue) return issue;
  const parsed = draft.server ? parseProxyServer(draft.server) : direct();
  if (
    badPaste ||
    (source.startsWith("library:") &&
      (!/^[a-f0-9]{32}$/.test(selectedProxyId(draft)) ||
        draft.user ||
        draft.pass)) ||
    !parsed ||
    parsed.protocol !== address.protocol ||
    formatProxyServer(parsed) !== formatProxyServer(address) ||
    (draft.keep && (draft.user || draft.pass || source)) ||
    (address.protocol === "direct" && source)
  ) {
    return {
      field: "server",
      message: "代理地址格式无效，请检查协议、主机和端口。",
    };
  }
  return null;
}

// Every address change discards both the saved authentication and typed secrets.
export function replaceProxy(address: ProxyAddress): ProxyValues {
  return {
    server: formatProxyServer(address),
    user: "",
    pass: "",
    keep: false,
  };
}

export function editProxyDraft(address: ProxyAddress, source = ""): ProxyDraft {
  return {
    ...replaceProxy(address),
    proxyFields: { address, source, badPaste: false },
  };
}

// Do not interpret a partially typed IPv6 literal as a four-part proxy.
export function fourPartProxy(authority: string) {
  if (/^[a-f\d]{1,4}:/i.test(authority)) return null;
  return /^(\[[^\]]+\]|[^:]+):(\d+):([^:]+):([^:]+)$/.exec(authority);
}

// Split credentials only on an explicit import, never when copying a profile.
export function parseProxyPaste(input: string, fallback: Protocol = "direct") {
  const text = input.trim();
  if (!text || text.length > 3072 || /\s/.test(text)) return null;
  const scheme = /^(https?|socks5):\/\//i.exec(text);
  const protocol = scheme?.[1] ?? (fallback === "direct" ? "http" : fallback);
  const authority = text.slice(scheme?.[0].length ?? 0);
  const at = authority.indexOf("@");
  // A four-part host:port:user:password entry uses literal credentials.
  const parts = at < 0 ? fourPartProxy(authority) : null;
  const hostPort = parts ? parts[1] + ":" + parts[2] : authority.slice(at + 1);
  const address = parseProxyServer(protocol + "://" + hostPort);
  if (!address) return null;
  const draft = replaceProxy(address);
  if (parts) {
    draft.user = parts[3];
    draft.pass = parts[4];
  } else if (at >= 0) {
    // Ambiguous host:port:user:pass@other:port must not redirect a paste.
    const credentials = /^([^:/?#\\]+):([^:/?#\\]+)$/.exec(
      authority.slice(0, at),
    );
    if (!credentials) return null;
    try {
      draft.user = decodeURIComponent(credentials[1]);
      draft.pass = decodeURIComponent(credentials[2]);
    } catch {
      return null;
    }
  }
  if (validateProxy(address, draft)) return null;
  return { address, draft };
}
