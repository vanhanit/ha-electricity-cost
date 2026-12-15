"""The Lovelace card that ships with the integration."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.lovelace.const import LOVELACE_DATA, MODE_STORAGE
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from ..const import DOMAIN

_LOGGER = logging.getLogger(__name__)

CARD_FILE = "electricity-sunburst-card.js"
CARD_URL = f"/{DOMAIN}/{CARD_FILE}"
_REGISTERED = f"{DOMAIN}_card_registered"


async def async_register_card(hass: HomeAssistant) -> None:
    """Serve the card and make every dashboard load it, once per start.

    The card is added to the page itself, so every dashboard and the
    companion app load it at start whatever the resource mode. Where
    resources are kept in storage it is also kept as a dashboard resource
    with the same URL: dashboards read their resources each time they open,
    so an open browser picks an update up without a full reload. The
    browser loads a module URL once, so the two never run the card twice.
    """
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
    url = f"{CARD_URL}?v={integration.version}"
    add_extra_js_url(hass, url)
    await _async_set_resource(hass, url)


async def async_unregister_card(hass: HomeAssistant) -> None:
    """Remove the dashboard resource when the last site is removed."""
    if (resources := await _async_resources(hass)) is None:
        return
    for item in list(resources.async_items()):
        if _is_card(item):
            await resources.async_delete_item(item["id"])


def _is_card(item: dict[str, Any]) -> bool:
    return str(item.get("url", "")).split("?")[0] == CARD_URL


async def _async_resources(hass: HomeAssistant) -> Any:
    """Return the stored dashboard resources, or None in YAML mode."""
    data = hass.data.get(LOVELACE_DATA)
    if data is None or data.resource_mode != MODE_STORAGE:
        return None
    resources: Any = data.resources
    if not getattr(resources, "loaded", True):
        await resources.async_load()
        resources.loaded = True
    return resources


async def _async_set_resource(hass: HomeAssistant, url: str) -> bool:
    """Add or update the card's resource; False if resources are not stored."""
    try:
        if (resources := await _async_resources(hass)) is None:
            return False
        found = [item for item in resources.async_items() if _is_card(item)]
        if not found:
            await resources.async_create_item({"res_type": "module", "url": url})
            return True
        first, *extra = found
        if first["url"] != url:
            await resources.async_update_item(first["id"], {"url": url})
        for item in extra:
            await resources.async_delete_item(item["id"])
    except Exception:  # the card must never stop the setup
        _LOGGER.warning("Could not add the card as a dashboard resource", exc_info=True)
        return False
    return True
