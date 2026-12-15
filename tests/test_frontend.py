"""The dashboard card is served and loaded once."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
from homeassistant.core import HomeAssistant

from custom_components.electricity_cost.frontend import CARD_URL, async_register_card


async def test_card_registered_once(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    hass.config.components.add("frontend")
    urls = MagicMock()
    hass.data[DATA_EXTRA_MODULE_URL] = urls

    await async_register_card(hass)
    await async_register_card(hass)

    hass.http.async_register_static_paths.assert_awaited_once()
    config = hass.http.async_register_static_paths.await_args.args[0][0]
    assert config.url_path == CARD_URL
    assert config.path.endswith("electricity-sunburst-card.js")
    urls.add.assert_called_once()
    assert urls.add.call_args.args[0].startswith(f"{CARD_URL}?v=")


async def test_no_card_without_frontend(hass: HomeAssistant) -> None:
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    await async_register_card(hass)
    hass.http.async_register_static_paths.assert_not_awaited()
