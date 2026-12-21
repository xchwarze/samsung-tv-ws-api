"""Tests for asynchronous Art Mode status."""

from collections.abc import Callable
import json
from unittest.mock import AsyncMock, Mock, call

import pytest
from websockets.exceptions import ConnectionClosedOK

from samsungtvws.art import SamsungTVAsyncArtMode
from samsungtvws.exceptions import ConnectionFailure

from .const import MS_CHANNEL_CONNECT_SAMPLE, MS_CHANNEL_READY_SAMPLE

HANDSHAKE = (MS_CHANNEL_CONNECT_SAMPLE, MS_CHANNEL_READY_SAMPLE)


def _frame(**payload: str) -> str:
    return json.dumps({"event": "d2d_service_message", "data": json.dumps(payload)})


def _receive(art: SamsungTVAsyncArtMode, **payload: str) -> None:
    art._websocket_event("d2d_service_message", {"data": json.dumps(payload)})


def _last_query(connection: Mock) -> dict[str, str]:
    request = json.loads(connection.send.call_args.args[0])
    return json.loads(request["params"]["data"])


@pytest.mark.asyncio
async def test_art_mode_updates(
    async_connection: Mock, block_recv_until_close: Callable[..., None]
) -> None:
    """Track replies and broadcasts, ignoring duplicates and late replies."""
    block_recv_until_close(*HANDSHAKE)
    changed = Mock()
    async with SamsungTVAsyncArtMode("127.0.0.1") as art:
        await art.start_listening(on_status_change=changed)
        assert art.status is None
        await art.request_status()
        query = _last_query(async_connection)
        assert query["request"] == "get_artmode_status"
        assert query["id"] == query["request_id"]
        _receive(art, event="artmode_status", value="on", request_id=query["id"])
        assert art.status is True
        _receive(art, event="art_mode_changed", status="on")

        await art.request_status()
        request_id = _last_query(async_connection)["request_id"]
        _receive(art, event="art_mode_changed", status="off")
        _receive(art, event="artmode_status", value="on", request_id=request_id)
        await art.request_status()
        assert art.status is False
        assert changed.call_args_list == [call(True), call(False)]

    assert art.status is None
    assert changed.call_args_list == [call(True), call(False), call(None)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data",
    [
        pytest.param("not JSON", id="invalid-json"),
        pytest.param("[]", id="non-object"),
        pytest.param(
            '{"event":"artmode_status","request_id":"other","value":"off"}',
            id="wrong-request",
        ),
        pytest.param(
            '{"event":"art_mode_changed","status":"unknown"}', id="invalid-status"
        ),
    ],
)
async def test_ignored_message(
    async_connection: Mock, block_recv_until_close: Callable[..., None], data: str
) -> None:
    """An ignored frame must not change a known state or discard the pending query."""
    block_recv_until_close(*HANDSHAKE)
    changed = Mock()
    async with SamsungTVAsyncArtMode("127.0.0.1") as art:
        await art.start_listening(on_status_change=changed)
        _receive(art, event="art_mode_changed", status="on")
        await art.request_status()
        art._websocket_event("d2d_service_message", {"data": data})
        assert art.status is True
        changed.assert_called_once_with(True)
        request_id = _last_query(async_connection)["request_id"]
        _receive(art, event="artmode_status", value="off", request_id=request_id)
        assert art.status is False


@pytest.mark.asyncio
@pytest.mark.parametrize("standby", [True, False], ids=["standby", "disconnect"])
async def test_status_cleared(async_connection: Mock, standby: bool) -> None:
    """Report unknown status once on standby or loss of the connection."""
    frames = [*HANDSHAKE, _frame(event="art_mode_changed", status="on")]
    if standby:
        frames.append(_frame(event="go_to_standby"))
    async_connection.recv = AsyncMock(
        side_effect=[*frames, ConnectionClosedOK(None, None)]
    )
    changed = Mock()
    async with SamsungTVAsyncArtMode("127.0.0.1") as art:
        statuses = []
        await art.start_listening(
            lambda event, response: statuses.append(art.status),
            on_status_change=changed,
        )
        assert art._recv_loop is not None
        await art._recv_loop
        assert statuses == ([True, None] if standby else [True])
        assert art.status is None
        assert not art.is_alive()
        with pytest.raises(ConnectionFailure, match="listener is not running"):
            await art.request_status()
    assert changed.call_args_list == [call(True), call(None)]


@pytest.mark.asyncio
async def test_request_without_listener(mock_connect: AsyncMock) -> None:
    """A query requires a running listener and cannot open a socket on its own."""
    art = SamsungTVAsyncArtMode("127.0.0.1")
    with pytest.raises(ConnectionFailure, match="listener is not running"):
        await art.request_status()
    mock_connect.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "frames", [[], [MS_CHANNEL_CONNECT_SAMPLE]], ids=["connect", "ready"]
)
async def test_art_mode_handshake_timeout(
    async_connection: Mock, frames: list[str]
) -> None:
    """Close the socket if either part of the Art channel handshake times out."""
    async_connection.recv = AsyncMock(side_effect=[*frames, TimeoutError])
    art = SamsungTVAsyncArtMode("127.0.0.1")
    with pytest.raises(TimeoutError):
        await art.start_listening()
    async_connection.close.assert_awaited_once()
    assert art.status is None
