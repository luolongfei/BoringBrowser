"""Environment settings. All identifiers are generated or checked before disk access."""

from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from .preferences import PREFERENCE_DEFAULTS, normalize_preferences

MODES = ("temporary", "persistent", "resident")
POLICIES = ("auto", "fixed", "random")
SIZES = ((1280, 720), (1366, 768), (1440, 900), (1536, 864), (1600, 900), (1920, 1080))
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,64}")


class Error(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status


def check(ok, code="invalid_request", status=400):
    if not ok:
        raise Error(code, status)


def key_id(value):
    check(isinstance(value, str) and IDENTIFIER.fullmatch(value), "invalid_id")
    return value


def new_id():
    return secrets.token_hex(16)


def private_dir(p: Path):
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    check(
        not p.is_symlink() and p.is_dir() and not (p.stat().st_mode & 0o077),
        "unsafe_directory",
    )
    return p


def atomic(path, data):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def proxy_config(raw):
    if raw is None:
        return None
    check(
        isinstance(raw, dict) and set(raw) <= {"server", "username", "password"},
        "invalid_proxy",
    )
    server = raw.get("server", "")
    check(
        isinstance(server, str)
        and 0 < len(server) <= 1024
        and not any(ch.isspace() for ch in server),
        "invalid_proxy",
    )
    try:
        parsed = urlsplit(server)
        check(
            parsed.scheme in ("http", "https", "socks5")
            and parsed.hostname
            and parsed.port
            and not parsed.username
            and "@" not in server
            and not parsed.query
            and not parsed.fragment
            and parsed.path in ("", "/"),
            "invalid_proxy",
        )
    except ValueError:
        raise Error("invalid_proxy") from None
    u, p = raw.get("username", ""), raw.get("password", "")
    check(
        all(
            isinstance(x, str) and len(x.encode()) <= 255 and "\x00" not in x
            for x in (u, p)
        )
        and bool(u) == bool(p),
        "invalid_proxy_credentials",
    )
    return {
        "server": server.rstrip("/"),
        **({"username": u, "password": p} if u else {}),
    }


def choose_size():
    return list(secrets.choice(SIZES))


def valid_remark(value):
    return (
        isinstance(value, str)
        and len(value) <= 4096
        and not re.search(r"[\ud800-\udfff]", value)
    )


def validate_start_override(options, *, reconnect=False):
    """Do not silently navigate to saved URLs after a misspelled override."""
    check(
        not {"startUrl", "ignoreUrls", "newPageUrl", "ignoreDefaultUrls"}
        & options.keys(),
        "invalid_url_override",
    )
    if reconnect:
        check(not {"start_url", "ignore_urls"} & options.keys(), "invalid_url_override")
    elif "start_url" in options:
        check(
            options.get("ignore_urls") is True
            and isinstance(options["start_url"], str),
            "invalid_url_override",
        )


def validate_start_url(url):
    check(
        isinstance(url, str)
        and len(url) <= 4096
        and url.startswith(("http://", "https://"))
        and "\\" not in url
        and all(c.isprintable() and not c.isspace() for c in url),
        "invalid_url",
    )
    try:
        u = urlsplit(url)
        check(u.hostname and u.username is None and u.port != 0, "invalid_url")
    except ValueError:
        raise Error("invalid_url") from None


def validate_profile(raw):
    from .browsing import normalize_browsing
    from .startup import PRIVATE, account_fields, normalize_startup, pending_cookies

    keys = {
        *PRIVATE,
        "browsing",
        "startup",
        "platform",
        "id",
        "name",
        "seq",
        "groupId",
        "remark",
        "mode",
        "policy",
        "size",
        "urls",
        "proxy",
        "tags",
        *PREFERENCE_DEFAULTS,
    }
    check(isinstance(raw, dict) and not set(raw) - keys, "unsupported_field")
    p = {
        "name": "新环境",
        "groupId": "default",
        "mode": "persistent",
        "policy": "auto",
        "size": [1280, 720],
        "urls": [],
        "proxy": None,
        "remark": "",
        "tags": [],
        **raw,
    }
    key_id(p["id"])
    key_id(p["groupId"])
    check(type(p["seq"]) is int and p["seq"] > 0)
    check(p["mode"] in MODES and p["policy"] in POLICIES, "invalid_mode_or_policy")
    check(
        isinstance(p["name"], str)
        and 0 < len(p["name"].strip()) <= 100
        and valid_remark(p["remark"])
    )
    check(
        isinstance(p["size"], list)
        and len(p["size"]) == 2
        and all(type(x) is int and 320 <= x <= 4096 for x in p["size"]),
        "invalid_size",
    )
    check(
        isinstance(p["tags"], list)
        and len(p["tags"]) <= 50
        and all(isinstance(t, str) and 0 < len(t) < 80 for t in p["tags"])
    )
    check(
        isinstance(p.get("platform", ""), str)
        and len(p.get("platform", "")) <= 128
        and all(c.isprintable() for c in p.get("platform", "")),
        "invalid_platform",
    )
    if "browsing" in p:
        p["browsing"] = normalize_browsing(p["browsing"])
    if "startup" in p:
        p["startup"] = normalize_startup(p["startup"])
    if "account" in p:
        p["account"] = account_fields(p["account"])
    if "startupCookies" in p:
        p["startupCookies"] = pending_cookies(p["startupCookies"])
    if not p.get("startup", {}).get("restoreTabs") or p.get("startup", {}).get(
        "clearHistory"
    ):
        p.pop("lastTabs", None)
    check(isinstance(p["urls"], list) and len(p["urls"]) <= 12)
    check(isinstance(p.get("lastTabs", []), list) and len(p.get("lastTabs", [])) <= 12)
    for url in p["urls"] + p.get("lastTabs", []):
        validate_start_url(url)
    # An application may reuse and later edit the lists passed to configure().
    for field in ("size", "urls", "tags", "lastTabs"):
        if field in p:
            p[field] = list(p[field])
    p["proxy"] = proxy_config(p["proxy"])
    p.update(normalize_preferences(p))
    return p


def policy(mode, setting):
    check(mode in MODES and setting in POLICIES, "invalid_mode_or_policy")
    return (
        ("random" if mode == "temporary" else "fixed") if setting == "auto" else setting
    )


def profile_snapshot(p):
    """Detach mutable settings without copying private data or cookie queues."""
    from .startup import PRIVATE

    result = {k: v for k, v in p.items() if k not in PRIVATE and k != "proxy"}
    proxy = p.get("proxy")
    result["proxy"] = (
        {"server": proxy["server"], "authenticated": bool(proxy.get("username"))}
        if proxy
        else None
    )
    for key in ("size", "urls", "tags", "browsing", "startup"):
        if (value := result.get(key)) is not None:
            result[key] = value.copy()
    if "windowSize" in result.get("startup", {}):
        result["startup"]["windowSize"] = list(result["startup"]["windowSize"])
    return result


def public(p):
    return {
        **profile_snapshot(p),
        "pendingCookieCount": len(p.get("startupCookies", [])),
        "effectivePolicy": policy(p["mode"], p["policy"]),
    }


def writer_lock(root):
    # A stable inode is essential: settings.bin is atomically replaced on every save.
    fd = os.open(root / ".writer.lock", os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    handle = os.fdopen(fd, "wb")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        raise Error("data_directory_busy", 409) from None
    except BaseException:
        handle.close()
        raise
    return handle


class Store:
    """Drivers own a root exclusively. Independent reads take atomic snapshots."""

    def __init__(self, root, *, exclusive=False):
        self.root = private_dir(Path(root).resolve())
        self.file = self.root / "settings.bin"
        self._writer = writer_lock(self.root) if exclusive else None
        # In-memory change counter. Reopening a store invalidates console polls.
        self.revision = secrets.randbits(128)
        self._cache_watch = None
        self._owner = os.getpid()
        try:
            self._load()
        except BaseException:
            self.close()
            raise

    def close(self):
        if self._writer is not None:
            self._writer.close()

    def ensure_owner(self):
        check(
            self._writer is not None
            and not self._writer.closed
            and self._owner == os.getpid(),
            "driver_closed",
            409,
        )

    def _initialize_key(self, key):
        from cryptography.fernet import Fernet

        if not key.exists():
            check(not self.file.exists(), "vault_key_missing")
            atomic(key, Fernet.generate_key())

    def _load(self):
        from cryptography.fernet import Fernet

        key = self.root / "vault.key"
        if not key.exists():
            if self._writer is None:
                with writer_lock(self.root):
                    self._initialize_key(key)
            else:
                self._initialize_key(key)
        check(not key.is_symlink() and (key.stat().st_mode & 0o077) == 0, "unsafe_key")
        self.cipher = Fernet(key.read_bytes())
        raw = self.file.read_bytes() if self.file.exists() else None
        if self._writer is None:
            self._snapshot = raw
        self.data = (
            json.loads(self.cipher.decrypt(raw))
            if raw is not None
            else {
                "seq": 0,
                "profiles": {},
                "groups": {"default": "未分组"},
                "tags": {},
                "records": {},
            }
        )

        # Older vaults lack the new keys. Reading a snapshot must not rewrite it.
        for profile in self.data["profiles"].values():
            profile.setdefault("remark", "")
            for field, default in PREFERENCE_DEFAULTS.items():
                profile.setdefault(field, default)

    def save(self):
        if self._writer is not None:
            self.ensure_owner()
            atomic(self.file, self._encode())
        else:
            with writer_lock(self.root):
                current = self.file.read_bytes() if self.file.exists() else None
                check(current == self._snapshot, "settings_changed", 409)
                raw = self._encode()
                atomic(self.file, raw)
                self._snapshot = raw
        self.revision += 1
        if self._cache_watch is not None:
            # Committers still hold the replaced rows for rollback. Invalidate
            # now, before a later allocation can reuse a retired object's ID.
            self._cache_unchanged()

    def _watch_cache(self, ids):
        profiles = self.data["profiles"]
        self._cache_watch = {
            key: (id(profiles[key]), profiles[key]["groupId"]) for key in ids
        }

    def _invalidate_cache_scan(self, ids):
        # Starting and stopping a session can change caches without saving.
        if self._cache_watch and any(key in self._cache_watch for key in ids):
            self._cache_watch = None

    def _cache_unchanged(self):
        # Never retain old profiles or block unrelated changes during a scan.
        if self._cache_watch is None:
            return False
        for key, (stamp, group) in self._cache_watch.items():
            row = self.data["profiles"].get(key)
            if row is None or id(row) != stamp or row.get("groupId") != group:
                self._cache_watch = None
                return False
        return True

    def _encode(self):
        return self.cipher.encrypt(json.dumps(self.data, ensure_ascii=False).encode())

    def put(self, params, existing=None):
        check(not {"id", "seq", "lastTabs"} & params.keys(), "immutable_id")
        if existing is None:
            p = {"id": new_id(), "seq": self.data["seq"] + 1}
        else:
            p = existing
        p = validate_profile({**p, **params})
        check(p["groupId"] in self.data["groups"], "group_missing")
        previous = self.data["profiles"].get(p["id"])
        seq = self.data["seq"]
        self.data["seq"] = max(seq, p["seq"])
        self.data["profiles"][p["id"]] = p
        try:
            self.save()
        except BaseException:
            self.data["seq"] = seq
            if previous is None:
                self.data["profiles"].pop(p["id"])
            else:
                self.data["profiles"][p["id"]] = previous
            raise
        return p
