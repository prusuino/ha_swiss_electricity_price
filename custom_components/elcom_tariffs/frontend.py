"""Serving of the bundled price curve card.

The frontend/ directory of this integration is served under a static URL.
Adding the file as a dashboard resource is left to the user: an integration
must not write into the dashboard configuration. The README documents the
one-time registration.

The file is served with "Cache-Control: no-cache" (see static_files.py), so
an updated file arrives on its own, without a version on the URL.
"""
from __future__ import annotations

from pathlib import Path

from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .static_files import async_serve_files

FILES_URL_BASE = f"/{DOMAIN}_files"
CARD_FILENAME = "swiss-electricity-price-card.js"
CARD_URL = f"{FILES_URL_BASE}/{CARD_FILENAME}"


async def async_serve_card(hass: HomeAssistant) -> None:
    """Make the card reachable over HTTP; called once per Home Assistant run."""
    await async_serve_files(hass, FILES_URL_BASE, Path(__file__).parent / "frontend", files=[CARD_FILENAME])
