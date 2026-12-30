# SPDX-License-Identifier: GPL-3.0-only
"""Exercise SDK selection semantics without starting a driver."""

from unittest.mock import AsyncMock, call

import pytest

from boringbrowser import Client, Error


async def test_environment_selection_preserves_omission_and_empty_lists():
    client = Client("http://127.0.0.1:1", "fixture")
    path = "/v1/environments"
    rows = [{"id": "demo"}]
    client.call = AsyncMock(return_value=rows)  # Legacy drivers returned all for [].
    filters = {"groupId": "default", "name": "Test"}
    selection = ["demo", "other", "demo"]
    assert await client.environments() == rows
    assert await client.environments(**filters) == rows
    assert await client.environments(ids=selection, **filters) == rows
    assert await client.environments(ids=("demo",)) == rows
    assert await client.environments(ids=[], **filters) == []
    assert await client.environments(ids=()) == []
    selection.clear()
    assert client.call.await_args_list == [
        call(path),
        call(path, **filters),
        call(path, ids=["demo", "other", "demo"], **filters),
        call(path, ids=["demo"]),
        call(path, ids=[], **filters),
        call(path, ids=[]),
    ]
    client.call.side_effect = Error("forbidden", 403)
    with pytest.raises(Error, match="forbidden"):
        await client.environments(ids=[])


async def test_invalid_environment_selection_never_reaches_the_driver():
    client = Client("http://127.0.0.1:1", "fixture")
    client.call = AsyncMock()
    for ids in ("demo", "", b"abc", {}, None, False, 0):
        with pytest.raises(Error, match="^invalid_request$"):
            await client.environments(ids=ids)
    for value in ("", "bad id", "a" * 65, None, [], True, 1):
        with pytest.raises(Error, match="^invalid_id$"):
            await client.environments(ids=["demo", value])
    client.call.assert_not_awaited()
