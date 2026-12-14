"""Shared fixtures."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest

from custom_components.electricity_cost.domain.intervals import INTERVAL
from custom_components.electricity_cost.providers.base import PricePoint

pytest_plugins = ["pytest_homeassistant_custom_component"]


@pytest.fixture
def ha_with_recorder(recorder_mock: Any, enable_custom_integrations: None) -> None:
    """Start the recorder before Home Assistant and load custom integrations.

    Use with ``pytestmark = pytest.mark.usefixtures("ha_with_recorder")`` in
    modules that set up the integration; pure tests stay fast.
    """


class FakeProvider:
    """Every interval costs 10 c/kWh excl. VAT, except 18-19 UTC: 30 c."""

    name = "fake"

    def __init__(self, *_: Any, **__: Any) -> None:
        self.calls: list[tuple[datetime, datetime]] = []

    async def async_fetch(self, start: datetime, end: datetime) -> list[PricePoint]:
        self.calls.append((start, end))
        points = []
        moment = start
        while moment < end:
            points.append(PricePoint(moment, 0.30 if moment.hour == 18 else 0.10))
            moment += INTERVAL
        return points


@pytest.fixture
def fake_prices() -> Generator[FakeProvider]:
    provider = FakeProvider()
    with patch(
        "custom_components.electricity_cost.spot_prices.NordPoolProvider",
        return_value=provider,
    ):
        yield provider


class FakeMeters:
    """0.25 kWh per quarter from the grid meter, 0.05 from each device."""

    def __init__(self) -> None:
        self.grid = "sensor.grid_energy"
        self.device = "sensor.washer_energy"

    async def __call__(
        self, hass: Any, entity_ids: Any, start: datetime, end: datetime
    ) -> dict[str, dict[datetime, float]]:
        result: dict[str, dict[datetime, float]] = {}
        for entity_id in entity_ids:
            amount = 0.25 if entity_id == self.grid else 0.05
            quarters = {}
            moment = start
            while moment < end:
                quarters[moment] = amount
                moment += INTERVAL
            result[entity_id] = quarters
        return result


@pytest.fixture
def fake_meters() -> Generator[FakeMeters]:
    meters = FakeMeters()
    with patch(
        "custom_components.electricity_cost.site_ledger.async_energy_by_quarter",
        new=meters,
    ):
        yield meters


NOW = datetime(2026, 12, 14, 12, 3, tzinfo=UTC)
YESTERDAY = NOW - timedelta(days=1)
