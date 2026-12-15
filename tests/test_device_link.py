"""Device costs appear on the device of the metered entity."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.electricity_cost.const import DOMAIN

from .conftest import NOW

pytestmark = pytest.mark.usefixtures("ha_with_recorder")


async def test_cost_sensor_on_source_device(
    hass: HomeAssistant, freezer: Any, fake_prices: Any, fake_meters: Any
) -> None:
    await hass.config.async_set_time_zone("Europe/Helsinki")
    freezer.move_to(NOW)
    plug_entry = MockConfigEntry(domain="zha")
    plug_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=plug_entry.entry_id,
        identifiers={("zha", "washer")},
        name="Washer plug",
    )
    dr.async_get(hass).async_update_device(device.id, name_by_user="Tvättmaskin")
    er.async_get(hass).async_get_or_create(
        "sensor",
        "zha",
        "washer_energy",
        suggested_object_id="washer_energy",
        device_id=device.id,
        config_entry=plug_entry,
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"site_name": "Hemma", "grid_import": fake_meters.grid},
        options={"devices": ["sensor.washer_energy"]},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_device_cost_today_sensor_washer_energy"
    )
    assert registry.async_get(entity_id).device_id == device.id
    assert entity_id == "sensor.tvattmaskin_electricity_cost_today"
    state = hass.states.get(entity_id)
    assert state.name == "Tvättmaskin Electricity cost today"
    # Today's intervals were priced with the washer: it has a cost.
    assert float(state.state) > 0

    # Removing the device from the site prices the history again.
    hass.config_entries.async_update_entry(entry, options={"devices": []})
    await hass.async_block_till_done(wait_background_tasks=True)
    summary = await hass.services.async_call(
        DOMAIN,
        "get_summary",
        {"config_entry_id": entry.entry_id, "start": "2026-12-14"},
        blocking=True,
        return_response=True,
    )
    assert summary["total"]["devices_cost"] == {}
    assert summary["total"]["imported_kwh"] > 0
