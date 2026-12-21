"""
SamsungTVWS - Samsung Smart TV WS API wrapper

Copyright (C) 2019 DSR! <xchwarze@gmail.com>

SPDX-License-Identifier: LGPL-3.0
"""

from typing import TYPE_CHECKING

from .art import SamsungTVArt

if TYPE_CHECKING:
    from .async_art_mode import SamsungTVAsyncArtMode

__all__ = ["SamsungTVArt", "SamsungTVAsyncArtMode"]


def __getattr__(name: str) -> object:
    """Load the optional async dependencies only when requested."""
    if name == "SamsungTVAsyncArtMode":
        from .async_art_mode import SamsungTVAsyncArtMode

        return SamsungTVAsyncArtMode
    raise AttributeError(name)
