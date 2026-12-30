"""In-process SOCKS5 adapter for Chromium versions without RFC 1929 support."""

import asyncio
from contextlib import suppress
from importlib import import_module
from urllib.parse import urlsplit

from ._lifecycle import protected, rollback

HANDSHAKE_TIMEOUT = 12
WRITE_TIMEOUT = 60
HALF_CLOSE_IDLE = 60
CLOSE_TIMEOUT = 1

try:
    _native = import_module("._socks5", __package__)
except ModuleNotFoundError as exc:
    if exc.name != f"{__package__}._socks5":
        raise
    _native = None


async def _authenticate(source, remote, user, password):
    remote.write(b"\x05\x01\x02")
    method = await source.readexactly(2)
    if _native is not None:
        state, packet = _native.begin(method, user, password)
        remote.write(packet)
        _native.finish(state, await source.readexactly(2))
    else:
        if method != b"\x05\x02" or not (
            1 <= len(user) <= 255 and 1 <= len(password) <= 255
        ):
            raise ConnectionError("SOCKS5 authentication required")
        remote.write(bytes((1, len(user))) + user + bytes((len(password),)) + password)
        if await source.readexactly(2) != b"\x01\x00":
            raise ConnectionError("SOCKS5 authentication failed")


class AuthSocks:
    def __init__(self, proxy):
        self.target = urlsplit(proxy["server"])
        self.user = proxy["username"].encode()
        self.password = proxy["password"].encode()
        self.clients = set()
        self.finishing = set()
        self._started = False
        self.closing = False
        self.server = None

    async def start(self):
        if self._started or self.closing:
            raise RuntimeError("adapter is single-use")
        self._started = True
        try:
            # Own the socket before activation can yield with a live listener.
            self.server = await asyncio.start_server(
                self.accept, "127.0.0.1", 0, start_serving=False
            )
            if not self.closing:
                await self.server.start_serving()
            if self.closing:
                raise RuntimeError("adapter closed during startup")
            port = self.server.sockets[0].getsockname()[1]
            return {"server": f"socks5://127.0.0.1:{port}"}
        except BaseException as failure:
            await rollback(self.close(), failure)
            raise

    async def close(self):
        # Python 3.12+ can wait for active TCP clients in wait_closed().
        # Cancel their session tasks before waiting for the listener.
        if self.server is not None:
            self.server.close()
        if not self.closing:
            self.closing = True
            self.user = self.password = b""
            for task in self.clients:
                task.cancel()
        # A cancelled caller must not cancel the handlers' stream cleanup.
        await protected(self._wait_closed())

    async def _wait_closed(self):
        await asyncio.gather(*self.clients, *self.finishing, return_exceptions=True)
        if self.server is not None:
            await self.server.wait_closed()

    async def accept(self, reader, writer):
        if self.closing:
            writer.close()
            return
        current = asyncio.current_task()
        self.clients.add(current)
        remote = None
        negotiating = True
        try:
            async with asyncio.timeout(HANDSHAKE_TIMEOUT):
                ver, n = await reader.readexactly(2)
                if ver != 5 or 0 not in await reader.readexactly(n):
                    return
                writer.write(b"\x05\x00")
                if await reader.readexactly(3) != b"\x05\x01\x00":
                    return
                dest = await address(reader)
                source, remote = await asyncio.open_connection(
                    self.target.hostname, self.target.port
                )
                await _authenticate(source, remote, self.user, self.password)
                remote.write(b"\x05\x01\x00" + dest)
                response = await source.readexactly(3)
                bound = await address(source)
                negotiating = False
                writer.write(response + bound)
                await writer.drain()
                if response != b"\x05\x00\x00":
                    return
            await duplex(reader, remote, source, writer)
        except (OSError, asyncio.IncompleteReadError, ValueError):
            # Once connected, the byte stream belongs exclusively to the client.
            if negotiating and not writer.is_closing():
                with suppress(OSError):
                    writer.write(b"\x05\x01\0\x01" + bytes(6))
        finally:
            # A concurrent close must join, not cancel, a handler in cleanup.
            self.clients.discard(current)
            self.finishing.add(current)
            try:
                await asyncio.gather(_shutdown(writer), _shutdown(remote))
            finally:
                self.finishing.discard(current)


async def _shutdown(writer):
    if writer is None:
        return
    writer.close()
    try:
        async with asyncio.timeout(CLOSE_TIMEOUT):
            await writer.wait_closed()
    except (OSError, asyncio.CancelledError) as error:
        writer.transport.abort()
        if isinstance(error, asyncio.CancelledError):
            raise


async def address(r):
    kind = (await r.readexactly(1))[0]
    prefix = bytes([kind])
    if kind == 3:
        length = (await r.readexactly(1))[0]
        prefix += bytes([length])
    else:
        length = {1: 4, 4: 16}.get(kind)
    if not length:
        raise ValueError("invalid SOCKS address")
    return prefix + await r.readexactly(length + 2)


async def duplex(a, b, c, d):
    """Forward EOF independently. Allow an active reply to outlive the request."""
    loop = asyncio.get_running_loop()

    async def pipe(reader, writer):
        while chunk := await reader.read(65536):
            writer.write(chunk)
            if writer.transport.get_write_buffer_size():
                async with asyncio.timeout(WRITE_TIMEOUT):
                    await writer.drain()
            # Either peer may remain idle indefinitely before the next read.
            del chunk
            if idle.when() is not None and not idle.expired():
                idle.reschedule(loop.time() + HALF_CLOSE_IDLE)
        writer.write_eof()
        if idle.when() is None:
            idle.reschedule(loop.time() + HALF_CLOSE_IDLE)

    # Bidirectional idle sockets are legitimate for long-running browser pages.
    # Start an idle deadline only once a peer has closed its write side.
    async with asyncio.timeout(None) as idle:
        tasks = [asyncio.create_task(pipe(a, b)), asyncio.create_task(pipe(c, d))]
        try:
            await asyncio.gather(*tasks)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
