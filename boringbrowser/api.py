"""One set of instance and authorization rules for both wire formats."""

import asyncio
import re
import shutil

from .control import control, cookies, resume_resident
from .settings import (
    Error,
    check,
    choose_size,
    key_id,
    new_id,
    public,
    validate_profile,
)


def paginate(rows, data):
    a, b = data.get("page", 0), data.get("pageSize", 10)
    check(type(a) is int and a >= 0 and type(b) is int and b > 0)
    n = min(b, 100)
    return dict(
        list=rows[a * n : (a + 1) * n],
        totalNum=len(rows),
        total=len(rows),
        page=a,
        pageSize=n,
    )


def bit_proxy(data):
    t = data.get("proxyType", "noproxy")
    if t in ("noproxy", "direct"):
        return None
    check(
        t in ("http", "https", "socks5") and isinstance(data.get("host"), str),
        "invalid_proxy",
    )
    host = data["host"]
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return {
        "server": f"{t}://{host}:{data.get('port')}",
        "username": data.get("proxyUserName", ""),
        "password": data.get("proxyPassword", ""),
    }


def bit_options(data):
    p = {k: data[k] for k in ("name", "remark", "groupId") if k in data}
    if "url" in data:
        check(isinstance(data["url"], str))
        p["urls"] = data["url"].split()
    if "proxyType" in data:
        p["proxy"] = bit_proxy(data)
    if "randomFingerprint" in data:
        check(type(data["randomFingerprint"]) is bool)
        p["policy"] = "random" if data["randomFingerprint"] else "fixed"
    if data.get("browserFingerPrint"):
        raise Error("unsupported_fingerprint_options", 422)
    check(
        not any(data.get(k) for k in ("userName", "password", "faSecretKey", "cookie")),
        "unsupported_credential_fields",
        422,
    )
    return p


class API:
    def __init__(self, driver, relay, grace=300):
        self.driver = driver
        self.relay = relay
        self.grace = grace

    async def dispatch(self, path, d, scope, admin=False):
        check(isinstance(d, dict))
        drv = self.driver
        db = drv.store.data
        profiles = db["profiles"]
        running = drv.running
        groups = db["groups"]

        def allowed(g):
            return scope == "*" or g in scope

        def authorized(p):
            return p and allowed(p["groupId"])

        def get(id):
            p = profiles.get(key_id(id))
            check(authorized(p), "not_found", 404)
            return p

        def target(p):
            s = running.get(p["id"])
            check(s and s.phase not in ("starting", "stopping"), "not_running", 409)
            if "instanceId" in d:
                check(s.id == d["instanceId"], "instance_changed", 409)
            return s

        def writable(p):
            check(p["id"] not in running, "environment_busy", 409)

        def view(p):
            item = public(p)
            s = running.get(p["id"])
            return {
                **item,
                "groupName": groups[p["groupId"]],
                "instance": s.info() if s else None,
            }

        def ids(field):
            values = d.get(field)
            check(
                isinstance(values, list)
                and 0 < len(values) <= 1000
                and all(isinstance(v, str) for v in values)
            )
            return [get(id) for id in dict.fromkeys(values)]

        def group_check(g):
            check(g in groups and allowed(g), "group_forbidden", 403)

        def update_many(rows, params):
            if "groupId" in params:
                group_check(params["groupId"])
            check(not {"id", "seq"} & params.keys(), "immutable_id")
            for p in rows:
                writable(p)
            updated = [validate_profile({**p, **params}) for p in rows]
            profiles.update((p["id"], p) for p in updated)
            drv.store.save()
            return [view(p) for p in updated]

        active = [s for s in running.values() if authorized(s.profile)]
        visible = [s for s in active if s.phase not in ("starting", "stopping")]
        if path in ("/health", "/v1/health"):
            return {"ok": True}
        if path in ("/group/list", "/v1/groups"):
            rows = [
                dict(id=g, groupName=name) for g, name in groups.items() if allowed(g)
            ]
            return paginate(rows, d) if path == "/group/list" else rows
        if path.startswith("/group/"):
            g = d.get("id")
            if path == "/group/detail":
                group_check(g)
                return dict(id=g, groupName=groups[g])
            check(scope == "*", "forbidden", 403)
            name = d.get("groupName")
            if path in ("/group/edit", "/group/add"):
                check(isinstance(name, str) and 0 < len(name.strip()) <= 100)
                if path == "/group/add":
                    g = new_id()
                else:
                    group_check(g)
                groups[g] = name.strip()
            elif path == "/group/delete":
                group_check(g)
                check(
                    g != "default"
                    and all(p["groupId"] != g for p in profiles.values()),
                    "group_not_empty",
                    409,
                )
                del groups[g]
            else:
                raise Error("unsupported", 501)
            drv.store.save()
            return {"id": g}
        if path in ("/browser/list", "/v1/environments"):
            rows = [
                view(p)
                for p in profiles.values()
                if authorized(p)
                and (not d.get("groupId") or p["groupId"] == d["groupId"])
                and (not d.get("name") or d["name"] in p["name"])
                and (not d.get("ids") or p["id"] in d["ids"])
            ]
            if path == "/browser/list":
                return paginate(rows, d)
            return rows
        if path in ("/v1/environments/create", "/browser/add") or (
            path == "/browser/update" and not d.get("id")
        ):
            params = d if path.startswith("/v1") else bit_options(d)
            group_check(params.get("groupId", "default"))
            return view(drv.store.put(params))
        if path in ("/v1/environments/edit", "/browser/update", "/browser/modify"):
            p = get(d.get("id"))
            params = (
                {k: v for k, v in d.items() if k != "id"}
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
            rows = (
                ids("browserIds" if "browserIds" in d else "ids")
                if "id" not in d
                else [get(d["id"])]
            )
            params = bit_options(d)
            check(params, "unsupported_field")
            return update_many(rows, params)
        if path in (
            "/browser/delete",
            "/browser/delete/ids",
            "/v1/environments/delete",
        ):
            rows = ids("ids") if path.endswith("/ids") else [get(d.get("id"))]
            for p in rows:
                writable(p)
            for p in rows:
                del profiles[p["id"]]
            drv.store.save()
            for p in rows:
                directory = drv.store.root / "profiles" / p["id"]
                if directory.exists():
                    shutil.rmtree(directory)
            return {}
        if path == "/v1/instances":
            return [s.info() for s in active]
        if path in ("/v1/start", "/browser/open"):
            p = get(d.get("id"))
            if path == "/browser/open":
                args = d.get("args", [])
                check(isinstance(args, list))
                # Never pass client-supplied Chromium command lines through.
                opts = {"ignore_urls": bool(d.get("ignoreDefaultUrls"))}
                if "--incognito" in args:
                    opts["mode"] = "temporary"
            else:
                opts = {
                    k: d[k]
                    for k in ("mode", "policy", "proxy", "wait_ms", "ignore_urls")
                    if k in d
                }
            s = await drv.launch(p["id"], **opts)
            return {**s.info(), **self.relay.grant(s)}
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
            route = await s._route(d["proxy"], rid)
            return {**route, "routeId": rid}
        if path == "/v1/context-route/release":
            s = target(get(d.get("id")))
            check(d.get("instanceId") == s.id, "instance_changed", 409)
            await s.release_route(key_id(d.get("routeId")))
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
            rows = visible
            if path == "/browser/close/byseqs":
                seqs = d.get("seqs")
                check(isinstance(seqs, list) and all(type(i) is int for i in seqs))
                rows = [s for s in rows if s.profile["seq"] in seqs]
            await asyncio.gather(*(s.stop() for s in rows))
            return {"closed": len(rows)}
        if path == "/browser/closing/reset":
            p = get(d.get("id"))
            check(
                p["id"] not in running or not running[p["id"]].stopping, "closing", 409
            )
            return {}
        if path == "/browser/opened/ids":
            return [s.env for s in visible]
        if path in (
            "/browser/pids",
            "/browser/pids/all",
            "/browser/pids/alive",
            "/browser/ports",
        ):
            return {
                s.env: self.relay.port if path.endswith("/ports") else s.pid
                for s in visible
                if not d.get("ids") or s.env in d["ids"]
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
    rows = store.data["tags" if tags else "records"]
    profiles = store.data["profiles"]
    ident = str(d.get("id", ""))
    if action == "list":
        entries = list(rows.values())
        return entries if tags else paginate(entries, d)
    if action in ("create" if tags else "add", "update"):
        if action == "update":
            check(ident in rows, "not_found", 404)
        else:
            ident = (
                new_id() if tags else str(max((int(i) for i in rows), default=0) + 1)
            )
        fields = (
            ("tagName", "tagColor")
            if tags
            else (
                "log_key",
                "log_value",
                "log_name",
                "log_type",
                "log_desc",
                "log_result",
            )
        )
        entry = {
            **rows.get(ident, {}),
            **{k: d[k] for k in fields if k in d},
            "id": ident if tags else int(ident),
        }
        if tags:
            check(len(rows) < 20 or ident in rows, "tag_limit")
            check(
                isinstance(entry.get("tagName"), str)
                and 0 < len(entry["tagName"]) <= 50
                and re.fullmatch(r"#[0-9A-Fa-f]{6}", entry.get("tagColor", "")),
                "invalid_tag",
            )
        rows[ident] = entry
    elif action == "delete":
        check(ident in rows, "not_found", 404)
        if tags:
            check(
                not any(ident in p["tags"] for p in profiles.values()),
                "tag_in_use",
                409,
            )
        del rows[ident]
    elif action == "detail" and not tags:
        check(ident in rows, "not_found", 404)
        return rows[ident]
    elif action == "clear" and not tags:
        rows.clear()
    elif action == "updateRelation" and tags:
        p = get(d["browserId"])
        writable(p)
        values = (set(p["tags"]) | set(d.get("addTagIds", []))) - set(
            d.get("removeTagIds", [])
        )
        check(len(values) <= 3 and values <= rows.keys(), "invalid_tags")
        p["tags"] = sorted(values)
    else:
        raise Error("unsupported", 501)
    store.save()
    return rows.get(ident, {})
