// SPDX-License-Identifier: GPL-3.0-only
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { createInterface } from "node:readline";
import { chromium, type Browser, type BrowserContext } from "playwright-core";

export type Mode = "temporary" | "persistent" | "resident";
export type Policy = "auto" | "fixed" | "random";
export type Proxy = { server: string; username?: string; password?: string };
export type Options = {
  mode?: Mode;
  policy?: Policy;
  proxy?: Proxy;
  waitMs?: number;
};
export type Profile = {
  name: string;
  groupId?: string;
  remark?: string;
  mode?: Mode;
  policy?: Policy;
  size?: number[];
  urls?: string[];
  proxy?: Proxy | null;
};
export type Instance = {
  id: string;
  instanceId: string;
  /** A single-use CDP ticket. Empty on an attached Session. */
  ws: string;
  mode: Mode;
  policy: Policy;
  size: [number, number];
};
type Payload = Record<string, unknown>;
type Envelope = { success: boolean; data: unknown; code?: string };
type Job = {
  resolve: (r: Envelope) => void;
  reject: (reason: Error) => void;
};

function deadline(value: number) {
  if (!Number.isSafeInteger(value) || value < 1 || value > 2_000_000_000)
    throw new Error("invalid_timeout");
  return value;
}

export class Client {
  #child?: ChildProcessWithoutNullStreams;
  #remote?: { url: string; apiKey: string };
  private queue: Job[] = [];
  private closed = false;
  private exited?: Promise<void>;
  private constructor(private timeoutMs = 300_000) {
    deadline(timeoutMs);
  }
  static local(
    options: { python?: string; data?: string; timeoutMs?: number } = {},
  ) {
    const client = new Client(options.timeoutMs);
    const child = spawn(
      options.python ?? "python3",
      ["-m", "boringbrowser", "stdio"],
      {
        stdio: "pipe",
        env: {
          ...process.env,
          BB_DATA: options.data ?? process.env.BB_DATA ?? "var",
        },
      },
    );
    client.#child = child;
    const fail = () => {
      client.closed = true;
      for (const job of client.queue.splice(0))
        job.reject(new Error("driver_disconnected"));
      child.stdin.end();
    };
    createInterface({ input: child.stdout }).on("line", (line) => {
      try {
        const reply = JSON.parse(line);
        client.queue.shift()?.resolve(reply);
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
      base.search ||
      base.hash
    )
      throw new Error("invalid_api_url");
    const client = new Client(options.timeoutMs);
    client.#remote = { url: base.href.replace(/\/$/, ""), apiKey };
    return client;
  }
  async call<T = unknown>(path: string, data: Payload = {}): Promise<T> {
    if (this.closed) throw new Error("driver_disconnected");
    if (!path.startsWith("/") || path.startsWith("//"))
      throw new Error("invalid_api_path");
    const wait = path === "/v1/start" ? (data.wait_ms ?? 0) : 0;
    if (
      typeof wait !== "number" ||
      !Number.isSafeInteger(wait) ||
      wait < 0 ||
      wait > 3600000
    )
      throw new Error("invalid_wait");
    // A human handoff ends at the driver's deadline, not the request timeout.
    const timeout =
      path === "/v1/checkpoint" || path === "/v1/ack-pause"
        ? 0
        : this.timeoutMs + wait;
    let result: Envelope;
    if (this.#remote) {
      const signal = timeout ? AbortSignal.timeout(timeout) : undefined;
      const body = JSON.stringify(data);
      let response: Response;
      try {
        response = await fetch(this.#remote.url + path, {
          method: "POST",
          redirect: "error",
          signal,
          headers: {
            "content-type": "application/json",
            "x-api-key": this.#remote.apiKey,
          },
          body,
        });
      } catch {
        throw new Error(
          signal?.aborted ? "request_timeout" : "driver_disconnected",
        );
      }
      try {
        result = (await response.json()) as Envelope;
      } catch {
        throw new Error(
          signal?.aborted ? "request_timeout" : "invalid_response",
        );
      }
      if (!response.ok && result?.success !== false)
        throw new Error("request_failed");
    } else {
      const request = JSON.stringify({ path, data }) + "\n";
      result = await new Promise<Envelope>((resolve, reject) => {
        // Keep the FIFO slot after timeout. The stdio protocol has no request IDs,
        // so removing it would deliver a late reply to another caller.
        const timer = timeout
          ? setTimeout(() => reject(new Error("request_timeout")), timeout)
          : undefined;
        this.queue.push({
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
  async create(options: Profile) {
    return this.call<Profile & { id: string }>(
      "/v1/environments/create",
      options,
    );
  }
  async launch(id: string, options: Options = {}) {
    const { waitMs, ...rest } = options;
    const info = await this.call<Instance>("/v1/start", {
      id,
      ...rest,
      wait_ms: waitMs ?? 0,
    });
    try {
      return await Session.attach(this, info);
    } catch (err) {
      if (info?.instanceId)
        await this.call("/v1/stop", { id, instanceId: info.instanceId }).catch(
          () => {},
        );
      throw err;
    }
  }
  async connect(id: string) {
    return Session.attach(
      this,
      await this.call<Instance>("/v1/connect", { id }),
    );
  }
  async close() {
    if (this.closed) return this.exited;
    this.closed = true;
    const child = this.#child;
    if (!child) return;
    child.stdin.end();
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
  private constructor(
    private client: Client,
    readonly info: Instance,
    private browser: Browser,
  ) {
    this.context = browser.contexts()[0];
  }
  static async attach(client: Client, info: Instance) {
    let browser: Browser;
    try {
      browser = await chromium.connectOverCDP(info.ws, { timeout: 30000 });
    } catch {
      // Playwright errors can contain the full URL, including the ticket.
      throw new Error("cdp_connect_failed");
    }
    if (!browser.contexts().length) {
      await browser.close().catch(() => {});
      throw new Error("missing_context");
    }
    return new Session(client, { ...info, ws: "" }, browser);
  }
  private ref() {
    return { id: this.info.id, instanceId: this.info.instanceId };
  }
  get page() {
    return this.context.pages()[0];
  }
  async newContext(proxy?: Proxy) {
    let routeId: string | undefined;
    if (proxy?.server.startsWith("socks5:") && proxy?.username) {
      const route = await this.client.call<Proxy & { routeId?: string }>(
        "/v1/context-route",
        { ...this.ref(), proxy },
      );
      routeId = route.routeId;
      proxy = { server: route.server };
    }
    const release = async () => {
      if (routeId)
        await this.client
          .call("/v1/context-route/release", { ...this.ref(), routeId })
          .catch(() => {});
    };
    const [width, height] = this.info.size;
    try {
      const context = await this.browser.newContext({
        proxy,
        viewport: { width, height },
      });
      if (routeId) context.once("close", release);
      return context;
    } catch (error) {
      await release();
      throw error;
    }
  }
  async checkpoint() {
    await this.client.call("/v1/checkpoint", this.ref());
  }
  async disconnect() {
    if (this.browser.isConnected()) await this.browser.close();
  }
  private async end(path: string) {
    try {
      await this.client.call(path, this.ref());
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
