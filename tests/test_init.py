"""Set up a site end to end with fake prices and meters."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState, ConfigSubentryData
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
)
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.electricity_cost import changed_from
from custom_components.electricity_cost.config_flow import default_subentries
from custom_components.electricity_cost.const import DOMAIN, SUBENTRY_GRID
from custom_components.electricity_cost.domain.intervals import INTERVAL
from custom_components.electricity_cost.providers.base import PricePoint

from .conftest import NOW, FakeMeters, FakeProvider

pytestmark = pytest.mark.usefixtures("ha_with_recorder")

GRID = ConfigSubentryData(
    subentry_type=SUBENTRY_GRID,
    title="Vasa Elnät",
    unique_id=None,
    data={
        "valid_from": "2026-04-01",
        "company": "Vasa Elnät",
        "transfer": 4.83,
        "monthly_fee": 11.51,
        "prices_include_vat": True,
    },
)


@pytest.fixture
async def site(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_prices: FakeProvider,
    fake_meters: FakeMeters,
) -> MockConfigEntry:
    await hass.config.async_set_time_zone("Europe/Helsinki")
    freezer.move_to(NOW)
    hass.states.async_set("sensor.washer_energy", "1", {"friendly_name": "Tvättmaskin"})
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Hemma",
        data={
            "site_name": "Hemma",
            "area": "FI",
            "grid_import": fake_meters.grid,
            "history_start": "2026-12-14",
        },
        options={"devices": [fake_meters.device]},
        subentries_data=[*default_subentries(), GRID],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def state(hass: HomeAssistant, unique_suffix: str, entry: MockConfigEntry) -> Any:
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_{unique_suffix}"
    )
    assert entity_id, unique_suffix
    return hass.states.get(entity_id)


async def test_setup_prices_today(hass: HomeAssistant, site: MockConfigEntry) -> None:
    assert site.state is ConfigEntryState.LOADED
    # Helsinki day started 22:00 UTC. At 12:03 the interval 11:45-12:00 is
    # not settled yet (statistics lag), so 11:30 is the last one priced.
    last = state(hass, "last_interval", site)
    assert last.state == "2026-12-14T11:30:00+00:00"
    spot = state(hass, "spot_price", site)
    assert float(spot.state) == 0.1
    assert spot.attributes["tomorrow_valid"] is True
    assert len(spot.attributes["raw_today"]) == 96
    buy = state(hass, "buy_price", site)
    expected = (0.1 + 0.02253) * 1.255 + 0.0483
    assert float(buy.state) == pytest.approx(expected, abs=1e-5)
    assert buy.attributes["grid_operator"] == "Vasa Elnät"
    cost = state(hass, "cost_today", site)
    intervals = 4 * 14 - 1  # 22:00-11:45 UTC
    assert cost.attributes["imported_kwh"] == pytest.approx(0.25 * intervals)
    assert float(cost.state) > 0
    assert state(hass, "payback", site).state == "unknown"

    washer = state(hass, "device_cost_today_sensor_washer_energy", site)
    assert washer.name == "Electricity Hemma Tvättmaskin cost today"
    # The washer used a fifth of the energy, so a fifth of the energy cost.
    energy_cost = sum(
        cost.attributes[k]
        for k in ("spot_cost", "margin_cost", "transfer_cost", "tax_cost")
    )
    assert float(washer.state) == pytest.approx(energy_cost / 5, abs=0.01)


async def test_summary_and_prices_actions(
    hass: HomeAssistant, site: MockConfigEntry
) -> None:
    result = await hass.services.async_call(
        DOMAIN,
        "get_summary",
        {"config_entry_id": site.entry_id, "start": "2026-12-14", "period": "hour"},
        blocking=True,
        return_response=True,
    )
    assert result["site"] == "Hemma"
    assert len(result["rows"]) == 14
    assert result["total"]["imported_kwh"] == pytest.approx(13.75)
    total = result["total"]
    assert total["market_spot_price"] is not None
    assert total["average_spot_price"] is not None
    # One day: the day-weighted average is the plain one.
    assert total["market_spot_price_day_weighted"] == pytest.approx(
        total["market_spot_price"], abs=1e-4
    )
    assert all("market_spot_price_day_weighted" in row for row in result["rows"])
    assert set(total["devices_spot"]) == set(total["devices_cost"])
    for spot in total["devices_spot"].values():
        assert set(spot) == {
            "kwh",
            "average_spot_price",
            "market_spot_price_day_weighted",
        }
    assert "untracked_spot" in total

    month = await hass.services.async_call(
        DOMAIN,
        "get_summary",
        {"config_entry_id": site.entry_id, "start": "2026-01-01", "period": "month"},
        blocking=True,
        return_response=True,
    )
    assert [row["start"] for row in month["rows"]] == ["2026-12-01"]

    prices = await hass.services.async_call(
        DOMAIN,
        "get_prices",
        {"config_entry_id": site.entry_id, "start": "2026-12-14", "end": "2026-12-15"},
        blocking=True,
        return_response=True,
    )
    assert len(prices["prices"]) == 96

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "get_summary",
            {
                "config_entry_id": site.entry_id,
                "start": "2026-01-01",
                "period": "quarter",
            },
            blocking=True,
            return_response=True,
        )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "get_prices",
            {"config_entry_id": "nope", "start": "2026-12-14"},
            blocking=True,
            return_response=True,
        )


async def test_time_passes_and_new_contract_recalculates(
    hass: HomeAssistant, site: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    freezer.tick(timedelta(hours=1))
    await site.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, "last_interval", site).state == "2026-12-14T12:30:00+00:00"
    before = float(state(hass, "cost_today", site).state)

    supply = ConfigSubentryData(
        subentry_type="supply_contract",
        title="Supplier",
        unique_id=None,
        data={
            "valid_from": "2026-12-14",
            "company": "Supplier",
            "pricing": "spot",
            "margin": 1.255,
            "prices_include_vat": True,
        },
    )
    from homeassistant.config_entries import ConfigSubentry

    hass.config_entries.async_add_subentry(site, ConfigSubentry(**supply))
    await hass.async_block_till_done()
    # The sensors keep the old totals while history is priced again.
    assert float(state(hass, "cost_today", site).state) > 0
    await hass.async_block_till_done(wait_background_tasks=True)
    # The new margin reached every interval of the day, not only new ones.
    after = float(state(hass, "cost_today", site).state)
    assert after == pytest.approx(before + 0.01255 * 0.25 * 59, abs=2e-4)
    assert state(hass, "buy_price", site).attributes["supplier"] == "Supplier"


async def test_recalculate_action(hass: HomeAssistant, site: MockConfigEntry) -> None:
    result = await hass.services.async_call(
        DOMAIN,
        "recalculate",
        {"config_entry_id": site.entry_id, "start": "2026-12-14"},
        blocking=True,
        return_response=True,
    )
    assert result == {"intervals": 55}
    await async_wait_recording_done(hass)


async def test_unload_and_remove(hass: HomeAssistant, site: MockConfigEntry) -> None:
    path = hass.config.path(DOMAIN, f"{site.entry_id}.db")
    assert await hass.config_entries.async_unload(site.entry_id)
    assert site.state is ConfigEntryState.NOT_LOADED
    assert DOMAIN in hass.data
    assert not hass.data[DOMAIN].managers
    await hass.config_entries.async_remove(site.entry_id)
    import os

    assert not await hass.async_add_executor_job(os.path.exists, path)


def test_changed_from() -> None:
    old = {"a": ("vat_rate", {"valid_from": "2024-01-01", "vat_percent": 24})}
    new = {
        "a": ("vat_rate", {"valid_from": "2024-01-01", "vat_percent": 24}),
        "b": ("grid_tariff", {"valid_from": "2026-04-01"}),
    }
    assert changed_from(old, new) == date(2026, 4, 1)
    assert changed_from(new, new) is None
    changed = {"a": ("vat_rate", {"valid_from": "2024-02-01", "vat_percent": 24})}
    assert changed_from(old, changed) == date(2024, 1, 1)


async def test_diagnostics(hass: HomeAssistant, site: MockConfigEntry) -> None:
    from custom_components.electricity_cost.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    hass.config_entries.async_update_entry(site, options={"entsoe_token": "secret"})
    await hass.async_block_till_done()
    result = await async_get_config_entry_diagnostics(hass, site)
    assert result["options"]["entsoe_token"] == "**REDACTED**"
    assert result["ledger"]["last_interval"].startswith("2026-12-14")
    assert result["prices"]["area"] == "FI"


async def test_backfill_prices_history(
    hass: HomeAssistant, site: MockConfigEntry
) -> None:
    """Elering fills old days and the ledger is priced from the start."""
    old = FakeProvider()
    old.name = "Elering"
    with patch(
        "custom_components.electricity_cost.backfill.EleringProvider",
        return_value=old,
    ):
        result = await hass.services.async_call(
            DOMAIN,
            "backfill_prices",
            {"config_entry_id": site.entry_id, "start": "2026-12-12"},
            blocking=True,
            return_response=True,
        )
    assert result["source"] == "Elering"
    assert result["changed"] == 2 * 96
    assert result["recalculated"] is True
    assert result["missing_days"] == []
    # Only the missing days were asked for.
    assert len(old.calls) == 1
    summary = await hass.services.async_call(
        DOMAIN,
        "get_summary",
        {"config_entry_id": site.entry_id, "start": "2026-12-12", "period": "day"},
        blocking=True,
        return_response=True,
    )
    # History start is 14 Dec, so older days are not priced.
    assert [row["start"] for row in summary["rows"]] == ["2026-12-14"]


async def test_auto_backfill_at_setup(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_prices: FakeProvider,
    fake_meters: FakeMeters,
) -> None:
    await hass.config.async_set_time_zone("Europe/Helsinki")
    freezer.move_to(NOW)
    old = FakeProvider()
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "site_name": "Garaget",
            "area": "FI",
            "grid_import": fake_meters.grid,
            "history_start": "2026-12-10",
        },
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.electricity_cost.backfill.EleringProvider",
        return_value=old,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert old.calls
    summary = await hass.services.async_call(
        DOMAIN,
        "get_summary",
        {"config_entry_id": entry.entry_id, "start": "2026-12-10", "period": "day"},
        blocking=True,
        return_response=True,
    )
    assert [row["start"] for row in summary["rows"]] == [
        "2026-12-10",
        "2026-12-11",
        "2026-12-12",
        "2026-12-13",
        "2026-12-14",
    ]
    assert summary["rows"][0]["intervals"] == 96


async def test_no_history_source_outside_elering(
    hass: HomeAssistant, site: MockConfigEntry
) -> None:
    site.runtime_data.prices.area = "SE3"
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "backfill_prices",
            {"config_entry_id": site.entry_id, "start": "2026-12-01"},
            blocking=True,
            return_response=True,
        )
    site.runtime_data.prices.area = "FI"


async def test_cents_sensor_is_nordpool_compatible(
    hass: HomeAssistant, site: MockConfigEntry
) -> None:
    cents = state(hass, "buy_price_cents", site)
    buy = state(hass, "buy_price", site)
    assert cents.attributes["unit_of_measurement"] == "c/kWh"
    assert float(cents.state) == pytest.approx(float(buy.state) * 100, abs=1e-3)
    attrs = cents.attributes
    assert attrs["price_in_cents"] is True
    assert attrs["current_price"] == pytest.approx(float(cents.state), abs=1e-3)
    assert len(attrs["today"]) == 96
    assert attrs["tomorrow_valid"] is True
    first = attrs["raw_today"][0]
    # Datetimes, as the custom Nord Pool integration has them.
    assert first["start"].isoformat() == "2026-12-14T00:00:00+02:00"
    assert first["value"] == pytest.approx(attrs["today"][0])
    today = attrs["today"]
    assert attrs["min"] == min(today)
    assert attrs["max"] == max(today)
    assert attrs["average"] == pytest.approx(sum(today) / len(today), abs=1e-3)
    for key in ("mean", "peak", "off_peak_1", "off_peak_2"):
        assert attrs["min"] <= attrs[key] <= attrs["max"]
    assert attrs["low_price"] is (attrs["current_price"] < attrs["average"])
    assert attrs["additional_costs_current_hour"] == pytest.approx(
        float(buy.state) - 0.1 * 1.255, abs=1e-5
    )
    # The EUR sensors get the same day statistics.
    assert buy.attributes["average"] == pytest.approx(attrs["average"] / 100, abs=1e-5)


async def test_day_detail_and_selected_day(
    hass: HomeAssistant, site: MockConfigEntry
) -> None:
    detail = state(hass, "day_detail", site)
    intervals = 4 * 14 - 1
    assert detail.attributes["day"] == "2026-12-14"
    assert len(detail.attributes["quarters"]) == intervals
    assert detail.attributes["devices"] == {
        "Tvättmaskin": pytest.approx(
            float(state(hass, "device_cost_today_sensor_washer_energy", site).state),
            abs=1e-3,
        )
    }
    today = state(hass, "cost_today", site)
    assert float(detail.state) == pytest.approx(float(today.state), abs=1e-3)

    registry = er.async_get(hass)
    picker = registry.async_get_entity_id(
        "date", DOMAIN, f"{site.entry_id}_selected_day"
    )
    assert picker
    assert hass.states.get(picker).state == "2026-12-14"

    await hass.services.async_call(
        "date",
        "set_value",
        {"entity_id": picker, "date": "2026-12-13"},
        blocking=True,
    )
    detail = state(hass, "day_detail", site)
    assert hass.states.get(picker).state == "2026-12-13"
    assert detail.attributes["day"] == "2026-12-13"
    assert detail.attributes["quarters"] == []
    assert float(detail.state) == 0

    await hass.services.async_call(
        "date",
        "set_value",
        {"entity_id": picker, "date": "2026-12-14"},
        blocking=True,
    )
    assert state(hass, "day_detail", site).attributes["day"] == "2026-12-14"


async def test_recalculation_keeps_totals_and_follows_history_start(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_prices: FakeProvider,
    fake_meters: FakeMeters,
) -> None:
    """Sensors never fall to zero while history is priced again."""
    await hass.config.async_set_time_zone("Europe/Helsinki")
    freezer.move_to(NOW)
    data = {
        "site_name": "Garaget",
        "area": "FI",
        "grid_import": fake_meters.grid,
        "history_start": "2026-12-10",
    }
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    entry.add_to_hass(hass)
    with patch(
        "custom_components.electricity_cost.backfill.EleringProvider",
        return_value=FakeProvider(),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    await entry.runtime_data.async_refresh()
    month = float(state(hass, "cost_month", entry).state)
    assert month > 0

    # A later history start: everything is priced again from scratch.
    seen: list[float] = []
    original = entry.runtime_data.ledger.db.replace_range.__func__  # type: ignore[attr-defined]

    def watch(db: Any, *args: Any) -> int:
        seen.append(db.summary(None, None).imported_kwh)
        return original(db, *args)

    with patch.object(type(entry.runtime_data.ledger.db), "replace_range", watch):
        hass.config_entries.async_update_entry(
            entry, data={**data, "history_start": "2026-12-12"}
        )
        await hass.async_block_till_done()
        # Reloaded, recalculation still running: the old totals are shown.
        assert float(state(hass, "cost_month", entry).state) == pytest.approx(month)
        await hass.async_block_till_done(wait_background_tasks=True)
    await entry.runtime_data.async_refresh()
    # The ledger was never empty while it was priced again.
    assert seen
    assert all(kwh > 0 for kwh in seen)
    summary = await hass.services.async_call(
        DOMAIN,
        "get_summary",
        {"config_entry_id": entry.entry_id, "start": "2026-12-10", "period": "day"},
        blocking=True,
        return_response=True,
    )
    assert [row["start"] for row in summary["rows"]] == [
        "2026-12-12",
        "2026-12-13",
        "2026-12-14",
    ]
    assert float(state(hass, "cost_month", entry).state) < month
    assert not hass.data[DOMAIN].pending_recalc


async def test_weeks_without_meter_data_are_stepped_over(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    fake_prices: FakeProvider,
    fake_meters: FakeMeters,
) -> None:
    """The meter's readings start weeks after the history start."""
    await hass.config.async_set_time_zone("Europe/Helsinki")
    freezer.move_to(NOW)
    first_reading = NOW.replace(day=10, hour=0, minute=0)

    async def late_meter(
        hass: HomeAssistant, entity_ids: Any, start: Any, end: Any
    ) -> dict[str, dict[Any, float]]:
        readings = await fake_meters(hass, entity_ids, start, end)
        return {
            entity_id: {m: v for m, v in quarters.items() if m >= first_reading}
            for entity_id, quarters in readings.items()
        }

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "site_name": "Garaget",
            "area": "FI",
            "grid_import": fake_meters.grid,
            "history_start": "2026-11-01",
        },
    )
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.electricity_cost.site_ledger.async_energy_by_quarter",
            new=late_meter,
        ),
        patch(
            "custom_components.electricity_cost.backfill.EleringProvider",
            return_value=FakeProvider(),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        # An empty ledger is priced again a week at a time, as after a reload.
        ledger = entry.runtime_data.ledger
        await hass.async_add_executor_job(ledger.db.delete_from, NOW.replace(day=1))
        ledger._scanned_until = None  # a fresh start
        await asyncio.wait_for(ledger.async_catch_up(), timeout=10)
    await entry.runtime_data.async_refresh()
    assert state(hass, "last_interval", entry).state == "2026-12-14T11:30:00+00:00"
    summary = await hass.services.async_call(
        DOMAIN,
        "get_summary",
        {"config_entry_id": entry.entry_id, "start": "2026-11-01", "period": "month"},
        blocking=True,
        return_response=True,
    )
    assert [row["start"] for row in summary["rows"]] == ["2026-12-01"]


async def test_recent_intervals_are_checked_again(
    hass: HomeAssistant, site: MockConfigEntry, fake_meters: FakeMeters
) -> None:
    """Late hourly statistics correct the last two hours, not older ones."""
    before = state(hass, "cost_today", site).attributes["imported_kwh"]

    async def corrected(
        hass: HomeAssistant, entity_ids: Any, start: Any, end: Any
    ) -> dict[str, dict[Any, float]]:
        readings = await fake_meters(hass, entity_ids, start, end)
        return {
            entity_id: {m: v * 2 for m, v in quarters.items()}
            for entity_id, quarters in readings.items()
        }

    with patch(
        "custom_components.electricity_cost.site_ledger.async_energy_by_quarter",
        new=corrected,
    ):
        await site.runtime_data.async_refresh()
        await hass.async_block_till_done()
    after = state(hass, "cost_today", site).attributes["imported_kwh"]
    # The last two hours (8 quarters, 11:30 included) doubled, 0.25 kWh more each.
    assert after == pytest.approx(before + 8 * 0.25)


async def test_price_forecast_continues_after_published_prices(
    hass: HomeAssistant, site: MockConfigEntry, fake_forecaster: Any
) -> None:
    await hass.async_block_till_done()
    assert fake_forecaster.calls == 1
    cents = state(hass, "buy_price_cents", site)
    forecast = cents.attributes["forecast"]
    assert cents.attributes["forecast_source"] == "fake forecast"
    # Prices are published until the end of 15 Dec in Helsinki.
    assert forecast[0]["start"].isoformat() == "2026-12-16T00:00:00+02:00"
    assert forecast[-1]["end"].isoformat() == "2026-12-18T02:00:00+02:00"
    assert len(forecast) == 50
    # The same fees and VAT as the published prices: 8 c spot.
    buy = site.runtime_data.ledger.model.prices.buy_price(
        datetime(2026, 12, 16, tzinfo=UTC), 0.08
    )
    assert forecast[0]["value"] == pytest.approx(buy.total_incl_vat * 100, abs=1e-3)
    spot = state(hass, "spot_price", site)
    assert spot.attributes["forecast"][0]["value"] == pytest.approx(0.08)
    # Today's and tomorrow's prices were published before the prediction was
    # fetched: nothing was predicted for them in time.
    assert spot.attributes["forecast_earlier"] == []

    prices = await hass.services.async_call(
        DOMAIN,
        "get_prices",
        {"config_entry_id": site.entry_id, "start": "2026-12-14", "forecast": True},
        blocking=True,
        return_response=True,
    )
    assert prices["forecast_source"] == "fake forecast"
    assert len(prices["forecast"]) == 50
    assert prices["forecast"][0]["spot"] == pytest.approx(0.08)
    assert prices["forecast"][0]["buy"] == pytest.approx(buy.total_incl_vat, abs=1e-5)
    plain = await hass.services.async_call(
        DOMAIN,
        "get_prices",
        {"config_entry_id": site.entry_id, "start": "2026-12-14"},
        blocking=True,
        return_response=True,
    )
    assert "forecast" not in plain

    # 16 Dec gets published; a newer prediction reworks the past hours.
    manager = site.runtime_data.prices
    start = datetime(2026, 12, 15, 22, tzinfo=UTC)
    manager.store.merge(
        "FI", [PricePoint(start + INTERVAL * n, 0.10) for n in range(96)]
    )
    fake_forecaster.price = 0.20
    await manager.async_refresh_forecast()
    await hass.async_block_till_done()
    earlier = state(hass, "spot_price", site).attributes["forecast_earlier"]
    # The hours of 16 Dec keep the 8 c predicted before they were published.
    assert earlier[0]["start"] == "2026-12-16T00:00:00+02:00"
    assert earlier[-1]["end"] == "2026-12-17T00:00:00+02:00"
    assert len(earlier) == 24
    assert [item["value"] for item in earlier] == pytest.approx([0.08] * 24)
    assert "predicted_at" in earlier[0]
    # The open hours follow the newest prediction.
    assert state(hass, "spot_price", site).attributes["forecast"][0]["value"] == (
        pytest.approx(0.20)
    )
    quality = manager.forecast_quality()
    assert quality["hours_compared"] == 24
    assert quality["mean_abs_error"] == pytest.approx(0.02)


async def test_backfill_forecast_from_the_model_history(
    hass: HomeAssistant, site: MockConfigEntry, fake_forecaster: Any
) -> None:
    await hass.async_block_till_done()
    result = await hass.services.async_call(
        DOMAIN,
        "backfill_forecast",
        {"config_entry_id": site.entry_id, "days": 1},
        blocking=True,
        return_response=True,
    )
    # 13 Dec 12:00 UTC up to the end of the published prices, 15 Dec 22:00:
    # three CET delivery days, each from the run before its auction.
    assert result == {"locked": 58, "versions": 3, "missing_hours": 0}
    await hass.async_block_till_done()
    earlier = state(hass, "spot_price", site).attributes["forecast_earlier"]
    assert earlier[0]["start"] == "2026-12-14T00:00:00+02:00"
    # 22:00 UTC on 13 Dec is still 13 Dec in CET: the run of 12 Dec.
    assert earlier[0]["value"] == pytest.approx(0.07)
    assert earlier[0]["predicted_at"] == "2026-12-12T08:00:00+02:00"
    assert earlier[1]["value"] == pytest.approx(0.08)
    assert earlier[-1]["value"] == pytest.approx(0.09)
    assert len(earlier) == 48
    # Locked hours are kept: a second run adds nothing.
    again = await hass.services.async_call(
        DOMAIN,
        "backfill_forecast",
        {"config_entry_id": site.entry_id, "days": 1},
        blocking=True,
        return_response=True,
    )
    assert again["locked"] == 0
