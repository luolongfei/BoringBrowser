"""One set of instance and authorization rules for both wire formats."""

import asyncio
import hmac
import json
import math
import platform
import re
import secrets
import shutil
from contextlib import nullcontext
from datetime import datetime, timezone

from . import proxy_library
from .catalog import (
    catalog_revision,
    label_key,
    reviewed_fields,
    tag_command,
    tag_list,
    validate_tag,
)
from .compat import (
    LOG_FIELDS,
    bit_options,
    check_agent_proxy,
    group_page,
    group_view,
    is_alive,
    log_page,
    merge_tags,
    merge_window_fields,
    open_options,
    ordered_groups,
    selected_ids,
    window_fields,
    window_page,
)
from .control import control, cookies, resume_resident
from .settings import (
    IDENTIFIER,
    Error,
    check,
    choose_size,
    key_id,
    new_id,
    public,
    validate_profile,
)


def save_maps(store, **changes):
    """Publish complete, validated maps or restore the previous in-memory state."""
    db = store.data
    previous = {key: db[key] for key in changes if key in db}
    db.update(changes)
    try:
        store.save()
    except BaseException:
        for key in changes.keys() - previous.keys():
            del db[key]
        db.update(previous)
        raise


def organize(db, running, data, revision):
    """Validate the entire selection before touching the encrypted store."""
    items = data.get("items")
    check(
        data.keys()
        <= {"items", "groupId", "addTagIds", "removeTagIds", "catalogRevision"}
        and isinstance(items, list)
        and 0 < len(items) <= 100
    )
    # A profile revision contains group/tag IDs. Their displayed names may
    # change independently while the operator is reviewing a batch.
    check(
        data.get("catalogRevision") == catalog_revision(db, revision),
        "profile_changed",
        409,
    )
    if "groupId" in data:
        check(key_id(data["groupId"]) in db["groups"], "group_forbidden", 403)
    add, remove = (
        selected_ids(data, field, limit=20) if field in data else {}
        for field in ("addTagIds", "removeTagIds")
    )
    check("groupId" in data or add or remove)
    check(
        not add.keys() & remove.keys()
        and add.keys() | remove.keys() <= db["tags"].keys(),
        "invalid_tags",
    )
    changes = {}
    seen = set()
    for item in items:
        check(isinstance(item, dict) and item.keys() == {"id", "revision"})
        ident = key_id(item["id"])
        check(ident not in seen)
        seen.add(ident)
        p = db["profiles"].get(ident)
        check(p, "not_found", 404)
        check(ident not in running, "environment_busy", 409)
        check(item["revision"] == revision(p), "profile_changed", 409)
        tags = merge_tags(p["tags"], add, remove)
        group = data.get("groupId", p["groupId"])
        if group != p["groupId"] or tags != p["tags"]:
            changes[ident] = {**p, "groupId": group, "tags": tags}
    return changes


async def resource_page(data, get, target):
    """Sample one visible console page, preserving order and instance identities."""
    items = data.get("items")
    check(data.keys() == {"items"} and isinstance(items, list) and 0 < len(items) <= 12)
    seen = set()
    for item in items:
        check(
            isinstance(item, dict)
            and item.keys() == {"id", "instanceId"}
            and all(
                isinstance(k, str) and IDENTIFIER.fullmatch(k) for k in item.values()
            )
            and item["id"] not in seen
        )
        seen.add(item["id"])

    async def read(ref):
        session = target(get(ref["id"]), ref)
        return session, await session.resources()

    results = await asyncio.gather(
        *(read(ref) for ref in items), return_exceptions=True
    )
    rows = []
    for ref, result in zip(items, results):
        # A fast result can become stale while another tree is being measured.
        code = "resources_unavailable"
        try:
            current = target(get(ref["id"]), ref)
            if isinstance(result, Error):
                raise result
            if isinstance(result, tuple):
                session, usage = result
                check(isinstance(usage, dict), "resources_unavailable")
                check(
                    current is session
                    and all(usage.get(k) == v for k, v in ref.items()),
                    "instance_changed",
                    409,
                )
                check(
                    type(usage.get("processes")) is int
                    and usage["processes"] > 0
                    and type(usage.get("sampleMs")) is int
                    and usage["sampleMs"] >= 0
                    and all(
                        k in usage
                        and (
                            usage[k] is None
                            or type(usage[k]) in (int, float)
                            and 0 <= usage[k] < math.inf
                        )
                        for k in ("pssMiB", "cpuPercent")
                    ),
                    "resources_unavailable",
                )
                fields = ("processes", "pssMiB", "cpuPercent", "sampleMs")
                rows.append({**ref, **{k: usage[k] for k in fields}})
                continue
        except Error as exc:
            if exc.code in ("not_found", "not_running", "instance_changed"):
                code = exc.code
        rows.append({**ref, "code": code})
    return rows


class API:
    def __init__(self, driver, relay, grace=300, *, desktop=False):
        self.desktop = desktop
        if desktop:
            from .window_layout import x11

            check(x11(), "x11_required", 422)
        self.driver = driver
        self.relay = relay
        self.grace = grace
        self.queued_starts = asyncio.Lock()
        self._checking_proxy = False
        self._next_check = 0.0
        self._revision_key = secrets.token_bytes(32)

    def _revision(self, value):
        # Detect edits to hidden fields without publishing a guessable digest
        # of credentials. Tokens expire when the owning driver restarts.
        body = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        return hmac.digest(self._revision_key, body, "sha256").hex()

    async def dispatch(self, path, d, scope, admin=False):
        check(isinstance(d, dict))
        drv = self.driver
        db = drv.store.data
        profiles = db["profiles"]
        running = drv.running
        groups = db["groups"]
        proxies = db.get("proxyLibrary", {})

        def allowed(g):
            return scope == "*" or g in scope

        def authorized(p):
            return p and allowed(p["groupId"])

        def get(id):
            p = db["profiles"].get(key_id(id))
            check(authorized(p), "not_found", 404)
            return p

        def snapshot(ident):
            p = get(ident)
            check(d.get("revision") == self._revision(p), "profile_changed", 409)
            return p

        def target(p, request=None):
            identity = d if request is None else request
            s = running.get(p["id"])
            check(
                s and s.phase not in ("starting", "stopping", "stopped"),
                "not_running",
                409,
            )
            if "instanceId" in identity:
                check(s.id == identity["instanceId"], "instance_changed", 409)
            return s

        def writable(p):
            check(p["id"] not in running, "environment_busy", 409)

        def view(p):
            item = public(p)
            if admin:
                item["revision"] = self._revision(p)
                item["hasAccount"] = bool(p.get("account"))
                item["tagNames"] = [
                    db["tags"].get(k, {}).get("tagName", k) for k in p["tags"]
                ]
            s = running.get(p["id"])
            item.update(
                groupName=groups[p["groupId"]], instance=s.info() if s else None
            )
            if path.startswith("/browser/"):
                item.update(window_fields(item))
            return item

        def ids(field, limit=1000):
            return [get(id) for id in selected_ids(d, field, limit=limit)]

        def group_check(g):
            check(key_id(g) in groups and allowed(g), "group_forbidden", 403)

        def update_many(rows, params):
            compat = path.startswith("/browser/")
            if compat:
                check(params or "isSynOpen" in d, "unsupported_field")
            if "groupId" in params:
                group_check(params["groupId"])
            check(not {"id", "seq", "lastTabs"} & params.keys(), "immutable_id")
            check("account" not in params or admin, "forbidden", 403)
            for p in rows:
                writable(p)
            if compat:
                if not params:
                    return [view(p) for p in rows]
                updated = [
                    validate_profile(merge_window_fields(p, params, d)) for p in rows
                ]
            else:
                updated = [validate_profile({**p, **params}) for p in rows]
            save_maps(drv.store, profiles={**profiles, **{p["id"]: p for p in updated}})
            return [view(p) for p in updated]

        def visible():
            # A long-running checkpoint must not retain unrelated process trees.
            return (
                s
                for s in running.values()
                if authorized(s.profile) and s.phase not in ("starting", "stopping")
            )

        def group_list():
            return ordered_groups(groups, db.get("groupSort", {}), allowed)

        if path == "/v1/groups":
            return group_list()
        if path == "/v1/console/resources":
            check(admin and scope == "*", "forbidden", 403)
            return await resource_page(d, get, target)
        if path == "/v1/console/tags":
            check(admin and scope == "*", "forbidden", 403)
            if d:
                command, fields = tag_command(d, db, self._revision)
                catalog(command, fields, drv.store, get, writable)
            return tag_list(db, self._revision)
        if path == "/v1/console/organize":
            check(admin and scope == "*", "forbidden", 403)
            changes = organize(db, running, d, self._revision)
            if changes:
                save_maps(drv.store, profiles={**profiles, **changes})
            return {"updated": len(changes)}
        if path == "/v1/console/sync":
            check(admin and scope == "*", "forbidden", 403)
            previous = d.get("revision")
            check(
                not d
                or (
                    d.keys() == {"revision"}
                    and isinstance(previous, str)
                    and re.fullmatch(r"[0-9a-f]{64}", previous)
                )
            )
            # Profile writes change the store counter. Only running sessions
            # can change independently (launch, handoff, context close, etc.).
            revision = self._revision(
                [drv.store.revision, [s.info() for s in running.values()]]
            )
            if previous == revision:
                return {"revision": revision}
            return {
                "revision": revision,
                "catalogRevision": catalog_revision(db, self._revision),
                "groups": group_list(),
                "environments": [view(p) for p in profiles.values()],
            }
        if path in ("/health", "/v1/health"):
            return {"ok": True}
        if path == "/v1/editor":
            from .proxy_check import available

            check(admin, "forbidden", 403)
            return {
                "system": platform.system(),
                "arch": platform.machine(),
                "tags": [tag.copy() for tag in db["tags"].values()],
                "proxies": [
                    proxy_library.record_view(record) for record in proxies.values()
                ],
                "canCheckProxy": available(),
            }
        if path in ("/v1/proxies/create", "/v1/proxies/delete"):
            check(admin, "forbidden", 403)
            updated = proxies.copy()
            if path == "/v1/proxies/create":
                record = proxy_library.create_record(proxies, d, snapshot)
                updated[record["id"]] = record
            else:
                check(d.keys() == {"id"})
                record = proxy_library.lookup(proxies, d["id"])
                del updated[record["id"]]
            save_maps(drv.store, proxyLibrary=updated)
            return proxy_library.record_view(record)
        if path in ("/v1/proxy/check", "/checkagent"):
            from .proxy_check import check_proxy
            from .settings import proxy_config

            if path == "/checkagent":
                # No resolution of stored proxy or profile credentials.
                check(scope == "*", "forbidden", 403)
                proxy = proxy_config(check_agent_proxy(d))
            else:
                check(admin, "forbidden", 403)
                d = proxy_library.resolve(d, proxies, admin)
                check(
                    d.keys() in ({"id"}, {"id", "revision"}, {"proxy"}), "invalid_proxy"
                )
                saved = None
                if "id" in d:
                    saved = snapshot(d["id"]) if "revision" in d else get(d["id"])
                proxy = proxy_config(saved["proxy"] if saved else d["proxy"])
            check(proxy, "invalid_proxy")
            now = asyncio.get_running_loop().time()
            check(
                not self._checking_proxy and now >= self._next_check,
                "proxy_check_busy",
                429,
            )
            self._checking_proxy = True
            self._next_check = now + 3
            try:
                return await check_proxy(drv, proxy)
            finally:
                self._checking_proxy = False
        if path == "/v1/environments/account":
            # The admin gateway rechecks its password for this one profile.
            check(admin, "forbidden", 403)
            p = get(d.get("id"))
            return dict(p.get("account", {}))
        if path.startswith("/group/"):
            order = db.get("groupSort", {})
            if path == "/group/list":
                return group_page(groups, order, allowed, d)
            g = d.get("id")
            if path == "/group/detail":
                group_check(g)
                return group_view(groups, order, g)
            check(scope == "*", "forbidden", 403)
            if "catalogRevision" in d:
                check(admin, "forbidden", 403)
                check(
                    d["catalogRevision"] == catalog_revision(db, self._revision),
                    "profile_changed",
                    409,
                )
            name = d.get("groupName")
            next_groups = groups.copy()
            next_order = order.copy()
            if path in ("/group/edit", "/group/add"):
                check(
                    isinstance(name, str)
                    and 0 < len(name.strip()) <= 100
                    and name.strip().isprintable()
                )
                if path == "/group/add":
                    g = new_id()
                else:
                    group_check(g)
                if groups.get(g) != name.strip():
                    key = label_key(name)
                    check(
                        all(
                            i == g or label_key(label) != key
                            for i, label in groups.items()
                        ),
                        "group_name_taken",
                        409,
                    )
                if "sortNum" in d:
                    value = d["sortNum"]
                    if admin and value is None:
                        next_order.pop(g, None)
                    else:
                        check(
                            type(value) is int and abs(value) < 2**53,
                            "invalid_sort_number",
                        )
                        next_order[g] = value
                next_groups[g] = name.strip()
            elif path == "/group/delete":
                group_check(g)
                check(
                    g != "default"
                    and all(p["groupId"] != g for p in profiles.values()),
                    "group_not_empty",
                    409,
                )
                del next_groups[g]
                next_order.pop(g, None)
            else:
                raise Error("unsupported", 501)
            if next_groups != groups or next_order != order:
                save_maps(drv.store, groups=next_groups, groupSort=next_order)
            return {"id": g}
        if path == "/browser/list":
            return window_page(
                profiles.values(),
                {s.env for s in visible()},
                d,
                view,
                authorized,
            )
        if path == "/v1/environments":
            return [
                view(p)
                for p in profiles.values()
                if authorized(p)
                and (not d.get("groupId") or p["groupId"] == d["groupId"])
                and (not d.get("name") or d["name"] in p["name"])
                and (not d.get("ids") or p["id"] in d["ids"])
            ]
        if path in ("/browser/add", "/browser/update", "/browser/modify"):
            check(not d.keys() & {"ids", "browserIds"})
            if path == "/browser/add":
                check(d.get("id") in (None, ""))
        if path in ("/v1/environments/create", "/browser/add") or (
            path == "/browser/update" and not d.get("id")
        ):
            if path == "/v1/environments/create":
                d = reviewed_fields(d, db, admin and scope == "*")
            params = (
                proxy_library.resolve(d, proxies, admin)
                if path.startswith("/v1")
                else bit_options(d)
            )
            group_check(params.get("groupId", "default"))
            check("account" not in params or admin, "forbidden", 403)
            return view(drv.store.put(params))
        if path in ("/v1/environments/edit", "/browser/update", "/browser/modify"):
            if admin and path == "/v1/environments/edit" and "revision" in d:
                p = snapshot(d.get("id"))
                d = {k: v for k, v in d.items() if k != "revision"}
            else:
                p = get(d.get("id"))
            if path == "/v1/environments/edit":
                d = reviewed_fields(d, db, admin and scope == "*", p)
            params = (
                proxy_library.resolve(
                    {k: v for k, v in d.items() if k != "id"}, proxies, admin
                )
                if path.startswith("/v1")
                else bit_options(d)
            )
            return update_many([p], params)[0]
        if path in ("/browser/detail", "/v1/environments/detail"):
            return view(get(d.get("id")))
        if path in (
            "/browser/update/partial",
            "/browser/proxy/update",
            "/browser/group/update",
            "/browser/remark/update",
        ):
            # Reject mixed selectors before lookup. They might refer to
            # different profiles, even if every profile is authorized.
            check(len(d.keys() & {"id", "ids", "browserIds"}) == 1)
            rows = (
                ids("browserIds" if "browserIds" in d else "ids")
                if "id" not in d
                else [get(d["id"])]
            )
            params = bit_options(d)
            target_field = {
                "/browser/group/update": "groupId",
                "/browser/remark/update": "remark",
                "/browser/proxy/update": "proxy",
            }.get(path)
            if target_field:
                check(target_field in params, "unsupported_field")
                params = {target_field: params[target_field]}
            return update_many(rows, params)
        if path in (
            "/browser/delete",
            "/browser/delete/ids",
            "/v1/environments/delete",
        ):
            expected = "ids" if path.endswith("/ids") else "id"
            check(d.keys() & {"id", "ids", "browserId", "browserIds"} == {expected})
            if admin and path == "/v1/environments/delete" and "revision" in d:
                rows = [snapshot(d.get("id"))]
            else:
                rows = ids("ids", 100) if path.endswith("/ids") else [get(d.get("id"))]
            for p in rows:
                writable(p)
            remaining = profiles.copy()
            for p in rows:
                del remaining[p["id"]]
            save_maps(drv.store, profiles=remaining)
            for p in rows:
                directory = drv.store.root / "profiles" / p["id"]
                if directory.exists():
                    shutil.rmtree(directory)
            return {}
        if path in (
            "/cache/clear",
            "/cache/clear/exceptExtensions",
            "/v1/environments/clear-cache",
            "/v1/environments/cache-usage",
        ):
            native = path.startswith("/v1/")
            options = {"ids", "includeExtensionCache"} if native else {"ids"}
            if native and admin:
                options.add("revisions")
                if path == "/v1/environments/cache-usage" and scope == "*":
                    options.add("includeStorage")
            check(d.keys() <= options, "unsupported_field")
            batch = ids("ids", 100)
            if "revisions" in d:
                revisions = d["revisions"]
                check(
                    isinstance(revisions, dict)
                    and revisions.keys() == {p["id"] for p in batch}
                )
                check(
                    all(revisions[p["id"]] == self._revision(p) for p in batch),
                    "profile_changed",
                    409,
                )
            targets = [p["id"] for p in batch]
            packages = d.get("includeExtensionCache", path == "/cache/clear")
            if path == "/v1/environments/cache-usage":
                return await drv.cache_usage(
                    *targets,
                    include_extension_cache=packages,
                    include_storage=d.get("includeStorage", False),
                )
            return await drv.clear_cache(*targets, include_extension_cache=packages)
        if path == "/v1/instances":
            return [s.info() for s in running.values() if authorized(s.profile)]
        if path == "/v1/instances/resources":
            check(d.keys() == {"id", "instanceId"})
            return await target(get(d["id"])).resources()
        if path in ("/alldisplays", "/windowbounds", "/windowbounds/flexable"):
            check(self.desktop, "desktop_disabled", 403)
            windows = [s for s in visible() if s.headed]
            if path == "/alldisplays":
                check(not d)
                return await drv.window_layout.displays(
                    s for s in windows if s.phase == "running"
                )
            return await drv.window_layout.arrange(
                windows, d, flexible=path.endswith("/flexable")
            )
        if path == "/browser/open":
            p = get(d.get("id"))
            opts = open_options(p, d)
            if self.desktop and not any(
                arg.startswith("--headless") for arg in d.get("args", [])
            ):
                opts["headed"] = True
            # Only opt-in requests serialize. Recheck scope when the request reaches
            # the front because a queued profile can have moved groups meanwhile.
            async with self.queued_starts if d.get("queue") else nullcontext():
                p = get(d["id"])
                s = await drv.launch(p["id"], **opts)
            version = getattr(getattr(s, "browser", None), "version", "")
            connection = {**self.relay.grant(s)}
            scheme, _, address = connection.get("ws", "").partition("://")
            if scheme == "ws":
                connection.update(http=address, httpUrl="http://" + address)
            elif scheme == "wss":
                connection["httpUrl"] = "https://" + address
            return {
                **s.info(),
                **{k: p[k] for k in ("seq", "name", "remark", "groupId")},
                "coreVersion": version.split(".", 1)[0],
                **connection,
            }
        if path == "/v1/start":
            p = get(d.get("id"))
            headed = d.get("headed", self.desktop)
            require_attachment = d.get("requireAttachment", False)
            check(type(require_attachment) is bool)
            check(type(headed) is bool)
            check(not headed or self.desktop, "desktop_disabled", 403)
            opts = {
                k: d[k]
                for k in (
                    "mode",
                    "policy",
                    "proxy",
                    "wait_ms",
                    "ignore_urls",
                    "preferences",
                    "browsing",
                )
                if k in d
            }
            if headed:
                opts["headed"] = True
            s = await drv.launch(p["id"], **opts)
            connection = (
                self.relay.grant(s, require_attachment=True)
                if require_attachment
                else self.relay.grant(s)
            )
            return {**s.info(), **connection}
        if path == "/v1/context-route":
            s = target(get(d.get("id")))
            check(d.get("instanceId") == s.id, "instance_changed", 409)
            check(
                isinstance(d.get("proxy"), dict)
                and d["proxy"].get("username")
                and str(d["proxy"].get("server")).startswith("socks5://"),
                "invalid_proxy",
            )
            check(s.phase == "running", "instance_busy", 409)
            rid = new_id()
            route = await s._route(d["proxy"], rid, remote=True)
            return {**route, "routeId": rid}
        if path == "/v1/context-route/release":
            s = target(get(d.get("id")))
            check(d.get("instanceId") == s.id, "instance_changed", 409)
            await s.release_route(key_id(d.get("routeId")), remote=True)
            return {}
        if path == "/v1/connect":
            s = target(get(d.get("id")))
            check(not d.get("proxy") or d["proxy"] == s.proxy, "proxy_conflict", 409)
            resume_resident(s)
            return {**s.info(), **self.relay.grant(s)}
        if path in ("/v1/stop", "/v1/finish", "/browser/close"):
            p = get(d.get("id"))
            if path == "/browser/close" and p["id"] not in running:
                return {}
            s = target(p)
            if path == "/v1/finish":
                await s.finish()
            else:
                await s.stop()
            return {}
        if path in ("/browser/close/all", "/browser/close/byseqs", "/v1/stop-all"):
            rows = list(visible())
            if path == "/browser/close/byseqs":
                seqs = d.get("seqs")
                check(isinstance(seqs, list) and all(type(i) is int for i in seqs))
                wanted = set(seqs)
                rows = [s for s in rows if s.profile["seq"] in wanted]
            await asyncio.gather(*(s.stop() for s in rows))
            return {"closed": len(rows)}
        if path == "/browser/closing/reset":
            p = get(d.get("id"))
            check(
                p["id"] not in running or not running[p["id"]].stopping, "closing", 409
            )
            return {}
        if path == "/browser/opened/ids":
            return [s.env for s in visible()]
        if path in (
            "/browser/pids",
            "/browser/pids/all",
            "/browser/pids/alive",
            "/browser/ports",
        ):
            wanted = selected_ids(d, allow_empty=True) if "ids" in d else None
            probe = path in ("/browser/pids/all", "/browser/pids/alive")
            return {
                s.env: self.relay.port if path.endswith("/ports") else s.pid
                for s in visible()
                if (wanted is None or s.env in wanted) and (not probe or is_alive(s))
            }
        if path.startswith("/v1/window/"):
            check(admin, "forbidden", 403)
            s = target(get(d.get("id")))
            return await control(s, path.split("/")[-1], d, self.grace)
        if path in ("/v1/checkpoint", "/v1/ack-pause"):
            s = target(get(d.get("id")))
            check(d.get("instanceId") == s.id, "instance_changed", 409)
            await s.checkpoint()
            return s.info()
        if path == "/browser/cookies/format":
            from .cookies import format_cookies

            return format_cookies(d.get("cookie"), d.get("hostname"))
        if path.startswith(("/browser/cookies/", "/v1/cookies/")):
            s = target(get(d.get("browserId", d.get("id"))))
            return await cookies(s, path.split("/")[-1], d)
        if path in ("/v1/preview", "/browser/fingerprint/random"):
            return {"size": choose_size()}
        if path.startswith(("/browserTag/", "/extralog/")):
            check(scope == "*", "forbidden", 403)
            return catalog(path, d, drv.store, get, writable)
        raise Error("unsupported", 501)


def catalog(path, d, store, get, writable):
    _, kind, action = path.split("/")
    tags = kind == "browserTag"
    table = "tags" if tags else "records"
    rows = store.data[table]
    profiles = store.data["profiles"]
    ident = str(d.get("id", ""))
    if action == "list":
        if tags:
            return [tag.copy() for tag in rows.values()]
        page = log_page(list(rows.values()), d)
        page["list"] = [row.copy() for row in page["list"]]
        return page
    if action == "detail" and not tags:
        check(ident in rows, "not_found", 404)
        return rows[ident].copy()
    rows = rows.copy()
    if action in ("create" if tags else "add", "update"):
        if action == "update":
            check(ident in rows, "not_found", 404)
        else:
            ident = (
                new_id() if tags else str(max((int(i) for i in rows), default=0) + 1)
            )
        fields = ("tagName", "tagColor") if tags else LOG_FIELDS
        if not tags:
            check(all(isinstance(d[key], str) for key in fields if key in d))
            if action == "add":
                check(
                    all(
                        k in d for k in ("log_name", "log_key", "log_type", "log_value")
                    )
                )
            else:
                check(d.keys() & set(fields), "unsupported_field")
        entry = {
            **rows.get(ident, {}),
            **{k: d[k] for k in fields if k in d},
            "id": ident if tags else int(ident),
        }
        if tags:
            validate_tag(entry, rows)
            if rows.get(ident) == entry:
                return entry.copy()
        elif action == "add":
            entry["created_time"] = datetime.now(timezone.utc).strftime(
                "%Y-%m-%d %H:%M:%S"
            )
        rows[ident] = entry
    elif action == "delete":
        remove = set(selected_ids(d, limit=20)) if tags and "ids" in d else {ident}
        check(remove <= rows.keys(), "not_found", 404)
        if tags:
            check(
                not any(remove.intersection(p["tags"]) for p in profiles.values()),
                "tag_in_use",
                409,
            )
        for key in remove:
            del rows[key]
    elif action == "clear" and not tags:
        rows.clear()
    elif action == "updateRelation" and tags:
        p = get(d.get("browserId"))
        writable(p)
        add, remove = (
            selected_ids(d, field, limit=20, allow_empty=True) if field in d else {}
            for field in ("addTagIds", "removeTagIds")
        )
        check(
            not add.keys() & remove.keys()
            and add.keys() | remove.keys() <= rows.keys(),
            "invalid_tags",
        )
        values = merge_tags(p["tags"], add, remove)
        if values != p["tags"]:
            updated = {**p, "tags": values}
            save_maps(store, profiles={**profiles, p["id"]: updated})
        return {}
    else:
        raise Error("unsupported", 501)
    save_maps(store, **{table: rows})
    return rows.get(ident, {}).copy()
