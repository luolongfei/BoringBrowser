# Profile editor

**English** · [简体中文](editor.md)

Create and edit use the same right drawer. Select a section or scroll. Back, swipe right or Esc asks before discarding changes. Privacy mode preserves drafts until reload or sign-out.

| Section | Controls | Limits |
| --- | --- | --- |
| Basics | Name, group, tags, platform, notes, lifecycle, wait time, start URLs, copy ID | Tags save immediately. Select up to three tags and 12 HTTP(S) URLs. One process per profile. |
| Account | Store, replace or remove a username, password and 2FA secret | Viewing requires the admin password. Hidden after 60 seconds or on tab switch. No automated login, code generation or sync. |
| Cookies | Paste, group, validate, back up draft entries, discard pending entries | Clear on request, import before navigation, consume on successful launch. Manage running contexts separately. |
| Proxy | Direct, HTTP(S), SOCKS5, IPv4/IPv6 addresses, authentication, paste, reuse and check | Reuse addresses only. Address changes discard credentials. Checks require [your endpoint](deployment.en.md). No provider extraction, IP rotation, geolocation lookup or UDP relay. |
| Browsing | Local start page, block images or media, mute, deny notifications and clipboard, restore tabs, clean up on launch | All image sizes. Media blocking disables HTTP caching. Service workers can handle requests outside routing. |
| Performance | Hardware acceleration, Memory Saver, suppress translation and password prompts | The last three require full Chromium. Savings depend on workload and idle time. |
| Browser settings | System info, viewport, language, time zone, appearance, motion, permissions and DNT | Only the test viewport can be randomized. Browser, hardware, graphics, media and automation identifiers remain native. |

## Data

- Use authorized data. Protect `vault.key` and `settings.bin` together. Browser directories, cookie exports and clipboard contents need separate protection.
- Restore HTTP(S) origins and paths only. Start URLs take priority, up to 12 distinct pages in total. Clearing history disables restore.
- Temporary sessions use a fresh directory. Extension package cleanup preserves installed extensions. Cleanup may already have run if launch fails.
- Cloud sync, IP change monitoring, managed Chrome sign-in, arbitrary flags and engine switching are unavailable.

Based on BitBrowser 7.2.1's edit window and its [guide](https://doc.bitbrowser.cn/help1/chuang-kou-guan-li/liu-lan-qi-chuang-kou-gong-neng-gai-shu). See [API coverage](bitbrowser-api-compatibility.md).
