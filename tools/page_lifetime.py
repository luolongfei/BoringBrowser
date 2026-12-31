# SPDX-License-Identifier: GPL-3.0-only
"""Check that closing a tab preserves the original form on the packaged desktop."""

import asyncio
import json
import os
import platform
import tempfile
import time

from boringbrowser import Driver

from .benchmark import PAGE, summary

_CHECKPOINTS = (0, 1, 4, 8, 12)
_METRICS = ("processes", "pssMiB", "cpuPercent", "sampleMs")


async def observe(session):
    context = session.context
    main = session.page
    await context.set_offline(True)
    await main.set_content('<!doctype html><title>Main</title><input id="draft">')
    await main.fill("#draft", "kept")
    samples, latencies = [], []
    for count in range(_CHECKPOINTS[-1] + 1):
        if count:
            started = time.perf_counter()
            child = await context.new_page()
            try:
                await child.set_content(PAGE)
                if await child.locator("main p").count() != 200:
                    raise RuntimeError("incomplete_fixture")
            finally:
                await child.close()
            latencies.append((time.perf_counter() - started) * 1000)
        if context.pages != [main] or await main.input_value("#draft") != "kept":
            raise RuntimeError("form_or_target_lost")
        if count in _CHECKPOINTS:
            # One measurement after closure. The CPU interval excludes the
            # preceding work. Missing metrics stay null, never zero.
            usage = await session.resources()
            samples.append({"closed": count, **{k: usage[k] for k in _METRICS}})
    return {
        "workload": "one-form-sequential-tabs-v1",
        "chromium": session.browser.version,
        "arch": platform.machine(),
        "mode": "headed",
        "closed": len(latencies),
        "maxPages": 2,
        "formKept": True,
        "cycleMs": summary(latencies),
        "samples": samples,
    }


async def run():
    if os.getenv("BB_TEST_DESKTOP") != "1" or not os.getenv("BB_EXPECTED_VERSION"):
        raise RuntimeError("requires_packaged_desktop")
    with tempfile.TemporaryDirectory(prefix="bb-lifetime-") as root:
        async with Driver(root, max_instances=1) as driver:
            async with await driver.launch(headed=True) as session:
                if session.browser.version != os.environ["BB_EXPECTED_VERSION"]:
                    raise RuntimeError("candidate_version_mismatch")
                async with asyncio.timeout(90):
                    result = await observe(session)
            if driver.running:
                raise RuntimeError("instance_not_released")
    return result


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run()), allow_nan=False))
