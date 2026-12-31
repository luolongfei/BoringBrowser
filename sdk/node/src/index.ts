// SPDX-License-Identifier: GPL-3.0-only
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { request as http, type IncomingMessage } from "node:http";
import { request as https } from "node:https";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import { json } from "node:stream/consumers";
import type { Browser, BrowserContext } from "playwright-core";
import { configureBrowsing, type Browsing } from "./browsing.js";
import { publicCodes } from "./wireCodes.js";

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
/** A one-time URL requires explicitly skipping the profile's startup pages. */
type StartupPages =
  | { ignoreUrls?: boolean; startUrl?: never }
  | { ignoreUrls: true; startUrl: string };
export type Options = ContextOptions &
  StartupPages & {
    mode?: Mode;
    policy?: Policy;
    browsing?: Browsing;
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
  /** The driver uses X11 coordinates until a desktop window is available. */
  source: "x11" | "cdp";
  isPrimary: boolean;
  rotation: 0 | 90 | 180 | 270;
  monochrome: boolean;
  depthPerComponent: number;
  /** Zero when the underlying display API did not report a refresh rate. */
  displayFrequency: number;
  colorSpace: string;
  accelerometerSupport: "unknown" | "available" | "unavailable";
  touchSupport: "unknown" | "available" | "unavailable";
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
export type GroupInfo = { id: string; groupName: string; sortNum?: number };
export type TagInfo = { id: string; tagName: string; tagColor: string };
const rpaStates = [
  "idle",
  "starting",
  "running",
  "stopping",
  "completed",
  "stopped",
  "failed",
] as const;
export type RpaState = (typeof rpaStates)[number];
export type RpaReceipt = Readonly<{
  id: string;
  browserId: string;
  state: RpaState;
  runId: string | null;
  instanceId?: string;
  error?: string;
}>;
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
type LaunchOwner = InstanceRef & { readonly ifStartId?: string };
type RouteRef = InstanceRef & { readonly routeId: string };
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

function validId(value: unknown): value is string {
  return typeof value === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(value);
}

function validRunId(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f]{32}$/.test(value);
}

// Mixing HTTP or compatibility spellings into SDK options can drop a URL.
function hasRawUrlOptions(options: object) {
  return (
    "start_url" in options ||
    "ignore_urls" in options ||
    "newPageUrl" in options ||
    "ignoreDefaultUrls" in options
  );
}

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

// fetch can resend a POST on HTTP 421. Submit each command exactly once.
// A held launch or checkpoint must not occupy a control request's connection.
async function postResponse(
  url: string,
  headers: Record<string, string>,
  body: string,
  signal: AbortSignal,
  isolated: boolean,
) {
  const request = url.startsWith("https:") ? https : http;
  const response = await new Promise<IncomingMessage>((resolve, reject) => {
    request(
      url,
      {
        method: "POST",
        headers: { ...headers, "content-length": Buffer.byteLength(body) },
        signal,
        agent: isolated ? false : undefined,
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

// Resolve synchronously before requesting a short-lived CDP ticket. This keeps
// launch/connect ordered with later commands. Node caches the loaded module.
const require = createRequire(import.meta.url);
function loadChromium() {
  try {
    const runtime: typeof import("playwright-core") = require("playwright-core");
    if (typeof runtime.chromium?.connectOverCDP === "function")
      return runtime.chromium;
  } catch {
    // Keep local paths and loader diagnostics out of public connection errors.
  }
  throw new Error("cdp_connect_failed");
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

function instanceKey({ id, instanceId }: InstanceRef) {
  return JSON.stringify([id, instanceId]);
}

// Like Session methods, direct commands on session.info keep targeting the
// original generation. Plain rows and user-created references use their fields.
const snapshotRefs = new WeakMap<InstanceRef, InstanceRef>();

function launchOwner(info: Instance, id: string): LaunchOwner {
  checkInstance(info, id);
  const owner = { id, instanceId: info.instanceId };
  if (!("startId" in info)) return Object.freeze(owner); // Older drivers.
  const { startId } = info;
  if (typeof startId !== "string" || !/^[0-9a-f]{32}$/.test(startId))
    throw new Error("invalid_response");
  return Object.freeze({ ...owner, ifStartId: startId });
}

async function endSession(
  client: Client,
  session: Session,
  path: "/v1/stop" | "/v1/finish",
  identity: InstanceRef,
) {
  try {
    await client.call(path, identity);
    markExplicitEnd(client, identity);
  } catch (error) {
    if (!(error instanceof Error && error.message === "not_running"))
      throw error;
  }
  await session.disconnect();
}

// Session methods need access to client state without exposing it to callers.
let disconnected: (client: Client) => boolean;
let markExplicitEnd: (client: Client, instance: InstanceRef) => void;
let releaseRoute: (client: Client, route: RouteRef) => Promise<void>;

export class Client {
  #child?: ChildProcessWithoutNullStreams;
  #remote?: { url: string; apiKey: string; pending: Set<AbortController> };
  #jobs = new Map<number, Job>();
  #starting = new Set<LaunchOwner>();
  #taskOwners = new WeakMap<Session, LaunchOwner>();
  #unfinished = new Set<string>();
  #nextId = 0;
  private closed = false;
  static {
    disconnected = (client) => client.closed;
    markExplicitEnd = (client, instance) => {
      if (client.#unfinished.size)
        client.#unfinished.delete(instanceKey(instance));
    };
    releaseRoute = (client, route) => {
      const path = "/v1/context-route/release";
      // Only select a fresh transport before submitting a release. Never replay.
      return client.closed
        ? client.#releaseOwned(route, path)
        : client.call<void>(path, route).catch(() => {});
    };
  }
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
      maxStarting?: number;
    } = {},
  ) {
    const client = new Client(options.timeoutMs);
    if (
      options.maxInstances !== undefined &&
      (!Number.isSafeInteger(options.maxInstances) || options.maxInstances < 1)
    )
      throw new Error("invalid_max_instances");
    if (
      options.maxStarting !== undefined &&
      (!Number.isSafeInteger(options.maxStarting) || options.maxStarting < 1)
    )
      throw new Error("invalid_max_starting");
    const child = spawn(
      options.python ?? "python3",
      ["-m", "boringbrowser", "stdio"],
      {
        stdio: "pipe",
        env: {
          ...process.env,
          BB_MAX_INSTANCES:
            options.maxInstances?.toString() ?? process.env.BB_MAX_INSTANCES,
          BB_MAX_STARTING:
            options.maxStarting?.toString() ?? process.env.BB_MAX_STARTING,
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
  #publicCode(code: unknown) {
    return typeof code === "string" &&
      code !== this.#remote?.apiKey.trim() &&
      publicCodes.has(code)
      ? code
      : "request_failed";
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
    const profileWait = path === "/v1/start" || path === "/browser/open";
    const opening = profileWait || path === "/rpa/run";
    const wait = !profileWait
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
        const response = await postResponse(
          url + path,
          headers,
          body,
          signal,
          opening || !timeout,
        );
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
    if (!result.success) throw new Error(this.#publicCode(result.code));
    return result.data as T;
  }
  async #rpa(path: string, id: string, ifRunId?: string): Promise<RpaReceipt> {
    if (!validId(id)) throw new Error("invalid_id");
    const row = await this.call<RpaReceipt>(
      path,
      ifRunId === undefined ? { id } : { id, ifRunId },
    );
    if (
      row?.id !== id ||
      !validId(row.browserId) ||
      !rpaStates.includes(row.state) ||
      (path === "/rpa/run" && row.state === "idle") ||
      (row.state === "idle" ? row.runId !== null : !validRunId(row.runId)) ||
      ("instanceId" in row && !validId(row.instanceId))
    )
      throw new Error("invalid_response");
    if (ifRunId !== undefined && ifRunId !== row.runId)
      throw new Error("instance_changed");
    return {
      id,
      browserId: row.browserId,
      state: row.state,
      runId: row.runId,
      ...("instanceId" in row && { instanceId: row.instanceId }),
      ...("error" in row && { error: this.#publicCode(row.error) }),
    };
  }
  /** Start a registered task. The receipt acknowledges page readiness. */
  runRpa(id: string): Promise<RpaReceipt> {
    return this.#rpa("/rpa/run", id);
  }
  /** Read the current or last state without changing the run. */
  rpaStatus(id: string): Promise<RpaReceipt> {
    return this.#rpa("/v1/rpa/status", id);
  }
  /** Pass the launch runId to avoid stopping a later run of this task. */
  async stopRpa(
    id: string,
    options?: { ifRunId: string },
  ): Promise<RpaReceipt> {
    if (options === undefined) return this.#rpa("/rpa/stop", id);
    if (
      !options ||
      typeof options !== "object" ||
      Array.isArray(options) ||
      !Object.hasOwn(options, "ifRunId") ||
      Object.keys(options).length !== 1
    )
      throw new Error("invalid_request");
    const { ifRunId } = options;
    if (!validRunId(ifRunId)) throw new Error("invalid_id");
    return this.#rpa("/rpa/stop", id, ifRunId);
  }
  async groups() {
    return this.call<GroupInfo[]>("/v1/groups");
  }
  async createGroup(name: string, { sortNum }: { sortNum?: number } = {}) {
    return this.call<{ id: string }>("/group/add", {
      groupName: name,
      sortNum,
    });
  }
  async editGroup(
    id: string,
    name: string,
    { sortNum }: { sortNum?: number } = {},
  ) {
    return this.call<{ id: string }>("/group/edit", {
      id,
      groupName: name,
      sortNum,
    });
  }
  async deleteGroup(id: string) {
    return this.call<{ id: string }>("/group/delete", { id });
  }
  async tags() {
    return this.call<TagInfo[]>("/browserTag/list");
  }
  async createTag(name: string, color: string) {
    return this.call<TagInfo>("/browserTag/create", {
      tagName: name,
      tagColor: color,
    });
  }
  async editTag(
    id: string,
    { name, color }: { name?: string; color?: string },
  ) {
    return this.call<TagInfo>("/browserTag/update", {
      id,
      tagName: name,
      tagColor: color,
    });
  }
  async deleteTag(id: string) {
    return this.call<Record<string, never>>("/browserTag/delete", { id });
  }
  /** Apply both changes in one request, preserving the other tags in order. */
  async updateTags(
    env: string,
    {
      add = [],
      remove = [],
    }: {
      add?: readonly string[];
      remove?: readonly string[];
    } = {},
  ) {
    return this.call<Record<string, never>>("/browserTag/updateRelation", {
      browserId: env,
      addTagIds: add,
      removeTagIds: remove,
    });
  }
  /** Omit ids for all matches. An empty array selects none. */
  async environments(
    filters: { groupId?: string; name?: string; ids?: readonly string[] } = {},
  ) {
    if (!filters || typeof filters !== "object" || Array.isArray(filters))
      throw new Error("invalid_request");
    let empty = false;
    if ("ids" in filters) {
      const { ids } = filters;
      if (!Array.isArray(ids)) throw new Error("invalid_request");
      const selected = [...ids];
      for (const id of selected) {
        if (!validId(id)) throw new Error("invalid_id");
      }
      filters = { ...filters, ids: selected };
      empty = selected.length === 0;
    }
    const rows = await this.call<ProfileInfo[]>("/v1/environments", filters);
    // Older drivers treated an empty selection as an unrestricted query.
    return empty ? [] : rows;
  }
  async instances() {
    return this.call<InstanceInfo[]>("/v1/instances");
  }
  /** Stop the listed generation, including a resident browser, without CDP. */
  stop(instance: InstanceRef) {
    return this.#endInstance("/v1/stop", instance);
  }
  /** Finish without attaching to CDP. A resident browser stays open. */
  finish(instance: InstanceRef) {
    return this.#endInstance("/v1/finish", instance);
  }
  async #endInstance(path: "/v1/stop" | "/v1/finish", instance: InstanceRef) {
    instance = snapshotRefs.get(instance) ?? instance;
    if (
      !instance ||
      typeof instance !== "object" ||
      Array.isArray(instance) ||
      !Object.hasOwn(instance, "id") ||
      !Object.hasOwn(instance, "instanceId")
    )
      throw new Error("invalid_request");
    const { id, instanceId } = instance;
    if (
      typeof id !== "string" ||
      !/^[A-Za-z0-9_-]{1,64}$/.test(id) ||
      typeof instanceId !== "string" ||
      !/^[0-9a-f]{32}$/.test(instanceId)
    )
      throw new Error("invalid_request");
    const ref = { id, instanceId };
    const result = await this.call<Record<string, never>>(path, ref);
    markExplicitEnd(this, ref);
    return result;
  }
  async resources(instance: InstanceRef) {
    const { id, instanceId } = snapshotRefs.get(instance) ?? instance;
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
  #prepareAttachment() {
    if (this.closed) throw new Error("driver_disconnected");
    loadChromium();
  }
  async #releaseOwned(
    owner: LaunchOwner | RouteRef,
    path: "/v1/stop" | "/v1/finish" | "/v1/context-route/release",
  ) {
    // Give cleanup its own bounded request, independent of close() cancellation.
    if (!this.#remote) {
      if (!this.closed) await this.call(path, owner).catch(() => {});
      return;
    }
    const { url, apiKey } = this.#remote;
    const cleanup = Client.remote(url, apiKey, {
      timeoutMs: Math.min(this.timeoutMs, 5000),
    });
    try {
      await cleanup.call(path, owner).catch(() => {});
    } finally {
      await cleanup.close();
    }
  }
  async launch(id: string, options: Options = {}) {
    if (options.headed !== undefined && typeof options.headed !== "boolean")
      throw new Error("invalid_request");
    const { waitMs, ignoreUrls, startUrl, ...rest } = options;
    if (
      hasRawUrlOptions(options) ||
      ("startUrl" in options &&
        (ignoreUrls !== true || typeof startUrl !== "string"))
    )
      throw new Error("invalid_url_override");
    this.#prepareAttachment();
    const info = await this.call<Instance>("/v1/start", {
      ...rest,
      id,
      ...(waitMs === undefined ? {} : { wait_ms: waitMs }),
      ...(ignoreUrls === undefined ? {} : { ignore_urls: ignoreUrls }),
      ...(startUrl === undefined ? {} : { start_url: startUrl }),
    });
    const owner = launchOwner(info, id);
    this.#starting.add(owner);
    try {
      const session = await Session.attach(this, info);
      if (this.closed) {
        await session.disconnect().catch(() => {});
        throw new Error("driver_disconnected");
      }
      if ("requireAttachment" in rest && rest.requireAttachment === true)
        this.#taskOwners.set(session, owner);
      this.#starting.delete(owner);
      return session;
    } catch (err) {
      if (this.#starting.delete(owner))
        await this.#releaseOwned(owner, "/v1/stop");
      else if (this.#remote) await this.exited;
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
    const owner = this.#taskOwners.get(session);
    this.#taskOwners.delete(session);
    if (this.closed) {
      // close() can run between launch resolving and this continuation.
      await session.disconnect().catch(() => {});
      if (owner) await this.#releaseOwned(owner, "/v1/stop");
      throw new Error("driver_disconnected");
    }
    const key = owner && instanceKey(owner);
    if (key) this.#unfinished.add(key);
    let completed = false;
    try {
      const result = await callback(session);
      completed = true;
      return result;
    } finally {
      try {
        if (key && !this.#unfinished.delete(key)) {
          // This client already ended this generation. Only release our CDP.
          if (this.closed) throw new Error("driver_disconnected");
          await session.disconnect();
        } else if (this.closed && this.#remote && owner) {
          // The callback ran. Honor the selected lifecycle, including resident.
          await this.#releaseOwned(owner, "/v1/finish");
          throw new Error("driver_disconnected");
        } else if (owner) {
          // Only explicit session cleanup treats an absent instance as success.
          await this.call("/v1/finish", owner);
          await session.disconnect();
        } else await session.finish();
      } catch (error) {
        // A failed finish request can leave the CDP transport attached.
        // Release it locally without replaying a request or masking the task.
        await session.disconnect().catch(() => {});
        if (completed) throw error;
      }
    }
  }
  async connect(id: string, options: { instanceId?: string } = {}) {
    if (!options || typeof options !== "object" || Array.isArray(options))
      throw new Error("invalid_request");
    if (
      hasRawUrlOptions(options) ||
      "startUrl" in options ||
      "ignoreUrls" in options
    )
      throw new Error("invalid_url_override");
    const { instanceId } = options;
    if (
      instanceId !== undefined &&
      (typeof instanceId !== "string" || !instanceId)
    )
      throw new Error("invalid_request");
    this.#prepareAttachment();
    const info = await this.call<Instance>("/v1/connect", { id, instanceId });
    checkInstance(info, id, instanceId);
    const session = await Session.attach(this, info);
    if (this.closed) {
      await session.disconnect().catch(() => {});
      throw new Error("driver_disconnected");
    }
    return session;
  }
  /** Borrow an existing instance. Release only the CDP connection on exit. */
  async withConnection<T>(
    id: string,
    callback: (session: Session) => T | PromiseLike<T>,
    options?: { instanceId?: string },
  ): Promise<Awaited<T>> {
    if (typeof callback !== "function") throw new TypeError("invalid_callback");
    const session = await this.connect(id, options);
    let completed = false;
    try {
      // close() may run after connect resolves but before callback delivery.
      if (this.closed) throw new Error("driver_disconnected");
      const result = await callback(session);
      completed = true;
      return result;
    } finally {
      try {
        await session.disconnect();
      } catch (error) {
        if (completed) throw error;
      }
    }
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
    if (!child) {
      // Only unclaimed launches belong to us. Manual connections and sessions
      // already delivered to callers remain under their original ownership.
      const pending = [...this.#starting];
      this.#starting.clear();
      if (pending.length)
        this.exited = Promise.all(
          pending.map((owner) => this.#releaseOwned(owner, "/v1/stop")),
        ).then(() => {});
      return this.exited;
    }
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
  #routes?: Set<() => Promise<void>>;
  #disconnecting?: Promise<void>;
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
    snapshotRefs.set(info, this.#identity);
    this.#size = [...info.size];
    this.#preferences = { ...info.preferences };
    this.#browsing = info.browsing && { ...info.browsing };
  }
  static async attach(client: Client, info: Instance) {
    if (disconnected(client)) throw new Error("driver_disconnected");
    // BitBrowser-compatible replies repeat the single-use ticket in both
    // HTTP discovery URLs. Keep the original response owned by the caller.
    const snapshot: Instance & {
      preferences: Preferences;
      http?: string;
      httpUrl?: string;
      startId?: string;
    } = { ...info, preferences: { ...defaults, ...info.preferences }, ws: "" };
    delete snapshot.http;
    delete snapshot.httpUrl;
    delete snapshot.startId;
    if (Array.isArray(info.size)) snapshot.size = [...info.size];
    if (info.browsing) snapshot.browsing = { ...info.browsing };
    let browser: Browser;
    try {
      // A default CDP attachment would replace the driver's media settings.
      browser = await loadChromium().connectOverCDP(info.ws, {
        timeout: 30000,
        noDefaults: true,
      });
    } catch {
      // Playwright errors can contain the full URL, including the ticket.
      throw new Error(
        disconnected(client) ? "driver_disconnected" : "cdp_connect_failed",
      );
    }
    try {
      if (disconnected(client)) throw new Error("driver_disconnected");
      if (!browser.isConnected()) throw new Error("cdp_connect_failed");
      if (!browser.contexts().length) throw new Error("missing_context");
      return new Session(client, snapshot, browser);
    } catch (error) {
      await browser.close().catch(() => {});
      throw error;
    }
  }
  get page() {
    return this.context.pages()[0];
  }
  #checkContext(context?: BrowserContext) {
    if (
      this.#disconnecting ||
      !this.browser.isConnected() ||
      context?.isClosed()
    )
      throw new Error("task_ended");
  }
  async newContext(options: Proxy | ContextOptions = {}) {
    this.#checkContext();
    const settings: ContextOptions =
      "server" in options ? { proxy: options } : options;
    const preferences = contextPreferences(
      this.#preferences,
      settings.preferences,
    );
    let { proxy } = settings;
    let context: BrowserContext | undefined;
    let release: (() => Promise<void>) | undefined;
    if (proxy?.server.startsWith("socks5:") && proxy?.username) {
      const route = await this.client.call<Proxy & { routeId?: string }>(
        "/v1/context-route",
        { ...this.#identity, proxy },
      );
      proxy = { server: route.server };
      const { routeId } = route;
      if (routeId) {
        const routes = (this.#routes ??= new Set());
        let pending: Promise<void> | undefined;
        // Context close and CDP disconnect can race. Join one release per route.
        const cleanup = () => {
          context?.off("close", cleanup);
          return (pending ??= releaseRoute(this.client, {
            ...this.#identity,
            routeId,
          }).finally(() => routes.delete(cleanup)));
        };
        routes.add(cleanup);
        release = cleanup;
      }
    }
    const [width, height] = this.#size;
    try {
      if (release) this.#checkContext();
      context = await this.browser.newContext({
        proxy,
        viewport: { width, height },
        ...preferences,
      });
      this.#checkContext(context);
      try {
        await configureBrowsing(this.browser, context, this.#browsing);
      } catch {
        this.#checkContext(context);
        await context.close().catch(() => {});
        throw new Error("invalid_browsing");
      }
      this.#checkContext(context);
      if (release) context.once("close", release);
      return context;
    } catch (error) {
      if (release) await release();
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
    if (this.#disconnecting) return this.#disconnecting;
    try {
      this.#disconnecting = this.#detach();
      await this.#disconnecting;
    } finally {
      this.#disconnecting = undefined;
    }
  }
  async #detach() {
    try {
      if (this.browser.isConnected()) await this.browser.close();
    } finally {
      if (this.#routes?.size && !this.browser.isConnected())
        await Promise.all(Array.from(this.#routes, (release) => release()));
    }
  }
  async finish() {
    await endSession(this.client, this, "/v1/finish", this.#identity);
  }
  async stop() {
    await endSession(this.client, this, "/v1/stop", this.#identity);
  }
}
