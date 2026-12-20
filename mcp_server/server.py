#!/usr/bin/env python3
"""MCP server for controlling a Samsung TV via samsungtvws.

Environment variables:
  TV_HOST            TV address (default 192.168.5.40)
  TV_WS_PORT         WebSocket port (default 8002)
  TV_REST_PORT       REST port (default 8001)
  TV_MAC             TV MAC address for Wake-on-LAN
  TV_WOL_BROADCAST   Wake-on-LAN broadcast address (default 255.255.255.255)
  TV_WOL_PORT        Wake-on-LAN UDP port (default 9)
  TV_TIMEOUT         Network operation timeout in seconds (default 15)
  TV_TOKEN           Pairing token (takes priority over TV_TOKEN_FILE)
  TV_TOKEN_FILE      Token file; if no token is given, the library performs
                     pairing (Allow button on the TV) and saves the token here
  MCP_TRANSPORT      stdio | streamable-http (default streamable-http)
  MCP_HOST           Listen address (default 0.0.0.0)
  MCP_PORT           Listen port (default 8808)
"""

import os
import threading
from typing import Any, Callable, TypeVar

import wakeonlan
from mcp.server.fastmcp import FastMCP
from websocket import WebSocketTimeoutException

from samsungtvws import SamsungTVWS

TV_HOST = os.environ.get("TV_HOST", "192.168.5.40")
TV_WS_PORT = int(os.environ.get("TV_WS_PORT", "8002"))
TV_REST_PORT = int(os.environ.get("TV_REST_PORT", "8001"))
TV_MAC = os.environ.get("TV_MAC") or None
TV_WOL_BROADCAST = os.environ.get("TV_WOL_BROADCAST", "255.255.255.255")
TV_WOL_PORT = int(os.environ.get("TV_WOL_PORT", "9"))
TV_TIMEOUT = float(os.environ.get("TV_TIMEOUT", "15"))
TV_TOKEN = os.environ.get("TV_TOKEN") or None
TV_TOKEN_FILE = os.environ.get("TV_TOKEN_FILE") or None
MCP_TRANSPORT = os.environ.get("MCP_TRANSPORT", "streamable-http")
MCP_HOST = os.environ.get("MCP_HOST", "0.0.0.0")
MCP_PORT = int(os.environ.get("MCP_PORT", "8808"))

_rest = SamsungTVWS(TV_HOST, port=TV_REST_PORT, timeout=TV_TIMEOUT)

# RLock protects both client creation/reset and the entire operation:
# FastMCP may call synchronous tools from different threads.
_ws_lock = threading.RLock()
_ws: SamsungTVWS | None = None

T = TypeVar("T")


def _create_ws() -> SamsungTVWS:
    kwargs: dict[str, Any] = {"timeout": TV_TIMEOUT}
    if TV_TOKEN:
        kwargs["token"] = TV_TOKEN
    elif TV_TOKEN_FILE:
        kwargs["token_file"] = TV_TOKEN_FILE
    return SamsungTVWS(TV_HOST, port=TV_WS_PORT, **kwargs)


def _ws_client_locked() -> SamsungTVWS:
    """Lazily create the WS client; must be called under _ws_lock."""
    global _ws
    if _ws is None:
        _ws = _create_ws()
    return _ws


def _reset_ws_locked() -> None:
    """Close and reset the WS client; must be called under _ws_lock."""
    global _ws
    if _ws is not None:
        try:
            _ws.close()
        except Exception:  # noqa: BLE001
            pass
        _ws = None


def _reset_ws() -> None:
    with _ws_lock:
        _reset_ws_locked()


def _with_ws(
    action: Callable[..., T], *args: Any, retry: bool = True
) -> T:
    """Run an action against the WS client, reconnecting once on failure.

    Timeouts are not retried: otherwise an app-list request the TV does not
    answer would be repeated and keep a connection alive in the background.
    """
    attempts = 2 if retry else 1
    with _ws_lock:
        for attempt in range(attempts):
            client = _ws_client_locked()
            try:
                return action(client, *args)
            except (TimeoutError, WebSocketTimeoutException) as exc:
                _reset_ws_locked()
                raise TimeoutError(
                    f"TV did not respond within {TV_TIMEOUT:g} s"
                ) from exc
            except Exception:
                _reset_ws_locked()
                if attempt + 1 >= attempts:
                    raise
    raise AssertionError("unreachable")


mcp = FastMCP("samsung-tv")
mcp.settings.host = MCP_HOST
mcp.settings.port = MCP_PORT


@mcp.tool()
def wake_tv() -> str:
    """Power on the TV via Wake-on-LAN (requires TV_MAC)."""
    if not TV_MAC:
        raise ValueError("TV_MAC is not set: specify the TV MAC address in the environment")
    wakeonlan.wake(
        TV_MAC,
        host=TV_WOL_BROADCAST,
        port=TV_WOL_PORT,
    )
    return (
        f"WOL packet sent to {TV_MAC} "
        f"via {TV_WOL_BROADCAST}:{TV_WOL_PORT}"
    )


@mcp.tool()
def device_info() -> dict:
    """TV information via the REST API: model, power state, IP, software version."""
    return _rest.rest_device_info()


@mcp.tool()
def send_key(key: str, times: int = 1) -> str:
    """Send a remote control key.

    Examples: KEY_VOLUMEUP, KEY_VOLUMEDOWN, KEY_MUTE, KEY_POWER, KEY_HOME,
    KEY_MENU, KEY_SOURCE, KEY_UP, KEY_DOWN, KEY_LEFT, KEY_RIGHT, KEY_ENTER,
    KEY_RETURN, KEY_CHUP, KEY_CHDOWN, KEY_0..KEY_9.
    """
    _with_ws(lambda c: c.send_key(key, times=times))
    return f"sent {key} x{times}"


@mcp.tool()
def hold_key(key: str, seconds: float = 2.0) -> str:
    """Hold a key for the given number of seconds (proper Press/Release pair)."""
    _with_ws(lambda c: c.hold_key(key, seconds))
    return f"held {key} for {seconds}s"


@mcp.tool()
def app_list() -> list:
    """List installed TV applications (may be empty on some models)."""
    try:
        apps = _with_ws(lambda c: c.app_list()) or []
    except TimeoutError as exc:
        raise TimeoutError(
            "TV did not respond to the application list request "
            f"(ED.installed_app) within {TV_TIMEOUT:g} s; "
            "this model may not support it"
        ) from exc
    return [
        {"app_id": a.get("appId") or a.get("app_id"), "name": a.get("name")}
        for a in apps
        if isinstance(a, dict)
    ]


@mcp.tool()
def launch_app(app_id: str) -> dict:
    """Launch an application by ID (from app_list or APPLICATIONS.md)."""
    return _rest.rest_app_run(app_id)


@mcp.tool()
def close_app(app_id: str) -> dict:
    """Close an application by ID."""
    return _rest.rest_app_close(app_id)


def main() -> None:
    if MCP_TRANSPORT == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
