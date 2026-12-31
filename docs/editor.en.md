# Profile editor

**English** · [简体中文](editor.md)

Create and edit use the same right drawer. Select a section or scroll. Back, swipe right or Esc asks before discarding changes. Privacy mode preserves drafts until reload or sign-out.

| Section | Controls | Limits |
| --- | --- | --- |
| Basics | Name, group, tags, platform, notes, lifecycle, wait time, start URLs, copy ID | New groups and tags persist even if you discard the profile draft. Select up to three tags and 12 HTTP(S) URLs. One instance per profile. Wait 0–3,600 s with millisecond precision. |
| Account | Store, replace or remove a username, password and 2FA secret | Replacement clears omitted fields. Use Remove to clear all. Viewing requires the admin password. Hidden after 60 seconds or on tab switch. No automated login, code generation or sync. |
| Duplicate usernames | Opt in when adding or replacing an account. Confirm the admin password on save. | Exact, case-sensitive match across all groups and platforms except this profile. A match keeps the draft and hides other accounts. Uncheck to allow duplicates. |
| Cookies | Paste, group, validate, back up draft entries, discard pending entries | Clear on request, import before navigation, consume on successful launch. Manage running contexts separately. |
| Proxy | Direct, HTTP(S), SOCKS5, IPv4/IPv6, authentication, paste, copy address, library and checks | Under **Proxy source**, selecting another profile copies only its proxy address. Only entries from the encrypted **Proxy library** include saved credentials. Checks require [your endpoint](deployment.en.md). |
| Launch check | Stop on connection failure | Send HEAD over the selected route to your endpoint. A timeout, TLS failure or non-2xx response blocks cookie import and start pages. |
| Proxy library | Save, find, select, rename, replace or delete a route | Renaming retains credentials. Check both addresses before replacing the whole entry. Changes take effect immediately. Existing profiles keep their own copies. |
| Browsing | Local start page, block images, mute, deny notifications, clipboard permissions, restore tabs, clean up on launch | Block clipboard reads or both reads and writes. |
| Images | Block all or set a KiB threshold | Only HTTP(S) image responses with a declared size at or above the threshold are blocked. Unknown sizes pass. Bytes may already have been sent. |
| Media | Limit autoplay with sound or block media requests | The first allows muted autoplay and preloading. The second blocks requests classified as media and preserves HTTP caching for other resources. |
| Desktop window | System default, nine presets or custom dimensions | Sets the initial outer dimensions. The main page follows the window. Test viewport settings stay independent. |
| Performance | Hardware acceleration, Memory Saver, suppress translation and password prompts | The last three require full Chromium. Savings depend on workload and idle time. |
| Disk cache target | Enter 1–2047 MiB or clear the field to restore defaults | Full Chromium only. Usage can exceed the target. Cache cleanup is separate. |
| Browser settings | System info, viewport, language, time zone, appearance, motion, permissions and DNT | Only the test viewport can be randomized. Browser, hardware, graphics, media and automation identifiers remain native. |

**Random size** samples once and switches the draft to **Fixed**. **Random on each launch** samples when a new instance starts. Sizes can repeat and stay the same on reconnect. **By lifecycle** samples only for temporary instances.

**Window size** in the list shows the effective policy and test viewport. It shows the saved fixed size while stopped and the selected size while running. Profile details show **Matches window** for the main desktop page.

Cancel an edit or a copy opened from profile details to return to that profile. Saving returns to the list.

The console waits 8 seconds between polls. An open drawer checks only the session and keeps your draft. Hidden tabs pause polling. Returning checks immediately or waits for a matching request already in progress. If you close a drawer during a session check, the list refreshes when it finishes. [Polling tests](../frontend/test-editor-return.mjs)

Choose **Reuse settings** in the profile details to copy the group, tags, browser preferences and window settings. The draft excludes names, notes, accounts, cookies, URLs, startup cleanup settings and browsing data. It also excludes the original proxy address and credentials. If the source uses a proxy, select a route or explicitly switch to **Direct**.

If another edit changes a profile, select **Review changes** to compare the original, draft and latest settings. Accounts, proxy credentials, cookies, notes and URLs stay out of the comparison. **Keep draft** preserves your edits. **Reload latest settings** discards all unsaved edits after confirmation and a second version check.

After a create timeout, retry the original draft in the same drawer. A matching receipt returns the original profile. Check the list after a driver restart or an expired receipt.

Tab enters the selected section. Paste one URL per line, or preview comma splitting. In the list, remove duplicates or reorder with Alt + ↑ / ↓.

In **Groups**, lower sort values appear first. Blank counts as zero. In **Tag management**, click a usage count to see linked profiles. Filter further by group or keyword. **Clear tag filter** keeps the keyword and clears the selection. Remove all references before deleting a tag.

Open a stopped profile and expand **This launch only**. Start with a blank page or one HTTP(S) URL. Saved URLs and restored tabs stay unchanged. Cleanup and pending cookies still apply. Collapsing the section or hiding private data clears the input.

Select up to 100 stopped profiles across pages. Use **Selected only** to review or remove selections. Toggle it off to return to the previous page. Changing filters clears the selection. Use **Organize** to edit groups, tags and notes. Keep existing notes by default, replace with 1–4096 characters or clear explicitly. **Bulk settings** covers images, media, audio, notifications, disk cache target, performance and prompts. Settings default to **Keep**. Review changes before saving. A started or modified profile blocks the entire batch. Preview cache size and free space on the driver volume. Below 10% free space, the console warns you. It never clears data automatically.

Open **Running → Resource usage** for Linux browser tree PSS, CPU and process count. Each page measures up to 12 instances once. Subtotals exclude missing values. For one profile, select **Measure** in its details.

Start a window in the console, open its viewer and request control. After confirmation, release or timeout returns the window to read-only mode. A program launch or a previous automation connection requires a [checkpoint](api.en.md#handoff).

For a console-only window, three identical read-only frames extend the polling interval from 1.5 to 3 seconds. Refresh, switch tabs or change the page to reset it. Active control uses 0.8 seconds.

During handoff, switch tabs in the default context. If a tab closes, input and frames stop. Use **View first available tab** to continue. Switching tabs leaves the script’s target unchanged.

## Data

Use the eye button in a drawer to hide its contents. Revealing it restores the draft. Saved account details require verification again. Cookie backup confirms the count before exporting only the current input to plain-text JSON.

- Use authorized data. Protect `vault.key` and `settings.bin` together. Browser directories, cookie exports and clipboard contents need separate protection.
- Restore HTTP(S) origins and paths only. Start URLs take priority, up to 12 distinct pages in total. An explicit URL takes precedence over a restored path on the same origin. One-off URLs do not enter tab restoration. Clearing history disables restore. Closing a window preserves its last snapshot. Closing the final tab and immediately quitting can restore it.
- Temporary sessions use a fresh directory. Extension package cleanup preserves installed extensions. Cleanup may already have run if launch fails.
- Provider extraction, IP rotation, geolocation lookup, UDP relay, cloud sync, IP change monitoring, managed Chrome sign-in, arbitrary flags and engine switching are unavailable.

Based on BitBrowser 7.2.1's edit window and its [guide](https://doc.bitbrowser.cn/help1/chuang-kou-guan-li/liu-lan-qi-chuang-kou-gong-neng-gai-shu). See [API coverage](bitbrowser-api-compatibility.en.md).
