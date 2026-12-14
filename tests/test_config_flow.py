"""Config, options and subentry flows."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.electricity_cost.const import DOMAIN
from custom_components.electricity_cost.meters import async_energy_by_quarter

pytestmark = pytest.mark.usefixtures("ha_with_recorder")


@pytest.fixture(autouse=True)
def no_setup() -> Any:
    with patch(
        "custom_components.electricity_cost.async_setup_entry", return_value=True
    ) as mock:
        yield mock


async def test_user_flow_seeds_finnish_defaults(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "site_name": "Garaget",
            "area": "fi",
            "grid_import": "sensor.main_power_sensor_energy",
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.title == "Garaget"
    assert entry.data["area"] == "FI"
    kinds = sorted(sub.subentry_type for sub in entry.subentries.values())
    assert kinds.count("vat_rate") == 4
    assert kinds.count("electricity_tax") == 1

    # The same meter cannot be used twice.
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "site_name": "Again",
            "area": "se3",
            "grid_import": "sensor.main_power_sensor_energy",
        },
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_non_finnish_site_has_no_defaults(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"site_name": "Stuga", "area": "se3", "grid_import": "sensor.stuga"},
    )
    assert not result["result"].subentries


async def test_options_flow(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"site_name": "Hemma", "grid_import": "sensor.grid"},
        options={"solar": "sensor.old_solar"},
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "devices": ["sensor.washer_energy"],
            "solar_valuation": "opportunity",
            "entsoe_token": "secret",
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {
        "devices": ["sensor.washer_energy"],
        "solar_valuation": "opportunity",
        "entsoe_token": "secret",
    }


async def test_subentry_add_validate_and_reconfigure(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, data={"site_name": "Hemma", "grid_import": "sensor.grid"}
    )
    entry.add_to_hass(hass)

    async def add(kind: str, data: dict[str, Any]) -> Any:
        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, kind), context={"source": config_entries.SOURCE_USER}
        )
        assert result["type"] is FlowResultType.FORM
        return await hass.config_entries.subentries.async_configure(
            result["flow_id"], data
        )

    contract = {
        "valid_from": "2026-12-15",
        "company": "Supplier B",
        "pricing": "spot",
        "margin": 0.39,
        "monthly_fee": 0,
        "prices_include_vat": True,
    }
    result = await add("supply_contract", contract)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Supplier B (2026-12-15)"

    result = await add("supply_contract", {**contract, "company": "Other"})
    assert result["errors"] == {"valid_from": "duplicate_start"}

    result = await add(
        "grid_tariff",
        {
            "valid_from": "2026-04-01",
            "valid_until": "2026-03-01",
            "company": "Vasa Elnät",
            "transfer": 4.83,
            "monthly_fee": 11.51,
            "prices_include_vat": True,
        },
    )
    assert result["errors"] == {"valid_until": "until_before_from"}

    for kind, data, title in (
        (
            "grid_tariff",
            {
                "valid_from": "2026-04-01",
                "company": "Vasa Elnät",
                "product": "Allmän el",
                "transfer": 4.83,
                "monthly_fee": 11.51,
                "prices_include_vat": True,
            },
            "Vasa Elnät Allmän el (2026-04-01)",
        ),
        (
            "electricity_tax",
            {"valid_from": "2026-01-01", "tax": 2.253, "prices_include_vat": False},
            "2.253 c/kWh (2026-01-01)",
        ),
        (
            "vat_rate",
            {"valid_from": "2024-09-01", "vat_percent": 25.5},
            "25.5 % (2024-09-01)",
        ),
        (
            "investment",
            {
                "valid_from": "2027-06-01",
                "name": "Batteri",
                "amount": 4000,
                "category": "battery",
            },
            "Batteri 4000 € (2027-06-01)",
        ),
        (
            "sale_contract",
            {
                "valid_from": "2027-06-01",
                "company": "Buyer",
                "pricing": "spot",
                "prices_include_vat": False,
            },
            "Buyer (2027-06-01)",
        ),
    ):
        result = await add(kind, data)
        assert result["type"] is FlowResultType.CREATE_ENTRY, kind
        assert result["title"] == title

    subentry = next(
        sub
        for sub in entry.subentries.values()
        if sub.subentry_type == "supply_contract"
    )
    result = await entry.start_subentry_reconfigure_flow(hass, subentry.subentry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {**contract, "margin": 0.5}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.subentries[subentry.subentry_id].data["margin"] == 0.5

    result = await entry.start_subentry_reconfigure_flow(hass, subentry.subentry_id)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {**contract, "valid_until": "2026-12-01"}
    )
    assert result["errors"] == {"valid_until": "until_before_from"}


async def test_energy_from_statistics(hass: HomeAssistant) -> None:
    """Hourly statistics are split over the four quarters."""
    start = datetime(2026, 12, 1, 10, tzinfo=UTC)
    metadata = StatisticMetaData(
        mean_type=StatisticMeanType.NONE,
        has_sum=True,
        name="Grid",
        source="recorder",
        statistic_id="sensor.grid",
        unit_class="energy",
        unit_of_measurement="Wh",
    )
    async_import_statistics(
        hass,
        metadata,
        [
            StatisticData(start=start, state=0, sum=0),
            StatisticData(start=start.replace(hour=11), state=2000, sum=2000),
            StatisticData(start=start.replace(hour=12), state=6000, sum=6000),
        ],
    )
    await async_wait_recording_done(hass)
    result = await async_energy_by_quarter(
        hass, ["sensor.grid", ""], start, start.replace(hour=13)
    )
    quarters = result["sensor.grid"]
    # Change in kWh: 2 kWh in hour 11, 4 kWh in hour 12.
    assert quarters[start.replace(hour=11, minute=15)] == pytest.approx(0.5)
    assert quarters[start.replace(hour=12, minute=45)] == pytest.approx(1.0)
    assert await async_energy_by_quarter(hass, [], start, start) == {}
