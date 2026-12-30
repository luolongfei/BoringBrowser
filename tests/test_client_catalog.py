# SPDX-License-Identifier: GPL-3.0-only
"""Manage a synthetic catalog through the standalone HTTP API."""

import tempfile
from pathlib import Path

import pytest
from aiohttp.test_utils import TestServer

from boringbrowser import Client, Error
from boringbrowser.server import frontend, supervise


@pytest.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.delenv("BB_DESKTOP", raising=False)
    keys = {"demo": "*", "limited": ["default"]}
    with tempfile.TemporaryDirectory(prefix="bb-catalog-", dir="/tmp") as d:
        sock = Path(d) / "driver.sock"
        async with (
            supervise(tmp_path, sock, keys, port=0),
            TestServer(frontend(sock)) as server,
            Client(server.make_url("/"), "demo") as sdk,
        ):
            yield sdk


async def test_group_order_and_guarded_deletion(client):
    original = await client.groups()
    team = await client.create_group("Training", sort_num=-1)
    ident = team["id"]
    assert await client.edit_group(ident, "Review") == team
    assert await client.groups() == [
        {"id": ident, "groupName": "Review", "sortNum": -1},
        *original,
    ]
    await client.edit_group(ident, "Review", sort_num=0)
    assert (await client.groups())[-1]["sortNum"] == 0
    env = await client.create(name="Lesson", groupId=ident)
    with pytest.raises(Error, match="group_not_empty"):
        await client.delete_group(ident)
    await client.delete(env["id"])
    assert await client.delete_group(ident) == team
    assert await client.groups() == original


async def test_partial_tag_edits_and_ordered_relations(client):
    first = await client.create_tag("Chapter", "#1188AA")
    second = await client.create_tag("Draft", "#990033")
    a, b = first["id"], second["id"]
    renamed = await client.edit_tag(a, name="Lesson")
    assert renamed == {**first, "tagName": "Lesson"}
    recolored = await client.edit_tag(a, color="#553399")
    assert recolored == {**renamed, "tagColor": "#553399"}
    assert await client.tags() == [recolored, second]
    env = (await client.create(name="Example"))["id"]
    assert await client.update_tags(env, add=(b, a, b)) == {}
    assert await client.update_tags(env) == {}
    with pytest.raises(Error, match="invalid_tags"):
        await client.update_tags(env, add=[a], remove=[a])
    with pytest.raises(Error, match="tag_in_use"):
        await client.delete_tag(b)
    assert (await client.detail(env))["tags"] == [b, a]
    await client.update_tags(env, remove=[b])
    assert await client.delete_tag(b) == {}
    assert await client.tags() == [recolored]
    assert (await client.detail(env))["tags"] == [a]


async def test_catalog_respects_the_api_key_scope(client):
    original = await client.groups()
    await client.create_group("Private")
    env = (await client.create(name="Example"))["id"]
    async with Client(client.url, "limited") as scoped:
        assert await scoped.groups() == original
        with pytest.raises(Error, match="forbidden"):
            await scoped.create_group("Another")
        with pytest.raises(Error, match="forbidden"):
            await scoped.tags()
        with pytest.raises(Error, match="forbidden"):
            await scoped.update_tags(env)
    assert len(await client.groups()) == len(original) + 1
