# SPDX-License-Identifier: GPL-3.0-only
"""Close a scoped snapshot or reconcile a confirmed, already dead browser."""

from ._closing import close_many, process_exited
from .settings import Error, check


async def _reset(driver, ident, authorized):
    item = driver.running.get(ident)
    if item is None:
        if getattr(driver, "_retiring", None):
            driver.check_retiring(ident)
        return {}
    check(authorized(item.profile), "not_found", 404)
    generation = item.id
    browser = getattr(item, "browser", None)
    closed = getattr(item, "closed", None)
    finished = closed is not None and closed.is_set() and item.phase == "stopped"
    check(
        not any(session is item for session in getattr(driver, "_opening", ()))
        and (item.phase != "starting" or browser is not None)
        and (
            finished
            or not (getattr(item, "stopping", False) or item.phase == "stopping")
        ),
        "closing",
        409,
    )
    check(
        browser is not None
        and browser.is_connected() is False
        and process_exited(
            getattr(item, "pid", None), getattr(item, "_pid_start", None)
        ),
        "environment_busy",
        409,
    )
    # Normal disconnects own an exit stack. Wait for it rather than erasing
    # the record and letting another launch race profile cleanup.
    if not finished:
        await item.stop()
    current = driver.running.get(ident)
    if current is not None:
        check(current is item and current.id == generation, "instance_changed", 409)
        check(
            closed is not None and closed.is_set() and item.phase == "stopped",
            "closing",
            409,
        )
        # Only a stale entry with a completed exit stack can reach this point.
        del driver.running[ident]
        if (capacity := getattr(driver, "_capacity", None)) is not None:
            capacity.set()
        if getattr(driver, "idle_seconds", None) is not None:
            driver._arm_idle()
    return {}


async def dispatch_closing(driver, path, data, get, authorized):
    if path == "/browser/closing/reset":
        check(data.keys() == {"id"})
        return await _reset(driver, get(data["id"])["id"], authorized)
    wanted = None
    if path == "/browser/close/byseqs":
        check(data.keys() == {"seqs"})
        seqs = data["seqs"]
        check(isinstance(seqs, list) and all(type(i) is int for i in seqs))
        wanted = set(seqs)
    else:
        check(path in ("/browser/close/all", "/v1/stop-all") and not data)

    def included(ident, session):
        saved = driver.store.data["profiles"].get(ident)
        return (
            authorized(session.profile)
            and (saved is None or authorized(saved))
            and (wanted is None or session.profile["seq"] in wanted)
        )

    count, failed = await close_many(
        driver, included, include_transient=path == "/browser/close/all"
    )
    if failed:
        raise Error("operation_failed", 502)
    return {"closed": count}
