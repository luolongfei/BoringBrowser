# Browser engineering references

**English** · [简体中文](engineering-references.md)

Reclaim unused instances, share scans and stop idle polling first. Keep the sandbox, site isolation, certificate checks and automation indicators. Base resource estimates on [same-version measurements](windows.en.md).

## Choose by task

- Use `temporary` for one-off tasks or `persistent` to retain sign-in state. [Finishing a task](api.en.md) closes the browser in either mode.
- Use `resident` to continue on a live page across tasks. Call `/v1/stop` after the last task.
- The [service](deployment.en.md) releases its controller 60 seconds after the last instance exits by default. With the Python `Driver`, set `idle_seconds` to enable idle cleanup.
- For a smaller controller, test `BB_COMPACT_CONTROLLER=1`. An [earlier single-instance test](benchmark.en.md) reduced median shared controller PSS from 150.90 to 129.34 MiB. Count this difference once per controller.

## Implemented

| Public sources | Problem | What BoringBrowser verifies |
| --- | --- | --- |
| CloakBrowser [unattached launches](https://github.com/CloakHQ/CloakBrowser/commit/a4713cf163143697492d0457d8527bcd6c03654d), [idle timers](https://github.com/CloakHQ/CloakBrowser/commit/008e0c503ea2fd1d7407ba2c17e071fea63fdd55), [cancelled shutdown](https://github.com/CloakHQ/CloakBrowser/commit/6550f3ad6cc473ae75ddb00c16a827a4ff2e0ece) | A browser outlives its launcher. | [Opt-in cleanup](../tests/test_launch_handoff.py) preserves launches after a CDP connection or a confirmed manual takeover. Fetching connection details alone is insufficient. Stale tickets cannot stop a later run. |
| GoLogin SDK [download reuse](https://github.com/gologinapp/gologin/commit/1f191c94f48de4208c8a4ce614fa4e4f9b7438ef), [lazy loading](https://github.com/gologinapp/gologin/commit/15de064088b086a2abbdec96579e87653db0cd52) | Duplicate work and startup dependencies. | Identical cache estimates [share one scan](../tests/test_bit_cache_scan.py). [Profile management alone](../tests/test_client_imports.py) never loads Playwright. |
| Moltskin [exit checks](https://github.com/yushui2022/Moltskin-Browser/blob/ee83ecad0a035288e89e09b9c609066da2be0f07/moltskin/services/core/_launcher/reconcile.py#L34-L72), [Camoufox Profile Manager](https://github.com/polyackiy/camoufox-profile-manager/commit/ab2a0f9e0e47d2d3918c2a7e78feb769f0060c34) | A disconnected browser may still write files. | [Check the process and start time](../tests/test_bit_closing.py) before reusing a profile directory. Block reuse until exit is confirmed, without background polling. |
| OpenBrowser [release SQLite files first](https://github.com/sheying2013/OpenBrowser/commit/021fbdecdf2ade74d4d4a3bad31089f645a17613), GoLogin [site data and cache](https://github.com/gologinapp/gologin/commit/76a76c34c42a4b7f2d10eebd079e9cfaac501e7e) | Cleanup races with writes or removes site data. | [Offline cleanup](../tests/test_bit_storage.py) rejects busy or symlinked directories and moves only selected files. [Cache cleanup](../tests/test_cache.py) preserves IndexedDB and extension settings. |
| Simprint [task completion options](https://github.com/Simprint/simprint/commit/35d8b156c582ac3dadc36803c4b2dbcee92fc7c3) | Which windows stay open when a task ends? | Stop [local workflows](../tests/test_bit_rpa_live.py) by run ID. [Normal completion](../boringbrowser/driver.py#L465-L467) closes temporary and persistent instances and keeps resident instances open. |
| Donut Browser [settings at startup](https://github.com/donutbrowser/donutbrowser/commit/cd28531588383b48b29dd5f5458851ab3c87b5e4), Fury [long-list scrolling](https://github.com/furyteamtop/fury-antidetect-browser/commit/cd95643ed8f068136ad00d881ed6322401a7adc1) | Extra startup work and repeated layout. | Paginate lists and open drawers on demand. [Pause polling](../frontend/test-editor-return.mjs) when the console is hidden. [Limit queries](../tests/test_profile_retention.py) by ID and running state. |
| [AliasMode scheduling](https://github.com/aliasmode/aliasmode/blob/6a577f07c9d13cb704c85f017013e9fc42b56683/lifecycle-admission.ts#L164-L182) | Busy launch slots can block shutdown. | [Closing needs no launch slot](../tests/test_starting_capacity.py). [Existing shutdowns](../tests/test_bit_closing.py) leave cleanup slots available for other windows. |
| [Fingerprint Chromium patch checks](https://github.com/adryfish/fingerprint-chromium/blob/81d2916326a6757f08e2078ea22070f0a4bbbca0/devutils/check_patch_files.py#L50-L112) | Patch list errors surface late in a build. | [Before sharding](../core/ci/test_patch_inventory.py), check registered paths, duplicates, missing files, syntax and targets. Once the source is available, verify application and rollback. |

### Public release notes

| Source | What BoringBrowser verifies |
| --- | --- |
| BotBrowser [reload after cookie consent](https://github.com/botswin/BotBrowser/blob/2af9f6bdcd1cd1fc9b022e0372c4f3a10698b2e3/CHANGELOG.md#L747), [color scheme crash](https://github.com/botswin/BotBrowser/blob/2af9f6bdcd1cd1fc9b022e0372c4f3a10698b2e3/CHANGELOG.md#L1199), [multiple contexts](https://github.com/botswin/BotBrowser/blob/2af9f6bdcd1cd1fc9b022e0372c4f3a10698b2e3/CHANGELOG.md#L512) | [Loopback tests](../tests/test_bit_storage_live.py) cover reloads, color schemes, forms, context shutdown and cookie isolation. We have not reproduced the reported crash or stress-tested concurrency. |
| ShardBrowser [v0.1.1](https://github.com/ProxyShard/ShardBrowser/releases/tag/v0.1.1) | Wait for [browser connectivity and startup completion](../boringbrowser/driver.py) before reporting success. No fixed delay. |

Public release notes document maintainer reports. Neither those reports nor open-source launchers, SDKs or tests establish that the browser engine is open source.

## Under evaluation

| Public sources | Decision and remaining checks |
| --- | --- |
| Camoufox (daijro/camoucat) [repeated tab closure](https://github.com/daijro/camoucat/commit/ad11fa344753081f09e56b16ac877a6d24c7b48b), [extension initialization](https://github.com/daijro/camoucat/commit/25249990bbba6490b140b4b89b272ff0df6cd86d), [late window manager startup](https://github.com/daijro/camoucat/commit/ce83ab8c1aa9cc69a29b459d754aa36854b96644) | Firefox reclamation intervals do not carry over to Chromium. Track PSS, latency and extension state on long runs. Check actual displays and dimensions before and after opening a window. |
| [Verge Browser suspend and resume](https://github.com/zzzgydi/verge-browser/blob/90ad42a72414a6687c8774466f7b0af4253a8198/apps/api-server/app/services/lifecycle.py#L235-L282) | Preserve pages during manual control. Consider suspending only instances without tasks or connections. First verify data recovery, invalidation of old connections and isolation from late callbacks. |
| Brave [update check leak](https://github.com/brave/brave-core/commit/8cad1b5de6c028eb28f2ae63b9cb10c73d7ef6d1), [rebinding after tab discard](https://github.com/brave/brave-core/commit/4f3a162525c09c31a8d7ae397de7d5415df59b7c) | [Tab callback release](../tests/test_tab_snapshot_lifetime.py) and [disconnect cleanup](../tests/test_disconnect_listener.py) are tested. BoringBrowser performs no additional automatic tab discarding beyond Chromium’s Memory Saver. Check forms, extensions and manual control targets before changing this. |
| ungoogled-chromium [close confirmation](https://github.com/ungoogled-software/ungoogled-chromium/commit/984e2bdb07f7d0f73d8188ccbaa14aa6a11ecbdc) | Several code paths close the last tab. Keep upstream behavior and test [extensions, back/forward navigation and downloads](../tests/test_desktop_linux.py). |

## In-house Chromium patches

The [default build](../core/build.sh#L60-L64) applies no patches. Each of the three [C++ experiments](../core/experiments/README.md) can be reverted independently.

| Introducing commit | Status |
| --- | --- |
| [Predictive preloading](https://github.com/luolongfei/BoringBrowser/commit/d7ff278aaab4f4641acfbedad6235e85cc0286c0) | Rejected. Disabling preloading slowed navigation to predicted links. |
| [Image response size limit](https://github.com/luolongfei/BoringBrowser/commit/0de0bfbe2eb68e6d1807520ea095c3840a99a91a) | Included in the [Chromium 159 candidate](https://github.com/luolongfei/BoringBrowser/actions/runs/52743869739), off by default. Compare small-image overhead and large-image savings separately. |
| [On-demand omnibox suggestions](https://github.com/luolongfei/BoringBrowser/commit/9ecf2fd80012c5f3f99ce91c58e06f58306d9b73) | Implementation and test objects compiled and rolled back successfully. Runtime behavior and resource use in a full build remain unverified. |

We found no comparable Chromium C++ patches in the [public CloakBrowser snapshot](https://github.com/CloakHQ/CloakBrowser/tree/07f4ba2ec5b97cb926ba9328652edf7dfb52e542). The commits above trace all three experiments to this repository. Native SOCKS5 support belongs to the [driver](../core/native/) and runs independently of engine patches.
