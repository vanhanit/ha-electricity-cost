"""The Lovelace card that ships with the integration."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from ..const import DOMAIN

CARD_FILE = "electricity-sunburst-card.js"
CARD_URL = f"/{DOMAIN}/{CARD_FILE}"
_REGISTERED = f"{DOMAIN}_card_registered"


async def async_register_card(hass: HomeAssistant) -> None:
    """Serve the card and load it on every dashboard, once per start."""
    if (
        hass.data.get(_REGISTERED)
        or hass.http is None
        or "frontend" not in hass.config.components
    ):
        return
    hass.data[_REGISTERED] = True
    path = Path(__file__).parent / CARD_FILE
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(path), cache_headers=False)]
    )
    integration = await async_get_integration(hass, DOMAIN)
    # The version busts the browser cache after an update.
    add_extra_js_url(hass, f"{CARD_URL}?v={integration.version}")
