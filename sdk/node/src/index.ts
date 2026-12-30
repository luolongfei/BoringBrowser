// SPDX-License-Identifier: GPL-3.0-only
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { request as http, type IncomingMessage } from "node:http";
import { request as https } from "node:https";
import { createInterface } from "node:readline";
import { json } from "node:stream/consumers";
import { chromium, type Browser, type BrowserContext } from "playwright-core";
import { configureBrowsing, type Browsing } from "./browsing.js";

export type { Browsing };
export type Mode = "temporary" | "persistent" | "resident";
export type Policy = "auto" | "fixed" | "random";
export type Proxy = {
  server: string;
  username?: string;
  password?: string;
  /** A redacted proxy summary cannot be sent back as configuration. */
  authenticated?: never;
};
export type ProxyInfo = {
  readonly server: string;
  readonly authenticated: boolean;
};
export type Preferences = {
  locale: string;
  timezoneId: string;
  colorScheme: "system" | "light" | "dark";
  reducedMotion: "system" | "reduce" | "no-preference";
};
export type ContextOptions = {
  proxy?: Proxy;
  preferences?: Partial<Preferences>;
};
export type Options = ContextOptions & {
  mode?: Mode;
  policy?: Policy;
  browsing?: Browsing;
  ignoreUrls?: boolean;
  /** Omit to inherit the driver's desktop mode. */
  headed?: boolean;
  /** Omit to inherit startup.waitMs. Zero fails immediately when busy. */
  waitMs?: number;
};
type Size = { width: number; height: number };
type Rect = Size & { x: number; y: number };
export type Display = {
  id: number;
  label: string;
  bounds: Rect;
  workArea: Rect;
  size: Size;
  workAreaSize: Size;
  scaleFactor: number;
  colorDepth: number;
  internal: boolean;
};
export type LayoutOptions = {
  ids?: string[];
  seqlist?: number[];
  screenId?: number;
  orderBy?: "asc" | "desc";
} & (
  | { flexible: true }
  | (Size & { flexible?: false; startX?: number; startY?: number } & (
        | { type: "box"; col: number; spaceX?: number; spaceY?: number }
        | { type: "diagonal"; offsetX: number; offsetY: number }
      ))
);
export type WindowLayout = {
  screenId: number;
  windows: (Size & { id: string; left: number; top: number })[];
};
export type Startup = {
  cache?: "keep" | "resources" | "all";
  clearCookies?: boolean;
  clearHistory?: boolean;
  restoreTabs?: boolean;
  showHome?: boolean;
  /** Require the operator's configured HEAD check before opening start pages. */
  requireNetwork?: boolean;
  waitMs?: number;
  /** Initial outer dimensions for a visible desktop window. */
  windowSize?: [number, number];
};
export type StartupCookies =
  | Parameters<BrowserContext["addCookies"]>[0]
  | { cookie: string; hostname?: string }[];
type ProfileFields = {
  name: string;
  platform?: string;
  browsing?: Browsing;
  startup?: Startup;
};
type ProfileDefaults = Preferences & {
  groupId: string;
  remark: string;
  tags: string[];
  mode: Mode;
  policy: Policy;
  urls: string[];
};
export type Profile = ProfileFields &
  Partial<ProfileDefaults> & {
    /** Write-only. An empty array removes a pending import. */
    startupCookies?: StartupCookies;
    size?: number[];
    proxy?: Proxy | null;
  };
export type ProfileInfo = ProfileFields &
  ProfileDefaults & {
    id: string;
    seq: number;
    groupName: string;
    size: [number, number];
    effectivePolicy: Exclude<Policy, "auto">;
    pendingCookieCount: number;
    proxy: ProxyInfo | null;
    instance: InstanceInfo | null;
  };
export type Instance = {
  id: string;
  instanceId: string;
  headed?: boolean;
  /** A single-use CDP ticket. Empty on an attached Session. */
  ws: string;
  mode: Mode;
  policy: Policy;
  size: [number, number];
  /** Absent on older drivers. */
  preferences?: Preferences;
  browsing?: Browsing;
};
/** Listing or reading a profile never issues a CDP ticket. */
export type InstanceInfo = Readonly<
  Omit<Instance, "ws" | "policy"> & {
    policy: Exclude<Policy, "auto">;
    state: string;
    created: number;
    pid: number | null;
    contexts: string[];
    proxyServer: string | null;
  }
>;
type InstanceRef = Pick<InstanceInfo, "id" | "instanceId">;
export type CacheUsage = {
  profiles: number;
  directories: number;
  files: number;
  bytes: number;
  partial: boolean;
};
export type InstanceResources = InstanceRef & {
  processes: number;
  pssMiB: number | null;
  cpuPercent: number | null;
  sampleMs: number;
};
type Payload = Record<string, unknown>;
type Envelope = { success: boolean; data: unknown; code?: string };
type Job = {
  resolve: (r: Envelope) => void;
  reject: (reason: Error) => void;
};

const defaults: Preferences = {
  locale: "",
  timezoneId: "",
  colorScheme: "system",
  reducedMotion: "system",
};
const maxWaitMs = 3_600_000;

function contextPreferences(
  base: Preferences,
  changes: Partial<Preferences> = {},
) {
  // Context creation is local to Playwright and skips driver-side validation.
  if (
    !changes ||
    typeof changes !== "object" ||
    Array.isArray(changes) ||
    Object.keys(changes).some((key) => !Object.hasOwn(defaults, key))
  ) {
    throw new Error("invalid_preferences");
  }
  const {
    locale = base.locale,
    timezoneId = base.timezoneId,
    colorScheme = base.colorScheme,
    reducedMotion = base.reducedMotion,
  } = changes;
  if (
    typeof locale !== "string" ||
    (locale &&
      !/^[a-z]{2,3}(?:-[a-z]{4})?(?:-[a-z]{2}|-[0-9]{3})?$/i.test(locale))
  )
    throw new Error("invalid_locale");
  if (
    typeof timezoneId !== "string" ||
    timezoneId.length > 128 ||
    (timezoneId &&
      !/^[A-Za-z][A-Za-z0-9_+-]*(?:\/[A-Za-z0-9_+-]+)*$/.test(timezoneId))
  )
    throw new Error("invalid_timezone");
  if (timezoneId) {
    try {
      new Intl.DateTimeFormat("en", { timeZone: timezoneId });
    } catch {
      throw new Error("invalid_timezone");
    }
  }
  if (!["system", "light", "dark"].includes(colorScheme))
    throw new Error("invalid_color_scheme");
  if (!["system", "reduce", "no-preference"].includes(reducedMotion))
    throw new Error("invalid_reduced_motion");
  return {
    locale: locale ? Intl.getCanonicalLocales(locale)[0] : undefined,
    timezoneId: timezoneId || undefined,
    colorScheme: colorScheme === "system" ? null : colorScheme,
    reducedMotion: reducedMotion === "system" ? null : reducedMotion,
  };
}

function deadline(value: number) {
  if (!Number.isSafeInteger(value) || value < 1 || value > 2_000_000_000)
    throw new Error("invalid_timeout");
  return value;
}

// fetch can time out waiting for headers before an inherited queue or a
// checkpoint completes. Use a single, non-replayed request for these waits.
async function waitResponse(
  url: string,
  headers: Record<string, string>,
  body: string,
  signal: AbortSignal,
) {
  const request = url.startsWith("https:") ? https : http;
  const response = await new Promise<IncomingMessage>((resolve, reject) => {
    request(
      url,
      {
        method: "POST",
        headers: { ...headers, "content-length": Buffer.byteLength(body) },
        signal,
        agent: false,
      },
      resolve,
    )
      .once("error", reject)
      .end(body);
  });
  const status = response.statusCode ?? 0;
  if (status >= 300 && status < 400) {
    response.destroy();
    throw new Error("unexpected_redirect");
  }
  return { ok: status >= 200 && status < 300, json: () => json(response) };
}

function checkInstance(info: Instance, id: string, expected?: string) {
  // Don't attach to a different profile or issue cleanup without a generation.
  if (
    typeof id !== "string" ||
    !id ||
    info?.id !== id ||
    typeof info.instanceId !== "string" ||
    !info.instanceId
  )
    throw new Error("invalid_response");
  if (expected !== undefined && info.instanceId !== expected)
    throw new Error("instance_changed");
}

export class Client {
  #child?: ChildProcessWithoutNullStreams;
  #remote?: { url: string; apiKey: string; pending: Set<AbortController> };
  #jobs = new Map<number, Job>();
  #nextId = 0;
  private closed = false;
  private exited?: Promise<void>;
  private constructor(private timeoutMs = 300_000) {
    deadline(timeoutMs);
  }
  static local(
    options: {
      python?: string;
      data?: string;
      timeoutMs?: number;
      maxInstances?: number;
    } = {},
  ) {
    const client = new Client(options.timeoutMs);
    if (
      options.maxInstances !== undefined &&
      (!Number.isSafeInteger(options.maxInstances) || options.maxInstances < 1)
    )
      throw new Error("invalid_max_instances");
    const child = spawn(
      options.python ?? "python3",
      ["-m", "boringbrowser", "stdio"],
      {
        stdio: "pipe",
        env: {
          ...process.env,
          BB_MAX_INSTANCES:
            options.maxInstances?.toString() ?? process.env.BB_MAX_INSTANCES,
          BB_DATA: options.data ?? process.env.BB_DATA ?? "var",
        },
      },
    );
    client.#child = child;
    const fail = () => client.#disconnect();
    createInterface({ input: child.stdout }).on("line", (line) => {
      try {
        const reply = JSON.parse(line) as Envelope & { requestId: number };
        const id = reply.requestId;
        if (!Number.isSafeInteger(id) || id <= 0 || id > client.#nextId)
          return fail();
        const job = client.#jobs.get(id);
        // A timeout can race a response already written to the pipe.
        if (!job) return;
        client.#jobs.delete(id);
        job.resolve(reply);
      } catch {
        fail();
      }
    });
    child.stderr.resume();
    child.once("error", fail);
    child.stdin.once("error", fail);
    child.stdout.once("error", fail);
    // "close" follows the last stdout message, even if "exit" fired earlier.
    client.exited = new Promise((resolve) =>
      child.once("close", () => {
        fail();
        resolve();
      }),
    );
    return client;
  }
  static remote(
    url: string,
    apiKey: string,
    options: { timeoutMs?: number } = {},
  ) {
    let base: URL;
    try {
      base = new URL(url);
    } catch {
      throw new Error("invalid_api_url");
    }
    if (
      !["http:", "https:"].includes(base.protocol) ||
      base.username ||
      base.password ||
      base.href.includes("?") ||
      base.href.includes("#")
    )
      throw new Error("invalid_api_url");
    if (typeof apiKey !== "string" || !apiKey.trim())
      throw new Error("invalid_api_key");
    const client = new Client(options.timeoutMs);
    client.#remote = {
      url: base.href.replace(/\/$/, ""),
      apiKey,
      pending: new Set(),
    };
    return client;
  }
  async call<T = unknown>(path: string, data: Payload = {}): Promise<T> {
    if (this.closed) throw new Error("driver_disconnected");
    if (
      typeof path !== "string" ||
      !path.startsWith("/") ||
      /\/\/|\.\.|[\\?#%\s]/.test(path)
    )
      throw new Error("invalid_api_path");
    if (
      path === "/v1/environments/account" ||
      (path.startsWith("/v1/environments/") && Object.hasOwn(data, "account"))
    )
      throw new Error("forbidden");
    // The saved wait is known only to the driver. Reserve its maximum in the
    // transport deadline without writing a launch override.
    const opening = path === "/v1/start" || path === "/browser/open";
    const wait = !opening
      ? 0
      : path === "/browser/open" || data.wait_ms === undefined
        ? maxWaitMs
        : data.wait_ms;
    if (
      typeof wait !== "number" ||
      !Number.isSafeInteger(wait) ||
      wait < 0 ||
      wait > maxWaitMs
    )
      throw new Error("invalid_wait");
    // A human handoff ends at the driver's deadline, not the request timeout.
    const timeout =
      path === "/v1/checkpoint" || path === "/v1/ack-pause"
        ? 0
        : this.timeoutMs + wait;
    let result: Envelope;
    if (this.#remote) {
      const body = JSON.stringify(data);
      const { url, apiKey, pending } = this.#remote;
      const headers = {
        "content-type": "application/json",
        "x-api-key": apiKey,
      };
      const controller = new AbortController();
      const { signal } = controller;
      const timer = timeout
        ? setTimeout(() => controller.abort(), timeout).unref()
        : undefined;
      pending.add(controller);
      let ok: boolean | undefined;
      try {
        const response =
          opening || !timeout
            ? await waitResponse(url + path, headers, body, signal)
            : await fetch(url + path, {
                method: "POST",
                redirect: "error",
                signal,
                headers,
                body,
              });
        ok = response.ok;
        result = (await response.json()) as Envelope;
      } catch {
        // Native errors can contain the API URL, headers or a partial response.
        if (this.closed) throw new Error("driver_disconnected");
        if (signal.aborted) throw new Error("request_timeout");
        throw new Error(
          ok === undefined ? "driver_disconnected" : "invalid_response",
        );
      } finally {
        clearTimeout(timer);
        pending.delete(controller);
      }
      if (!ok && result?.success !== false) throw new Error("request_failed");
    } else {
      const requestId = ++this.#nextId;
      const request = JSON.stringify({ requestId, path, data }) + "\n";
      if (Buffer.byteLength(request) > 1024 ** 2)
        throw new Error("request_too_large");
      // Reserve room for stop/finish even when every launch is waiting.
      if (this.#jobs.size >= (opening ? 32 : 64))
        throw new Error("driver_busy");
      result = await new Promise<Envelope>((resolve, reject) => {
        const timer = timeout
          ? setTimeout(() => {
              this.#jobs.delete(requestId);
              this.#child!.stdin.write(
                JSON.stringify({ cancel: requestId }) + "\n",
              );
              reject(new Error("request_timeout"));
            }, timeout)
          : undefined;
        this.#jobs.set(requestId, {
          resolve(value) {
            clearTimeout(timer);
            resolve(value);
          },
          reject(error) {
            clearTimeout(timer);
            reject(error);
          },
        });
        this.#child!.stdin.write(request);
      });
    }
    if (typeof result?.success !== "boolean")
      throw new Error("invalid_response");
    if (!result.success)
      throw new Error(
        typeof result.code === "string" &&
          /^[A-Za-z0-9_]{1,80}$/.test(result.code)
          ? result.code
          : "request_failed",
      );
    return result.data as T;
  }
  async groups() {
    return this.call<{ id: string; groupName: string }[]>("/v1/groups");
  }
  async environments(
    filters: { groupId?: string; name?: string; ids?: string[] } = {},
  ) {
    return this.call<ProfileInfo[]>("/v1/environments", filters);
  }
  async instances() {
    return this.call<InstanceInfo[]>("/v1/instances");
  }
  async resources({ id, instanceId }: InstanceRef) {
    return this.call<InstanceResources>("/v1/instances/resources", {
      id,
      instanceId,
    });
  }
  async create(options: Profile) {
    return this.call<ProfileInfo>("/v1/environments/create", options);
  }
  async edit(id: string, changes: Partial<Profile>) {
    return this.call<ProfileInfo>("/v1/environments/edit", {
      ...changes,
      id,
    });
  }
  async detail(id: string) {
    return this.call<ProfileInfo>("/v1/environments/detail", {
      id,
    });
  }
  /** Permanently remove a stopped profile and its data directory. */
  async delete(id: string) {
    return this.call<Record<string, never>>("/v1/environments/delete", { id });
  }
  async clearCache(ids: string[], includeExtensionCache = false) {
    return this.call<{ profiles: number; directories: number }>(
      "/v1/environments/clear-cache",
      { ids, includeExtensionCache },
    );
  }
  async cacheUsage(ids: string[], includeExtensionCache = false) {
    return this.call<CacheUsage>("/v1/environments/cache-usage", {
      ids,
      includeExtensionCache,
    });
  }
  async displays() {
    return this.call<Display[]>("/alldisplays");
  }
  async arrangeWindows({ flexible = false, ...options }: LayoutOptions) {
    if (typeof flexible !== "boolean") throw new Error("invalid_request");
    const path = flexible ? "/windowbounds/flexable" : "/windowbounds";
    return this.call<WindowLayout>(path, options);
  }
  async launch(id: string, options: Options = {}) {
    if (options.headed !== undefined && typeof options.headed !== "boolean")
      throw new Error("invalid_request");
    const { waitMs, ignoreUrls, ...rest } = options;
    const info = await this.call<Instance>("/v1/start", {
      ...rest,
      id,
      ...(waitMs === undefined ? {} : { wait_ms: waitMs }),
      ...(ignoreUrls === undefined ? {} : { ignore_urls: ignoreUrls }),
    });
    checkInstance(info, id);
    try {
      return await Session.attach(this, info);
    } catch (err) {
      await this.call("/v1/stop", { id, instanceId: info.instanceId }).catch(
        () => {},
      );
      throw err;
    }
  }
  /** Finish even on callback failure. A resident browser stays available. */
  async task<T>(
    id: string,
    callback: (session: Session) => T | PromiseLike<T>,
    options: Options = {},
  ): Promise<Awaited<T>> {
    if (typeof callback !== "function") throw new TypeError("invalid_callback");
    const start = { ...options, requireAttachment: true };
    const session = await this.launch(id, start);
    let completed = false;
    try {
      const result = await callback(session);
      completed = true;
      return result;
    } finally {
      try {
        await session.finish();
      } catch (error) {
        // A failed finish request can leave the CDP transport attached.
        // Release it locally without replaying a request or masking the task.
        await session.disconnect().catch(() => {});
        if (completed) throw error;
      }
    }
  }
  async connect(id: string, { instanceId }: { instanceId?: string } = {}) {
    if (
      instanceId !== undefined &&
      (typeof instanceId !== "string" || !instanceId)
    )
      throw new Error("invalid_request");
    const info = await this.call<Instance>("/v1/connect", { id, instanceId });
    checkInstance(info, id, instanceId);
    return Session.attach(this, info);
  }
  #disconnect() {
    this.closed = true;
    for (const controller of this.#remote?.pending ?? []) controller.abort();
    for (const job of this.#jobs.values())
      job.reject(new Error("driver_disconnected"));
    this.#jobs.clear();
    this.#child?.stdin.end();
  }
  async close() {
    if (this.closed) return this.exited;
    this.#disconnect();
    const child = this.#child;
    if (!child) return;
    // A blocked child cannot read stdin EOF. Give the driver time to clean up first.
    const terminate = setTimeout(() => child.kill("SIGTERM"), 5000);
    const kill = setTimeout(() => child.kill("SIGKILL"), 7000);
    try {
      await this.exited;
    } finally {
      clearTimeout(terminate);
      clearTimeout(kill);
    }
  }
}
export class Session {
  readonly context: BrowserContext;
  readonly #identity: InstanceRef;
  readonly #size: Instance["size"];
  readonly #preferences: Preferences;
  readonly #browsing?: Browsing;
  private constructor(
    private client: Client,
    readonly info: Instance & { preferences: Preferences },
    private browser: Browser,
  ) {
    this.context = browser.contexts()[0];
    // Public metadata is a snapshot. User edits must never retarget a command.
    this.#identity = Object.freeze({
      id: info.id,
      instanceId: info.instanceId,
    });
    this.#size = [...info.size];
    this.#preferences = { ...info.preferences };
    this.#browsing = info.browsing && { ...info.browsing };
  }
  static async attach(client: Client, info: Instance) {
    // BitBrowser-compatible replies repeat the single-use ticket in both
    // HTTP discovery URLs. Keep the original response owned by the caller.
    const snapshot: Instance & {
      preferences: Preferences;
      http?: string;
      httpUrl?: string;
    } = { ...info, preferences: { ...defaults, ...info.preferences }, ws: "" };
    delete snapshot.http;
    delete snapshot.httpUrl;
    if (Array.isArray(info.size)) snapshot.size = [...info.size];
    if (info.browsing) snapshot.browsing = { ...info.browsing };
    let browser: Browser;
    try {
      // A default CDP attachment would replace the driver's media settings.
      browser = await chromium.connectOverCDP(info.ws, {
        timeout: 30000,
        noDefaults: true,
      });
    } catch {
      // Playwright errors can contain the full URL, including the ticket.
      throw new Error("cdp_connect_failed");
    }
    if (!browser.contexts().length) {
      await browser.close().catch(() => {});
      throw new Error("missing_context");
    }
    return new Session(client, snapshot, browser);
  }
  get page() {
    return this.context.pages()[0];
  }
  async newContext(options: Proxy | ContextOptions = {}) {
    const settings: ContextOptions =
      "server" in options ? { proxy: options } : options;
    const preferences = contextPreferences(
      this.#preferences,
      settings.preferences,
    );
    let { proxy } = settings;
    let routeId: string | undefined;
    if (proxy?.server.startsWith("socks5:") && proxy?.username) {
      const route = await this.client.call<Proxy & { routeId?: string }>(
        "/v1/context-route",
        { ...this.#identity, proxy },
      );
      routeId = route.routeId;
      proxy = { server: route.server };
    }
    const release = async () => {
      if (routeId)
        await this.client
          .call("/v1/context-route/release", { ...this.#identity, routeId })
          .catch(() => {});
    };
    const [width, height] = this.#size;
    try {
      const context = await this.browser.newContext({
        proxy,
        viewport: { width, height },
        ...preferences,
      });
      try {
        await configureBrowsing(this.browser, context, this.#browsing);
      } catch {
        await context.close().catch(() => {});
        throw new Error("invalid_browsing");
      }
      if (routeId) context.once("close", release);
      return context;
    } catch (error) {
      await release();
      throw error;
    }
  }
  async checkpoint() {
    await this.client.call("/v1/checkpoint", this.#identity);
  }
  async resources() {
    return this.client.resources(this.#identity);
  }
  async disconnect() {
    if (this.browser.isConnected()) await this.browser.close();
  }
  private async end(path: string) {
    try {
      await this.client.call(path, this.#identity);
    } catch (error) {
      if (!(error instanceof Error && error.message === "not_running"))
        throw error;
    }
    await this.disconnect();
  }
  async finish() {
    await this.end("/v1/finish");
  }
  async stop() {
    await this.end("/v1/stop");
  }
}
