"""The dashboard card is served and loaded by every dashboard."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
import pytest

from custom_components.electricity_cost.frontend import (
    CARD_URL,
    async_register_card,
    async_unregister_card,
)


class FakeResources:
    """Just enough of the stored resource collection."""

    def __init__(self, items: list[dict[str, Any]]) -> None:
        self.items = items
        self.loaded = False

    async def async_load(self) -> None:
        self.loaded = True

    def async_items(self) -> list[dict[str, Any]]:
        return self.items

    async def async_create_item(self, data: dict[str, Any]) -> None:
        self.items.append({"id": str(len(self.items) + 1), **data})

    async def async_update_item(self, item_id: str, data: dict[str, Any]) -> None:
        next(i for i in self.items if i["id"] == item_id).update(data)

    async def async_delete_item(self, item_id: str) -> None:
        self.items = [i for i in self.items if i["id"] != item_id]


@pytest.fixture
def frontend(hass: HomeAssistant) -> MagicMock:
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    hass.config.components.add("frontend")
    urls = MagicMock()
    hass.data[DATA_EXTRA_MODULE_URL] = urls
    return urls


def _lovelace(hass: HomeAssistant, resources: Any, mode: str = "storage") -> None:
    hass.data[LOVELACE_DATA] = SimpleNamespace(resource_mode=mode, resources=resources)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_card_added_as_resource_once(
    hass: HomeAssistant, frontend: MagicMock
) -> None:
    resources = FakeResources([{"id": "1", "res_type": "module", "url": "/other.js"}])
    _lovelace(hass, resources)

    await async_register_card(hass)
    await async_register_card(hass)

    hass.http.async_register_static_paths.assert_awaited_once()
    config = hass.http.async_register_static_paths.await_args.args[0][0]
    assert config.url_path == CARD_URL
    assert config.path.endswith("electricity-sunburst-card.js")
    ours = [i for i in resources.items if i["url"].startswith(CARD_URL)]
    assert len(ours) == 1
    assert ours[0]["url"].startswith(f"{CARD_URL}?v=")
    assert ours[0]["res_type"] == "module"
    # The page loads the same URL, so the browser runs the module once.
    frontend.add.assert_called_once_with(ours[0]["url"])


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_old_version_updated_and_duplicates_removed(
    hass: HomeAssistant, frontend: MagicMock
) -> None:
    resources = FakeResources(
        [
            {"id": "1", "res_type": "module", "url": f"{CARD_URL}?v=0.1.0"},
            {"id": "2", "res_type": "module", "url": f"{CARD_URL}?v=0.2.0"},
        ]
    )
    _lovelace(hass, resources)

    await async_register_card(hass)

    assert len(resources.items) == 1
    assert resources.items[0]["id"] == "1"
    assert resources.items[0]["url"] != f"{CARD_URL}?v=0.1.0"

    await async_unregister_card(hass)
    assert resources.items == []


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_yaml_resources_still_load_from_the_page(
    hass: HomeAssistant, frontend: MagicMock
) -> None:
    _lovelace(hass, None, mode="yaml")

    await async_register_card(hass)

    frontend.add.assert_called_once()
    assert frontend.add.call_args.args[0].startswith(f"{CARD_URL}?v=")


async def test_no_card_without_frontend(hass: HomeAssistant) -> None:
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    await async_register_card(hass)
    hass.http.async_register_static_paths.assert_not_awaited()
