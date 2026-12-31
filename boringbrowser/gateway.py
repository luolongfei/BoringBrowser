"""Standalone HTTP gateway. No browser runtime, vault or browser binary in the image."""

import json
import os
import re
import secrets
import ssl
import sys
import time
from contextlib import AsyncExitStack
from pathlib import Path

from aiohttp import ClientError, ClientSession, ClientTimeout, UnixConnector, web

HTTP_ERRORS = {
    400: "invalid_request",
    401: "unauthorized",
    403: "forbidden",
    413: "request_too_large",
    415: "unsupported_media_type",
    429: "too_many_requests",
    503: "driver_unavailable",
}


def secret(name):
    file = os.getenv(name + "_FILE")
    return Path(file).read_text().strip() if file else os.environ.get(name, "")


def tls():
    cert, key = os.getenv("BB_TLS_CERT"), os.getenv("BB_TLS_KEY")
    if cert is None and key is None:
        return None
    if not cert or not key:
        raise ValueError("Set both BB_TLS_CERT and BB_TLS_KEY or neither")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    try:
        context.load_cert_chain(cert, key)
        return context
    except (OSError, ValueError):
        # File and OpenSSL errors can include private configuration.
        pass
    raise ValueError("Cannot load BB_TLS_CERT and BB_TLS_KEY")


def _request_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("invalid_request")
    return result


def request_json(payload):
    """Reject conflicting targets or credentials before choosing a value."""
    return json.loads(payload, object_pairs_hook=_request_object)


def _failure(code):
    return {"success": False, "msg": code, "code": code}


def envelope(data=None, err=None):
    return _failure(err.code) if err else {"success": True, "data": data}


def api_error(status, code=None):
    return web.json_response(
        _failure(code or HTTP_ERRORS.get(status, "operation_failed")),
        status=status,
        headers={"Cache-Control": "no-store"},
    )


def json_errors(handler):
    """Wrap only API POST handlers. Never forward parser or framework error text."""

    async def wrapped(req):
        try:
            return await handler(req)
        except web.HTTPClientError as exc:
            return api_error(exc.status)

    return wrapped


def desktop_mode(host="127.0.0.1", url=None):
    requested = os.getenv("BB_DESKTOP", "0")
    if requested not in ("0", "1", ""):
        raise ValueError("invalid_desktop_mode")
    if requested != "1":
        return False
    if host != "127.0.0.1" or url:
        raise ValueError("desktop_local_only")
    return True


def frontend(sock, static=None, password=None, *, desktop=False):
    admin = static is not None
    if admin:
        if not isinstance(password, str) or len(password) < 16:
            raise ValueError("admin_password_too_short")
    sessions = {}
    failures = {}
    app = web.Application(
        client_max_size=1024**2, handler_args={"handler_cancellation": True}
    )

    async def transport(app):
        # A full queue must still allow a held task to pause, resume or stop.
        # Connectors open Unix sockets on demand and release them on cleanup.
        async with AsyncExitStack() as stack:
            for key in (client_key, launches, pauses):
                app[key] = await stack.enter_async_context(
                    ClientSession(
                        connector=UnixConnector(path=str(sock)),
                        # Heartbeats can extend confirmed control indefinitely.
                        # Only the driver can decide when a checkpoint ends.
                        timeout=ClientTimeout(
                            total=None if key is pauses else 3900, sock_connect=20
                        ),
                    )
                )
            yield

    client_key = web.AppKey("driver", ClientSession)
    launches = web.AppKey("launches", ClientSession)
    pauses = web.AppKey("pauses", ClientSession)
    pools = {
        "/v1/start": launches,
        "/v1/console/start": launches,
        "/browser/open": launches,
        "/rpa/run": launches,
        "/v1/checkpoint": pauses,
        "/v1/ack-pause": pauses,
    }
    app.cleanup_ctx.append(transport)

    @json_errors
    async def forward(req):
        if req.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        headers = {"Content-Type": "application/json"}
        path = req.path
        payload = None
        checked_save = path.removeprefix("/api") in (
            "/v1/console/create-checked",
            "/v1/console/edit-checked",
        )
        if checked_save and not admin:
            # A console envelope may contain an administrator password.
            raise web.HTTPForbidden()
        if desktop:
            # Only this process can grant the local desktop capability. Ignore
            # all client-supplied internal and forwarding headers.
            local = req.transport and req.transport.get_extra_info("sockname")
            if (
                admin
                or req.remote != "127.0.0.1"
                or not local
                or local[0] != "127.0.0.1"
            ):
                raise web.HTTPForbidden()
            headers["X-Internal-Desktop"] = "1"
        if admin:
            if req.headers.get("X-BB-Request") != "1":
                raise web.HTTPForbidden()
            token = req.cookies.get("bb_session", "")
            now = time.monotonic()
            reverify = checked_save or path == "/api/v1/environments/account"
            if reverify and sessions.get(token, 0) <= now:
                raise web.HTTPUnauthorized()
            if path == "/api/login" or reverify:
                # Complete the read before counting failures or checking a session.
                # A client can disconnect or sign out while uploading the body.
                raw = await req.read()
                now = time.monotonic()
                if reverify and sessions.get(token, 0) <= now:
                    raise web.HTTPUnauthorized()
                recent = [t for t in failures.get(req.remote, []) if now - t < 60]
                if len(recent) >= 8:
                    raise web.HTTPTooManyRequests()
                try:
                    body = request_json(raw.decode("utf-8"))
                    entered = body["password"]
                    valid = isinstance(entered, str) and secrets.compare_digest(
                        entered.encode(), password.encode()
                    )
                except (KeyError, ValueError, TypeError, RecursionError):
                    valid = False
                if not valid:
                    failures[req.remote] = recent + [now]
                    if reverify:
                        return api_error(403, "verification_failed")
                    raise web.HTTPUnauthorized()
                if reverify:
                    # Never forward the administrator password to the driver.
                    if checked_save:
                        data = body.get("environment")
                        if (
                            body.keys() != {"password", "environment"}
                            or not isinstance(data, dict)
                            or "password" in data
                        ):
                            raise web.HTTPBadRequest()
                    else:
                        if not isinstance(body.get("id"), str):
                            raise web.HTTPBadRequest()
                        data = {"id": body["id"]}
                    # Avoid expanding a valid multi-byte form past the driver's
                    # body limit. Preserve escaped surrogates for field validation.
                    payload = json.dumps(
                        data, ensure_ascii=False, separators=(",", ":")
                    ).encode(errors="backslashreplace")
                    headers["X-Internal-Verified"] = "1"
            if path == "/api/login":
                sessions.clear()
                token = secrets.token_urlsafe(32)
                sessions[token] = now + 28800
                res = web.json_response(envelope(True))
                res.set_cookie(
                    "bb_session",
                    token,
                    httponly=True,
                    secure=req.secure or os.getenv("BB_SECURE_COOKIE") == "1",
                    samesite="Strict",
                    path="/api",
                    max_age=28800,
                )
                return res
            if sessions.get(token, 0) <= now:
                raise web.HTTPUnauthorized()
            if path == "/api/logout":
                sessions.pop(token, None)
                res = web.json_response(envelope(True))
                res.del_cookie("bb_session", path="/api")
                return res
            headers["X-Internal-Admin"] = "1"
            path = path.removeprefix("/api")
        else:
            headers["X-Api-Key"] = req.headers.get("X-Api-Key", "")
        if not path.startswith("/") or any(
            x in path for x in ("//", "..", "?", "#", "%", "\\")
        ):
            raise web.HTTPBadRequest()
        if payload is None:
            payload = await req.read()
        if admin and sessions.get(token, 0) <= time.monotonic():
            raise web.HTTPUnauthorized()
        try:
            async with req.app[pools.get(path, client_key)].post(
                "http://localhost" + path,
                data=payload,
                headers=headers,
                allow_redirects=False,
            ) as result:
                if result.content_type != "application/json":
                    return api_error(result.status if result.status >= 400 else 502)
                return web.Response(
                    body=await result.read(),
                    status=result.status,
                    content_type="application/json",
                    headers={"Cache-Control": "no-store"},
                )
        except (ClientError, TimeoutError):
            return api_error(503)

    if admin:
        app.router.add_post("/api/{path:.*}", forward)

        async def index(_):
            return web.FileResponse(
                Path(static) / "index.html",
                headers={
                    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
                    "Cache-Control": "no-store",
                },
            )

        async def cache_policy(request, response):
            if request.path.startswith("/api/"):
                response.headers["Cache-Control"] = "no-store"
            elif response.status == 200 and re.fullmatch(
                r"/assets/[\w.-]+-[A-Za-z0-9_-]{8}\.(?:woff2|js|css|svg)",
                request.path,
            ):
                response.headers["Cache-Control"] = (
                    "public, max-age=31536000, immutable"
                )
                if request.path.endswith((".js", ".css")):
                    response.headers["Vary"] = "Accept-Encoding"

        app.on_response_prepare.append(cache_policy)
        app.router.add_get("/", index)
        app.router.add_static("/assets/", Path(static) / "assets")
    else:
        app.router.add_post("/{path:.*}", forward)
    return app


def start(admin, socket_path, host):
    if admin and not (os.path.isfile("/.dockerenv") or os.getenv("BB_DOCKER") == "1"):
        raise RuntimeError("Docker only")
    app = frontend(
        socket_path,
        os.environ["BB_STATIC"] if admin else None,
        secret("BB_ADMIN_PASSWORD") if admin else None,
        desktop=not admin and desktop_mode(host),
    )
    web.run_app(
        app,
        host=host,
        port=8832 if admin else int(os.getenv("BB_API_PORT", "8831")),
        shutdown_timeout=3,
        access_log=None,
        ssl_context=tls(),
    )


if __name__ == "__main__":
    if sys.argv[1:] not in (["web"], ["api"]):
        raise SystemExit("Expected web or api")
    start(
        sys.argv[1] == "web", os.environ["BB_SOCKET"], os.getenv("BB_HOST", "127.0.0.1")
    )
