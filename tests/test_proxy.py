import asyncio

import pytest

from boringbrowser.proxy import AuthSocks


@pytest.mark.parametrize("accept", [True, False])
async def test_socks5_wire(accept):
    seen = []

    async def proxy(r, w):
        try:
            seen.append(await r.readexactly(3))
            w.write(bytes((5, 2)))
            seen.append(await r.readexactly(5))
            w.write(bytes((1, 0 if accept else 1)))
            if accept:
                addr = await r.readexactly(10)
                w.write(bytes((5, 0)) + addr[2:])
                w.write(await r.readexactly(4))
                await w.drain()
        finally:
            w.close()

    async with await asyncio.start_server(proxy, "127.0.0.1", 0) as srv:
        a = AuthSocks(
            {
                "server": "socks5://127.0.0.1:" + str(srv.sockets[0].getsockname()[1]),
                "username": "u",
                "password": "p",
            }
        )
        try:
            route = await a.start()
            r, w = await asyncio.open_connection(
                "127.0.0.1", int(route["server"].split(":")[-1])
            )
            w.write(bytes((5, 1, 0)))
            assert await r.readexactly(2) == bytes((5, 0))
            w.write(bytes((5, 1, 0, 1, 127, 0, 0, 1, 0, 80)))
            assert (await asyncio.wait_for(r.readexactly(10), 2))[1] == (
                0 if accept else 1
            )
            assert seen == [bytes((5, 1, 2)), bytes((1, 1, 117, 1, 112))]
            if accept:
                w.write(b"ping")
                assert await r.readexactly(4) == b"ping"
            w.close()
            await w.wait_closed()
        finally:
            await a.close()
