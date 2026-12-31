# SPDX-License-Identifier: GPL-3.0-only
"""Share only an in-flight cache inspection, never a completed measurement."""

import asyncio
from copy import deepcopy

from . import cache
from ._lifecycle import rollback
from .settings import Error, check


class _Scan:
    def __init__(self, key):
        self.key = key
        self.task = None
        self.readers = 0


async def measure(driver, ids, extensions, storage):
    # Each caller has already passed the API's own group and revision checks
    # and the driver's stopped-target checks. Order matters for partial scans.
    key = (tuple(ids), extensions, storage)
    store = driver.store
    active = driver._cache_measuring
    if active is None:
        store._watch_cache(ids)
        active = driver._cache_measuring = _Scan(key)
    else:
        check(
            active.key == key
            and active.task is not None
            and not active.task.done()
            and not active.task.cancelling(),
            "cache_usage_busy",
            429,
        )
        check(store._cache_unchanged(), "profile_changed", 409)

    active.readers += 1
    try:
        if active.task is None:
            active.task = driver.schedule(
                cache.usage(store.root, ids, extensions, storage)
            )
        try:
            result = await asyncio.shield(active.task)
        except Error as exc:
            # Do not hand out a shared, mutable exception to multiple readers.
            raise Error(exc.code, exc.status) from None
        except asyncio.CancelledError as cancel:
            if active.readers == 1:
                # The final reader owns cancellation. Join the thread's cleanup
                # even if this caller receives another cancellation.
                active.task.cancel()
                await rollback(
                    asyncio.gather(active.task, return_exceptions=True), cancel
                )
            raise
        check(driver.store is store, "driver_closed", 409)
        driver._cache_targets(ids, extensions)
        check(store._cache_unchanged(), "profile_changed", 409)
        return deepcopy(result)
    finally:
        active.readers -= 1
        if not active.readers:
            store._cache_watch = None
            driver._cache_measuring = None
