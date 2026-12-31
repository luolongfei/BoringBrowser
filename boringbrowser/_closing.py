# SPDX-License-Identifier: GPL-3.0-only
"""Drain a bounded number of independent browser exit stacks at a time."""

import asyncio
import os
import sys
from collections import deque
from pathlib import Path

from ._lifecycle import protected


def process_exited(pid, original):
    # A broken control channel alone doesn't establish that the profile is free.
    if os.name != "posix" or type(pid) is not int or pid <= 0:
        return False
    try:
        os.kill(pid, 0)  # Existence probe only. Never signal a replacement process.
    except ProcessLookupError:
        return True
    except (OSError, OverflowError):
        return False
    if sys.platform != "linux":
        return False

    from .resources import proc_stat

    try:
        _, birth, _ = proc_stat(Path("/proc") / str(pid))
    except ProcessLookupError:  # A zombie has already released its file handles.
        return True
    except (OSError, ValueError, IndexError):
        return False
    return type(original) is int and original > 0 and birth != original


async def close_many(driver, allowed=None, *, include_transient=True):
    # Snapshot the identities before yielding. Never enumerate new launches
    # while earlier instances are freeing capacity for queued requests.
    pending = deque(
        (ident, session, session.id)
        for ident, session in driver.running.items()
        if session.phase != "stopped"
        and (include_transient or session.phase not in ("starting", "stopping"))
        and (allowed is None or allowed(ident, session))
    )
    if not pending:
        return 0, False

    waiting = []

    def unconfirmed(ident, process):
        # A finished exit stack can still leave a Chromium process flushing a
        # saved profile. Ignore unrelated records and temporary launches.
        return (
            process is not None
            and getattr(driver, "_retiring", {}).get(ident) == process
            and not process_exited(*process)
        )

    async def drain():
        count, failed = 0, False
        while pending:
            ident, session, generation = pending.popleft()
            if (
                driver.running.get(ident) is not session
                or session.id != generation
                or (allowed is not None and not allowed(ident, session))
            ):
                continue
            process = None
            if allowed is not None and getattr(session, "mode", None) != "temporary":
                process = (
                    getattr(session, "pid", None),
                    getattr(session, "_pid_start", None),
                )
            # Only Session.stop() claims the exit stack. A phase label on its
            # own does not guarantee anyone will set the closed event.
            if getattr(session, "stopping", False):
                # An earlier stop may be waiting for a still-queued session.
                # Join it after dispatching all outstanding stops, never in a slot.
                waiting.append((session.closed, ident, process))
                continue
            try:
                await session.stop()
                if unconfirmed(ident, process):
                    failed = True
                else:
                    count += 1
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 - report after draining.
                # Don't keep a per-window traceback or abandon subsequent targets.
                failed = True
        return count, failed

    async def settle():
        limit = min(len(pending), getattr(driver, "max_starting", None) or 4, 4)
        results = await asyncio.gather(*(drain() for _ in range(limit)))
        failed = any(error for _, error in results)
        for closed, ident, process in waiting:
            await closed.wait()
            if unconfirmed(ident, process):
                failed = True
        return sum(n for n, _ in results), failed

    return await protected(settle())
