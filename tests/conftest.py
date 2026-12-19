"""Shared fixtures."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest

from custom_components.electricity_cost.domain.forecast import ForecastVersion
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


class FakeForecaster:
    """Predicts 8 c/kWh excl. VAT for every hour of 14-17 Dec 2026 (UTC)."""

    name = "fake forecast"
    resolution = timedelta(hours=1)

    def __init__(self, *_: Any, **__: Any) -> None:
        self.calls = 0
        self.price = 0.08

    async def async_fetch_forecast(self) -> list[PricePoint]:
        self.calls += 1
        start = datetime(2026, 12, 14, tzinfo=UTC)
        return [PricePoint(start + timedelta(hours=n), self.price) for n in range(96)]

    async def async_fetch_versions(self, since: datetime) -> list[ForecastVersion]:
        """A run at 06 UTC every day from 10 Dec, predicting 5 + day c."""
        self.since = since
        first = datetime(2026, 12, 10, 6, tzinfo=UTC)
        return [ForecastVersion(first + timedelta(days=n), str(n)) for n in range(6)]

    async def async_fetch_version(self, version: ForecastVersion) -> list[PricePoint]:
        start = version.published_at.replace(hour=0)
        price = 0.05 + int(version.ref) / 100
        return [PricePoint(start + timedelta(hours=n), price) for n in range(96)]


@pytest.fixture
def fake_forecaster() -> FakeForecaster:
    return FakeForecaster()


@pytest.fixture
def fake_prices(fake_forecaster: FakeForecaster) -> Generator[FakeProvider]:
    provider = FakeProvider()
    with (
        patch(
            "custom_components.electricity_cost.spot_prices.NordPoolProvider",
            return_value=provider,
        ),
        patch(
            "custom_components.electricity_cost.spot_prices.NordpoolPredictFiProvider",
            return_value=fake_forecaster,
        ),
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
