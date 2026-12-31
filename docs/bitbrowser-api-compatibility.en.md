# BitBrowser API compatibility

**English** · [简体中文](bitbrowser-api-compatibility.md) · [Native API](api.en.md) · [SDK](sdk.en.md)

BoringBrowser implements the 51 POST routes in the BitBrowser 7.2.1 reference with the limits below. Two legacy and client routes are listed separately. End-to-end parity with BitBrowser is unverified.

- Send JSON to `http://127.0.0.1:8831` with `X-Api-Key`. Use `{}` for empty requests. See [deployment](deployment.en.md).
- Check both HTTP status and `success`. HTTP 200 can carry `success: false`. Read `data` on success or `code` and `msg` on failure.
- Keys are scoped by group. A full-scope key has scope `"*"`. Profile edits and deletion require stopped instances.
- Pagination starts at `page=0`. The default `pageSize` is 10 and the maximum is 100.

## Profiles

[BitBrowser window reference](https://help.bitbrowser.cn/api-documentation/browser-window-interface)

| POST route | Behavior |
| --- | --- |
| `/health` | Authenticated check. Returns `data.ok`. |
| `/browser/add` | Creates a persistent profile. Empty name and group use local defaults. The default group is `default`. |
| `/browser/modify` | Applies supplied settings to one `id`. |
| `/browser/update/partial` | Updates `ids` together. An inaccessible, busy or invalid target prevents the batch. |
| `/browser/detail` | Returns settings, `opened`, integer `status` (1 open, 0 closed) and pending cookie count. Credentials and cookie values stay private. |
| `/browser/list` | Filters by `ids`, `groupId`, name substring, exact `remark` and `opened`. Use `seq` or an inclusive `minSeq`–`maxSeq` range. Default sort is ascending. `ownedByMe` preserves key scope. |
| `/browser/group/update` | Moves `browserIds` to `groupId`. Both groups must be in scope. |
| `/browser/remark/update` | Sets `remark` on the selected `browserIds`. |
| `/browser/proxy/update` | Replaces the entire route including credentials. Supports direct, HTTP, HTTPS and SOCKS5 over IPv4 or IPv6. No SSH or SOCKS5 UDP. |
| `/checkagent` | Full-scope key and explicit proxy only. [Operator-owned HEAD endpoint](bit-proxy.md). Numeric `checkExists` defaults to 0. Set 1 to request usage status over HTTPS. |
| `/browser/fingerprint/random` | Takes `browserId`. Previews a standard test viewport `size` with the profile’s supported preferences. Leaves the profile and device APIs unchanged. |

### Settings

- Use one selector per update. Omit unchanged fields. `url` accepts up to 12 HTTP(S) addresses. `workbench` defaults to `disable`. `localserver` shows the local home page if no URL opens.
- `cookie` is a JSON array encoded as a string for one successful startup. `"[]"` clears the queue. A batch is limited to 5,000 cookies and 1 MiB across all targets. Account credentials and cloud sync are unsupported.
- Use `proxyMethod=2`, `proxyType`, `host`, `port` and optional `proxyUserName` and `proxyPassword`. In general edits, omitting both retains credentials only at the same endpoint. Send both empty to clear. Dynamic proxy retrieval is unsupported.
- `randomFingerprint=true` samples a test viewport on each launch. Samples can repeat. `false` uses the saved size. Native `auto` samples only for temporary instances. Reconnects and new SDK contexts retain the selected viewport. The main desktop page follows the window.
- List and detail responses return the saved dimensions in `size` and the running instance’s test viewport in `instance.size`.
- `browserFingerPrint` supports test viewport `size`, paired `openWidth` and `openHeight` for the initial desktop window, DNT, location blocking and explicit locale or time zone. Pair `languages` with `isIpCreateLanguage=false` and `timeZone` with `isIpCreateTimeZone=false`.
- `stopWhileNetError` checks the configured endpoint before cookie import. Startup can also clear cookies, history or rebuildable caches. See the [field mapping](../boringbrowser/compat.py) for browsing and startup switches.

## Launch and connection

| POST route | Behavior |
| --- | --- |
| `/browser/open` | Starts `id`. Returns `instanceId`, `pid`, the major `coreVersion`, `ws` and `httpUrl`. No ChromeDriver path. |
| `/browser/close` | Stops `id`. Pass `instanceId` to protect a later launch. Already stopped profiles succeed. |
| `/browser/closing/reset` | Reconciles a stale entry only after confirming browser exit. Ongoing shutdown stays protected. |
| `/browser/close/byseqs` | Stops visible matches for integer `seqs` within key scope. |
| `/browser/close/all` | Takes `{}`. Closes all in-scope instances present at request time, including manual and starting instances. Returns `closed`. |
| `/browser/pids` | Maps visible profile IDs to process IDs. Optional `ids` filter. |
| `/browser/pids/all` | Checks driver connectivity and process liveness before returning PIDs. |
| `/browser/pids/alive` | Limits liveness checks to `ids`. An empty array returns an empty map. |
| `/browser/ports` | Maps visible IDs to the shared CDP port as a decimal string. Uses the advertised `BB_CDP_URL` port when set. |

- `queue=true` serializes opted-in launches. Busy profiles fail immediately unless `startup.waitMs` sets a wait. `newPageUrl` requires `ignoreDefaultUrls=true` and affects this launch only.
- `args` accepts `--headless`, `--headless=new`, `--incognito` (temporary profile), `--mute-audio`, `--disable-notifications` and `--disable-gpu`.
- Use the full `ws` or `httpUrl` including the ticket path. Plain WS also returns `http` without a scheme. All addresses share one 60-second ticket. GET discovery at `{httpUrl}/json/version` leaves it valid. The WebSocket handshake consumes it.
- Each instance accepts one CDP client at a time. Reconnect via `/v1/connect`. Optional `requireAttachment=true` closes a launch after 60 seconds unless CDP attaches or a human handoff is acknowledged. Never log connection URLs or credentials.

## Local storage

| POST route | Behavior |
| --- | --- |
| `/browser/delete` | Permanently deletes the stopped profile and its local directory. |
| `/browser/delete/ids` | Deletes 1–100 stopped profiles. All targets must pass validation. |
| `/cache/clear` | Clears rebuildable caches including extension packages for 1–100 stopped `ids`. Preserves site data and extension settings. |
| `/cache/clear/exceptExtensions` | Also preserves cached extension packages. |
| `/browser/cookies/set` | Writes a validated `cookies` array to a running context. |
| `/browser/cookies/get` | Returns context cookies with `session` and `sameParty`. |
| `/browser/cookies/clear` | Clears a running context or a stopped profile’s default cookie database. Offline, `saveSynced` defaults to true and also clears pending imports. |
| `/browser/cookies/format` | Accepts a name-value string, JSON object or array as `cookie`. Supply `hostname` if scope is missing. |

For live cookie operations send either `id` or `browserId`. Optional `instanceId` and `context` pin the target. Offline clearing rejects an instance ID or a non-default context.

## Desktop and local tasks

[Window layout](desktop.md) and [local tools](bit-tools.md) require the loopback Linux X11 service with `BB_DESKTOP=1`. [RPA tasks](bit-rpa.md) run independently of desktop mode.

| POST route | Behavior |
| --- | --- |
| `/alldisplays` | Reads screens and work areas from a visible window. A full-scope key can query X11 before launch. Refresh display IDs after layout changes. |
| `/windowbounds` | Arranges authorized windows in a grid or cascade. `ids` takes precedence over `seqlist`. |
| `/windowbounds/flexable` | Fits windows to the work area. Omitted or empty `seqlist` selects all authorized visible windows. |
| `/autopaste` | Full-scope key and explicitly authorized `browserId` and `url`. The focused page must already have clipboard permission. Plain text only. |
| `/utils/readexcel` | Full-scope key and an allowlisted absolute `.xlsx` path in `filepath`. Returns first-sheet rows without executing formulas. |
| `/rpa/run` | Starts a driver-registered task by `id`. DOM readiness returns a receipt with `runId`. Read the result via native `/v1/rpa/status`. |
| `/rpa/stop` | Waits for cleanup. Pass `ifRunId` to protect a newer run. An outdated guard returns `instance_changed`. |

## Groups and tags

[Group writes](https://help.bitbrowser.cn/api-documentation/browser-group-interface) and all [tag operations](https://help.bitbrowser.cn/api-documentation/browser-window-tags) require a full-scope key.

| POST route | Behavior |
| --- | --- |
| `/group/list` | Pages groups by ascending `sortNum`, default 0. `all=true` uses pages of 100. |
| `/group/add` | Creates `groupName` with optional integer `sortNum`. |
| `/group/edit` | Renames by `id`. Omitting `sortNum` preserves the order. |
| `/group/delete` | Deletes an empty group other than `default`. |
| `/group/detail` | Returns the group ID, name and stored order. |
| `/browserTag/list` | Returns the local tag array. |
| `/browserTag/create` | Requires a 1–50 character name and `#RRGGBB` color. Maximum 20 tags. |
| `/browserTag/update` | Changes the name or color by ID. |
| `/browserTag/delete` | Deletes one `id` or up to 20 `ids`. Missing or assigned tags block the batch. |
| `/browserTag/updateRelation` | Applies `addTagIds` or `removeTagIds` to a stopped `browserId`. Up to three tags per profile. |

## Local records

[Local database operations](https://help.bitbrowser.cn/api-documentation/local-db-data-interface) require a full-scope key. Records are independent of profiles. New records use UTC, `log_username=local` and a store-specific `log_userid`. Older metadata may be blank.

| POST route | Behavior |
| --- | --- |
| `/extralog/list` | Supports `page_size`, substring filters `search_key` and `search_value`, and `order_by` (descending ID by default). |
| `/extralog/add` | Requires `log_name`, `log_key`, `log_type` and `log_value` strings. |
| `/extralog/update` | Changes supplied fields by ID. |
| `/extralog/delete` | Deletes one record. Issued IDs stay reserved. |
| `/extralog/detail` | Returns stored fields and local metadata by ID. |
| `/extralog/clear` | Takes `{}`. Permanently clears all records. |

## Legacy and client routes

| POST route | Behavior |
| --- | --- |
| `/browser/update` | Creates when `id` is omitted, null or empty. Otherwise edits the existing profile. |
| `/browser/opened/ids` | Returns visible profile IDs in key scope. |
