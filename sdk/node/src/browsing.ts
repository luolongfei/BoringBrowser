// SPDX-License-Identifier: GPL-3.0-only
import type { Browser, BrowserContext } from "playwright-core";

const permissions = {
  blockNotifications: ["notifications"],
  blockClipboard: ["clipboard-read", "clipboard-write"],
  blockClipboardRead: ["clipboard-read"],
  blockLocation: ["geolocation"],
  blockCamera: ["camera"],
  blockMicrophone: ["microphone"],
};
type Permission = keyof typeof permissions;
export type Browsing = Partial<
  Record<
    | Permission
    | "blockImages"
    | "muteAudio"
    | "limitAutoplay"
    | "disableGpu"
    | "blockTranslation"
    | "blockPasswordPrompt"
    | "doNotTrack"
    | "memorySaver"
    | "blockMedia",
    boolean
  >
> & { imageLimitKiB?: number };

// The driver applies process flags and profile preferences. Contexts created
// here also need their own permission overrides, headers and media routes.
export async function configureBrowsing(
  browser: Browser,
  context: BrowserContext,
  options?: Browsing,
) {
  if (!options) return;
  const names = (Object.keys(permissions) as Permission[]).flatMap((key) =>
    options[key] ? permissions[key] : [],
  );
  if (names.length) {
    const page = await context.newPage();
    let browserContextId;
    try {
      const target = await context.newCDPSession(page);
      const info = await target.send("Target.getTargetInfo");
      browserContextId = info.targetInfo.browserContextId;
    } finally {
      await page.close();
    }
    // Without an explicit context ID the override could affect another profile.
    if (!browserContextId) throw new Error("invalid_browsing");
    const session = await browser.newBrowserCDPSession();
    const detach = () => session.detach().catch(() => {});
    try {
      for (const name of new Set(names))
        await session.send("Browser.setPermission", {
          permission: { name },
          setting: "denied",
          browserContextId,
        });
      context.once("close", detach);
    } catch (error) {
      await detach();
      throw error;
    }
  }
  if (options.doNotTrack) await context.setExtraHTTPHeaders({ DNT: "1" });
  if (options.blockMedia)
    await context.route("**/*", (route) =>
      route.request().resourceType() === "media"
        ? route.abort("blockedbyclient")
        : route.fallback(),
    );
}
