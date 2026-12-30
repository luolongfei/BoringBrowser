# SPDX-License-Identifier: GPL-3.0-only
"""Cancellation cannot undo a resource request already sent to Chromium."""

import asyncio
from contextlib import suppress


async def rollback(operation, cause):
    """Join cleanup even on repeated cancellation. Preserve the first failure."""
    task = asyncio.ensure_future(operation)
    while not task.done():
        with suppress(asyncio.CancelledError, Exception):
            await asyncio.shield(task)
    try:
        task.result()
    except (asyncio.CancelledError, Exception) as failure:
        cause.add_note(f"Cleanup failed: {type(failure).__name__}")


async def exit_scope(operation, failure):
    """Surface a cleanup error only when the caller completed normally."""
    if failure is None:
        await operation
    else:
        await rollback(operation, failure)


async def protected(operation, undo=None):
    task = asyncio.ensure_future(operation)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError as cancel:

        async def settle():
            result = await task
            if undo is not None:
                await undo(result)

        await rollback(settle(), cancel)
        raise


async def acquire_context(operation):
    return await protected(operation, lambda context: context.close())
