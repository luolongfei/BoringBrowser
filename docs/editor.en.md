# Profile editor

**English** · [简体中文](editor.md)

Create and edit use the same right drawer. Select a section or scroll. Back, swipe right or Esc asks before discarding changes. Privacy mode preserves drafts until reload or sign-out. After a conflict, reopen the profile to see the latest settings.

| Section | Controls | Limits |
| --- | --- | --- |
| Basics | Name, group, tags, platform, notes, lifecycle, wait time, start URLs, copy ID | New groups and tags persist even if you discard the profile draft. Select up to three tags and 12 HTTP(S) URLs. One instance per profile. Wait 0–3,600 s with millisecond precision. |
| Account | Store, replace or remove a username, password and 2FA secret | Viewing requires the admin password. Hidden after 60 seconds or on tab switch. No automated login, code generation or sync. |
| Cookies | Paste, group, validate, back up draft entries, discard pending entries | Clear on request, import before navigation, consume on successful launch. Manage running contexts separately. |
| Proxy | Direct, HTTP(S), SOCKS5, IPv4/IPv6, authentication, paste, copy address, library and checks | Copy an address from a profile or a complete route from the encrypted library. Checks require [your endpoint](deployment.en.md). |
| Launch check | Stop on connection failure | Send HEAD over the selected route to your endpoint. A timeout, TLS failure or non-2xx response blocks cookie import and start pages. |
| Proxy library | Save, find, select and delete named routes | Admin only. Changes apply immediately. Deletion leaves existing profiles intact. Address changes discard credentials. |
| Browsing | Local start page, block images, mute, deny notifications, clipboard permissions, restore tabs, clean up on launch | Block clipboard reads or both reads and writes. |
| Images | Block all or set a KiB threshold | Only HTTP(S) image responses with a declared size at or above the threshold are blocked. Unknown sizes pass. Bytes may already have been sent. |
| Media | Limit autoplay with sound or block media requests | The first allows muted autoplay and preloading. The second blocks requests classified as media and preserves HTTP caching for other resources. |
| Desktop window | System default, nine presets or custom dimensions | Affects only the initial size of a visible window. Headless viewports are independent. |
| Performance | Hardware acceleration, Memory Saver, suppress translation and password prompts | The last three require full Chromium. Savings depend on workload and idle time. |
| Browser settings | System info, viewport, language, time zone, appearance, motion, permissions and DNT | Only the test viewport can be randomized. Browser, hardware, graphics, media and automation identifiers remain native. |

Tab enters the selected section. Paste one URL per line, or preview comma splitting. In the list, remove duplicates or reorder with Alt + ↑ / ↓.

In **Groups**, lower sort values appear first. Blank counts as zero. Open **Tag management** to search, rename, recolor and check usage. Remove all references before deleting a tag. If a selected group or tag was renamed elsewhere, saving keeps your draft open.

Select up to 100 stopped profiles across pages. Preview group and tag changes before saving the whole batch. Preview cache size and free space on the driver volume. Below 10% free space, the console warns you. It never clears data automatically.

Open **Running → Resource usage** for Linux browser tree PSS, CPU and process count. Each page measures up to 12 instances once. Subtotals exclude missing values. For one profile, select **Measure** in its details.

## Data

- Use authorized data. Protect `vault.key` and `settings.bin` together. Browser directories, cookie exports and clipboard contents need separate protection.
- Restore HTTP(S) origins and paths only. Start URLs take priority, up to 12 distinct pages in total. An explicit URL takes precedence over a restored path on the same origin. One-off URLs do not enter tab restoration. Clearing history disables restore. Closing a window preserves its last snapshot. Closing the final tab and immediately quitting can restore it.
- Temporary sessions use a fresh directory. Extension package cleanup preserves installed extensions. Cleanup may already have run if launch fails.
- Provider extraction, IP rotation, geolocation lookup, UDP relay, cloud sync, IP change monitoring, managed Chrome sign-in, arbitrary flags and engine switching are unavailable.

Based on BitBrowser 7.2.1's edit window and its [guide](https://doc.bitbrowser.cn/help1/chuang-kou-guan-li/liu-lan-qi-chuang-kou-gong-neng-gai-shu). See [API coverage](bitbrowser-api-compatibility.md).
