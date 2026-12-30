# SPDX-License-Identifier: GPL-3.0-only
"""Validate service configuration without loading keys or binding sockets."""

import ssl
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from boringbrowser import gateway, server
from boringbrowser.settings import Error


@pytest.fixture
def context(monkeypatch):
    for key in ("BB_TLS_CERT", "BB_TLS_KEY", "BB_DESKTOP", "BB_API_PORT"):
        monkeypatch.delenv(key, raising=False)
    with patch.object(gateway.ssl, "SSLContext") as factory:
        yield factory


def test_api_loads_both_files_once(monkeypatch, context):
    assert gateway.tls() is None
    context.assert_not_called()
    monkeypatch.setenv("BB_TLS_CERT", "fixture-chain")
    monkeypatch.setenv("BB_TLS_KEY", "fixture-key")
    with patch.object(gateway.web, "run_app") as run:
        gateway.start(False, "fixture.sock", "127.0.0.1")
    context.assert_called_once_with(ssl.PROTOCOL_TLS_SERVER)
    context.return_value.load_cert_chain.assert_called_once_with(
        "fixture-chain", "fixture-key"
    )
    assert run.call_args.kwargs["ssl_context"] is context.return_value


@pytest.mark.parametrize(
    "cert,key", [(None, "k"), ("c", None), ("", "k"), ("c", ""), ("", "")]
)
async def test_partial_config_stops_before_listening(monkeypatch, context, cert, key):
    if cert is not None:
        monkeypatch.setenv("BB_TLS_CERT", cert)
    if key is not None:
        monkeypatch.setenv("BB_TLS_KEY", key)
    with (
        patch.object(gateway.web, "run_app") as run,
        patch.object(server.web, "AppRunner") as runner,
    ):
        with pytest.raises(ValueError, match="Set both BB_TLS_CERT and BB_TLS_KEY"):
            gateway.start(False, "fixture.sock", "127.0.0.1")
        with pytest.raises(ValueError, match="Set both BB_TLS_CERT and BB_TLS_KEY"):
            await server.Relay().__aenter__()
    context.assert_not_called()
    run.assert_not_called()
    runner.assert_not_called()


@pytest.mark.parametrize("error", [OSError, ssl.SSLError, ValueError])
def test_invalid_pair_does_not_expose_paths(monkeypatch, context, error):
    monkeypatch.setenv("BB_TLS_CERT", "fixture-chain")
    monkeypatch.setenv("BB_TLS_KEY", "fixture-key")
    context.return_value.load_cert_chain.side_effect = error("fixture-key")
    with pytest.raises(
        ValueError, match="^Cannot load BB_TLS_CERT and BB_TLS_KEY$"
    ) as failure:
        gateway.tls()
    assert failure.value.__context__ is None


@pytest.mark.parametrize(
    "secure, advertised, expected",
    [
        (False, None, "ws://127.0.0.1:12345"),
        (True, None, "wss://127.0.0.1:12345"),
        (False, "wss://relay.test/cdp/", "wss://relay.test/cdp"),
        (True, "wss://relay.test:9443", "wss://relay.test:9443"),
    ],
)
async def test_relay_announces_actual_port_or_explicit_proxy(
    monkeypatch, context, secure, advertised, expected
):
    if secure:
        monkeypatch.setenv("BB_TLS_CERT", "fixture-chain")
        monkeypatch.setenv("BB_TLS_KEY", "fixture-key")
    host = "0.0.0.0" if advertised else "127.0.0.1"
    runner = SimpleNamespace(
        setup=AsyncMock(), cleanup=AsyncMock(), addresses=[(host, 12345)]
    )
    site = Mock(start=AsyncMock())
    with (
        patch.object(server.web, "AppRunner", return_value=runner),
        patch.object(server.web, "TCPSite", return_value=site) as bind,
    ):
        async with server.Relay(host, 0, advertised) as relay:
            assert relay._url("test") == expected + "/connect/test"
    bind.assert_called_once_with(
        runner, host, 0, ssl_context=context.return_value if secure else None
    )
    assert context.call_count == int(secure)
    site.start.assert_awaited_once()
    runner.cleanup.assert_awaited_once()


async def test_non_loopback_requires_public_url_before_binding(context):
    with (
        patch.object(server.web, "AppRunner") as runner,
        pytest.raises(Error, match="public_cdp_url_required"),
    ):
        await server.Relay("0.0.0.0").__aenter__()
    runner.assert_not_called()
