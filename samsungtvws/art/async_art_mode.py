"""
SamsungTVWS - Samsung Smart TV WS API wrapper

Copyright (C) 2019 DSR! <xchwarze@gmail.com>

SPDX-License-Identifier: LGPL-3.0
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
import json
import sys
from typing import Any
from uuid import uuid4

from websockets.asyncio.client import ClientConnection

if sys.version_info >= (3, 11):
    from asyncio import timeout
else:
    from async_timeout import timeout

from .. import exceptions, helper
from ..async_connection import SamsungTVWSAsyncConnection
from ..event import D2D_SERVICE_MESSAGE_EVENT, MS_CHANNEL_READY_EVENT
from .art import ART_ENDPOINT, ArtChannelEmitCommand

EventCallback = Callable[[str, Any], Awaitable[None] | None]
StatusCallback = Callable[[bool | None], None]


class SamsungTVAsyncArtMode(SamsungTVWSAsyncConnection):
    """Track Art Mode on a connected Art channel."""

    def __init__(
        self,
        host: str,
        token: str | None = None,
        port: int = 8001,
        timeout: float | None = None,
        name: str = "SamsungTvRemote",
    ) -> None:
        super().__init__(
            host,
            endpoint=ART_ENDPOINT,
            token=token,
            port=port,
            timeout=timeout,
            key_press_delay=0,
            name=name,
        )
        self._status: bool | None = None
        self._on_status_change: StatusCallback | None = None
        self._request_id: str | None = None

    async def open(self) -> ClientConnection:
        """Open the Art channel and wait for it to be ready."""
        if self.connection is not None:
            return self.connection
        ready = False
        try:
            async with timeout(self.timeout):
                connection = await super().open()
                response = helper.process_api_response(await connection.recv())
                if response.get("event") != MS_CHANNEL_READY_EVENT:
                    raise exceptions.ConnectionFailure(response)
                ready = True
        finally:
            if not ready:
                await self.close()
        return connection

    async def start_listening(
        self,
        callback: EventCallback | None = None,
        *,
        on_status_change: StatusCallback | None = None,
    ) -> None:
        """Listen for events and notify the caller when Art Mode changes."""
        # An eager receive task can process buffered events before start_listening returns.
        if self.connection is None:
            self._on_status_change = on_status_change
        await super().start_listening(callback)

    async def _do_start_listening(
        self, callback: EventCallback | None, connection: ClientConnection
    ) -> None:
        try:
            await super()._do_start_listening(callback, connection)
        finally:
            self._set_status(None)

    def is_alive(self) -> bool:
        """Return whether the Art channel can still receive updates."""
        return super().is_alive() and not (
            self._recv_loop is not None and self._recv_loop.done()
        )

    @property
    def status(self) -> bool | None:
        """Return the last confirmed state while the Art channel is alive."""
        return self._status if self.is_alive() else None

    def _set_status(self, status: bool | None) -> None:
        # A reply sent before a mode change may arrive after the broadcast.
        self._request_id = None
        if status is not self._status:
            self._status = status
            if self._on_status_change is not None:
                self._on_status_change(status)

    async def request_status(self) -> None:
        """Request an update without waiting for a response."""
        if self._recv_loop is None or not self.is_alive():
            raise exceptions.ConnectionFailure("Art Mode listener is not running")
        self._request_id = str(uuid4())
        await self.send_command(
            ArtChannelEmitCommand.art_app_request(
                {
                    "request": "get_artmode_status",
                    "id": self._request_id,
                    "request_id": self._request_id,
                }
            )
        )

    async def close(self) -> None:
        """Close the Art channel and discard its status."""
        try:
            await super().close()
        finally:
            self.connection = self._recv_loop = None
            self._on_status_change = None
            self._status = self._request_id = None

    def _websocket_event(self, event: str, response: dict[str, Any]) -> None:
        super()._websocket_event(event, response)
        if event != D2D_SERVICE_MESSAGE_EVENT or not isinstance(
            data := response.get("data"), str
        ):
            return
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            return
        if not isinstance(payload, dict):
            return
        match payload.get("event"):
            case "art_mode_changed":
                status = payload.get("status")
            case "artmode_status":
                if (
                    self._request_id is None
                    or payload.get("request_id", payload.get("id")) != self._request_id
                ):
                    return
                status = payload.get("value")
            case "go_to_standby":
                self._set_status(None)
                return
            case _:
                return
        if status in ("on", "off"):
            self._set_status(status == "on")
