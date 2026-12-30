"""Exercise handoff deadlines independently of the web server or public websites."""

import asyncio

import pytest
from aiohttp import ClientSession, WSServerHandshakeError

from boringbrowser import Driver, Error
from boringbrowser.api import API
from boringbrowser.control import control
from boringbrowser.driver import Session, StartOwner
from boringbrowser.server import Relay
from boringbrowser.settings import validate_profile


def session(mode):
    driver = type("TestDriver", (), {"running": {}})()
    profile = validate_profile({"id": "sample", "seq": 1, "mode": mode})
    s = Session(driver, profile, mode, "auto", None)
    s.phase = "running"
    driver.running[s.env] = s
    return s


async def pause(s, seconds=30):
    ticket = await control(s, "request", {}, seconds)
    checkpoint = asyncio.create_task(s.checkpoint())
    await asyncio.sleep(0)
    assert s.phase == "paused" and not checkpoint.done()
    return ticket, checkpoint


async def test_handoff_requires_ack_and_heartbeat_never_resumes():
    s = session("resident")
    ticket = await control(s, "request", {}, 30)
    assert ticket["reconnectSeconds"] == 30
    for op in ("click", "key", "text"):
        with pytest.raises(Error, match="pause_not_confirmed"):
            await control(s, op, ticket, 30)
    with pytest.raises(Error, match="control_busy"):
        await control(s, "request", {}, 30)
    with pytest.raises(Error, match="control_expired"):
        await control(s, "heartbeat", {"ticket": "unrelated"}, 30)
    job = asyncio.create_task(s.checkpoint())
    await asyncio.sleep(0)
    deadline = s.paused_until
    timer = s.timeout_task
    renewed = await control(s, "heartbeat", ticket, 60)
    assert renewed == {"state": "paused", "reconnectSeconds": 60}
    assert s.paused_until > deadline and timer is s.timeout_task and not job.done()
    await control(s, "release", ticket, 30)
    await asyncio.wait_for(job, 1)
    assert s.phase == "running" and s.paused_until is None
    with pytest.raises(Error, match="control_expired"):
        await control(s, "release", ticket, 30)


@pytest.mark.parametrize("invalid", [0, -1, True, float("inf"), float("nan")])
async def test_invalid_reconnect_window_never_creates_or_shortens_a_lease(invalid):
    s = session("temporary")
    with pytest.raises(Error, match="invalid_request"):
        await control(s, "request", {}, invalid)
    assert s.phase == "running" and s.timeout_task is None
    ticket = await control(s, "request", {}, 2)
    assert ticket["reconnectSeconds"] == 2
    deadline = s.paused_until
    with pytest.raises(Error, match="invalid_request"):
        await control(s, "heartbeat", ticket, invalid)
    assert s.paused_until == deadline
    await control(s, "release", ticket, 2)


async def test_unconfirmed_request_expires_without_killing_task():
    s = session("temporary")
    ticket = await control(s, "request", {}, 0.01)
    await asyncio.wait_for(s.timeout_task, 1)
    assert s.phase == "running" and not s.closed.is_set()
    with pytest.raises(Error, match="control_expired"):
        await control(s, "heartbeat", ticket, 10)


@pytest.mark.parametrize("mode", ["temporary", "persistent", "resident"])
@pytest.mark.parametrize("heartbeat_first", [False, True])
async def test_expired_request_cannot_claim_a_late_checkpoint(mode, heartbeat_first):
    s = session(mode)
    generation = s.id
    s.attachment_pending = True
    s.start_owner = owner = StartOwner("pending")
    old = await control(s, "request", {"deferUntilHeartbeat": True}, 30)
    await control(s, "heartbeat", old, 30)
    assert s.phase == "pause_requested"
    # Both operations can run before a delayed timer callback.
    s.paused_until = 0
    if heartbeat_first:
        with pytest.raises(Error, match="control_expired"):
            await control(s, "heartbeat", old, 30)
    await s.checkpoint()
    assert s.id == generation and s.phase == "running" and s.ready.is_set()
    assert s.control is None and s.timeout_task is None
    assert s.attachment_pending and s.start_owner is owner and not owner.handed_off

    fresh = await control(s, "request", {}, 30)
    deadline = s.paused_until
    with pytest.raises(Error, match="control_expired"):
        await control(s, "heartbeat", old, 60)
    assert s.paused_until == deadline and s.control == fresh["ticket"]
    await control(s, "release", fresh, 30)


@pytest.mark.parametrize("mode", ["persistent", "temporary"])
async def test_confirmed_timeout_stops_nonresident(mode):
    s = session(mode)
    ticket, job = await pause(s, 0.02)
    await asyncio.wait_for(s.timeout_task, 1)
    with pytest.raises(Error, match="task_ended"):
        await job
    assert s.phase == "stopped" and s.env not in s.driver.running
    with pytest.raises(Error, match="control_expired"):
        await control(s, "release", ticket, 10)


async def test_late_release_cannot_win_a_race_with_expiry():
    s = session("resident")
    ticket, old_job = await pause(s)
    # Simulate a busy event loop running the release just before the timer callback.
    s.paused_until = asyncio.get_running_loop().time() - 1
    with pytest.raises(Error, match="control_expired"):
        await control(s, "release", ticket, 30)
    assert s.phase == "ended"
    with pytest.raises(Error, match="task_ended"):
        await old_job


async def test_expiry_revokes_old_cdp_and_retains_resident_page(tmp_path):
    async with Relay(port=0) as relay, Driver(tmp_path) as driver:
        api = API(driver, relay)
        env = driver.configure(mode="resident")
        s = await driver.launch(env)
        old_id = s.id
        pid = s.pid
        old_ticket = relay.grant(s)["ws"]
        old = await driver.pw.chromium.connect_over_cdp(relay.grant(s)["ws"])
        page = old.contexts[0].pages[0]
        await page.set_content("<input>")
        await page.fill("input", "do not submit")
        with pytest.raises(Error, match="instance_busy"):
            await api.dispatch("/v1/connect", {"id": env}, "*")
        ticket, job = await pause(s, 0.1)
        timer = s.timeout_task
        await asyncio.wait_for(timer, 5)
        with pytest.raises(Error, match="task_ended"):
            await job
        async with asyncio.timeout(3):
            while s.connections or old.is_connected():
                await asyncio.sleep(0.01)
        with pytest.raises(Error, match="control_expired"):
            await control(s, "heartbeat", ticket, 30)
        with pytest.raises(Error, match="instance_changed"):
            await api.dispatch("/v1/connect", {"id": env, "instanceId": old_id}, "*")
        fresh = await api.dispatch("/v1/connect", {"id": env}, "*")
        assert fresh["pid"] == pid and fresh["instanceId"] != old_id
        async with ClientSession() as client:
            with pytest.raises(WSServerHandshakeError) as denied:
                await client.ws_connect(old_ticket)
            assert denied.value.status == 403
        browser = await driver.pw.chromium.connect_over_cdp(fresh["ws"])
        assert (
            await browser.contexts[0].pages[0].input_value("input") == "do not submit"
        )
        await s.checkpoint()
        await browser.close()


async def test_no_pause_without_receipt_and_expiry_cannot_interrupt_automation():
    s = session("temporary")
    before = asyncio.get_running_loop().time()
    grant = await control(s, "request", {"deferUntilHeartbeat": True}, 300)
    assert s.phase == "running" and grant["reconnectSeconds"] == 300
    assert before < s.paused_until <= asyncio.get_running_loop().time() + 10
    await asyncio.wait_for(s.checkpoint(), 1)
    with pytest.raises(Error, match="control_expired"):
        await control(s, "heartbeat", {"ticket": "another"}, 300)
    assert s.phase == "running"
    s.paused_until = before
    with pytest.raises(Error, match="control_expired"):
        await control(s, "heartbeat", grant, 300)
    assert s.phase == "running" and s.control is None and not s.stopping
    await asyncio.wait_for(s.checkpoint(), 1)


async def test_first_heartbeat_activates_reservation_then_checkpoint_pauses():
    s = session("resident")
    data = {"deferUntilHeartbeat": True}
    ticket = await control(s, "request", data, 30)
    with pytest.raises(Error, match="control_busy"):
        await control(s, "request", data, 30)
    with pytest.raises(Error, match="pause_not_confirmed"):
        await control(s, "text", {**ticket, "text": "example"}, 30)
    response = await control(s, "heartbeat", ticket, 30)
    assert response == {"state": "pause_requested", "reconnectSeconds": 30}
    job = asyncio.create_task(s.checkpoint())
    await asyncio.sleep(0)
    assert s.phase == "paused" and not job.done()
    await control(s, "release", ticket, 30)
    await asyncio.wait_for(job, 1)
    assert s.phase == "running" and not s.control


async def test_unused_reservation_can_be_cancelled_without_pausing():
    s = session("persistent")
    with pytest.raises(Error, match="invalid_request"):
        await control(s, "request", {"deferUntilHeartbeat": 1}, 30)
    ticket = await control(s, "request", {"deferUntilHeartbeat": True}, 2)
    assert s.paused_until <= asyncio.get_running_loop().time() + 2
    await control(s, "release", ticket, 2)
    assert s.phase == "running" and not s.control
    with pytest.raises(Error, match="control_expired"):
        await control(s, "heartbeat", ticket, 2)
    await asyncio.wait_for(s.checkpoint(), 1)
