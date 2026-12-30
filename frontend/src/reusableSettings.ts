// SPDX-License-Identifier: GPL-3.0-only
import type { Browsing, Env, Startup } from "./api";
import type { Protocol } from "./proxyFields";

// This list is deliberately independent of API growth. Never spread a profile,
// runtime instance, proxy, or URL into a new environment.
const flags = [
  "blockImages",
  "imageLimitKiB",
  "diskCacheMiB",
  "blockMedia",
  "limitAutoplay",
  "muteAudio",
  "disableGpu",
  "blockNotifications",
  "blockClipboard",
  "blockClipboardRead",
  "blockLocation",
  "blockCamera",
  "blockMicrophone",
  "blockTranslation",
  "blockPasswordPrompt",
  "doNotTrack",
  "memorySaver",
] as const;

export function reusableSettings(source: Env) {
  const browsing: Browsing = {};
  for (const flag of flags) {
    const value = source.browsing?.[flag];
    if (flag === "imageLimitKiB" || flag === "diskCacheMiB") {
      if (typeof value === "number") browsing[flag] = value;
    } else if (typeof value === "boolean") browsing[flag] = value;
  }
  const launch = source.startup ?? {};
  const startup: Startup = {};
  for (const flag of ["showHome", "restoreTabs", "requireNetwork"] as const)
    if (typeof launch[flag] === "boolean") startup[flag] = launch[flag];
  if (launch.waitMs !== undefined) startup.waitMs = launch.waitMs;
  if (launch.windowSize) startup.windowSize = [...launch.windowSize];

  // An existing route must never turn into a silent direct connection.
  let protocol: Protocol = "direct";
  const server = source.proxy?.server ?? source.instance?.proxyServer;
  if (server) {
    const scheme = server.split(":", 1)[0];
    protocol = scheme === "socks5" || scheme === "https" ? scheme : "http";
  }
  return {
    protocol,
    fields: {
      groupId: source.groupId,
      tags: [...(source.tags ?? [])],
      mode: source.mode,
      policy: source.policy,
      size: [...source.size],
      locale: source.locale ?? "",
      timezoneId: source.timezoneId ?? "",
      colorScheme: source.colorScheme ?? "system",
      reducedMotion: source.reducedMotion ?? "system",
      browsing,
      startup,
    },
  };
}

export type ReusableSettings = ReturnType<typeof reusableSettings>;
