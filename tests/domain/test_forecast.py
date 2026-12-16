from datetime import UTC, datetime, timedelta

import pytest

from custom_components.electricity_cost.domain.forecast import (
    earlier_forecast,
    future_forecast,
    overlap_error,
)
from custom_components.electricity_cost.domain.intervals import INTERVAL
from custom_components.electricity_cost.providers.base import PricePoint

HOUR = timedelta(hours=1)
START = datetime(2026, 12, 15, tzinfo=UTC)


def hourly(count: int, price: float = 0.05) -> list[PricePoint]:
    return [PricePoint(START + n * HOUR, price + n / 1000) for n in range(count)]


def test_forecast_starts_where_published_prices_end() -> None:
    known_until = START + timedelta(hours=10, minutes=30)
    result = future_forecast(hourly(24), HOUR, known_until, START)
    # Hour 10 is half published: only its second half is predicted.
    assert result[0].start == known_until
    assert result[0].end == START + 11 * HOUR
    assert result[0].eur_per_kwh == pytest.approx(0.06)
    assert result[-1].end == START + 24 * HOUR
    assert len(result) == 14


def test_forecast_leaves_out_the_past() -> None:
    now = START + timedelta(hours=5, minutes=20)
    result = future_forecast(hourly(24), HOUR, None, now)
    assert result[0].start == START + 5 * HOUR  # the running hour stays
    assert len(result) == 19
    assert future_forecast(hourly(3), HOUR, None, START + 4 * HOUR) == []


def test_overlap_error_compares_full_hours_only() -> None:
    predicted = hourly(3, 0.10)  # 0.100, 0.101, 0.102
    published = [
        PricePoint(START + n * INTERVAL, 0.11 if n < 4 else 0.09) for n in range(6)
    ]
    hours, error = overlap_error(predicted, HOUR, published)
    assert hours == 1  # the second hour has only two quarters
    assert error == pytest.approx(0.01)
    assert overlap_error(predicted, HOUR, []) == (0, None)


def test_earlier_forecast_covers_published_hours_from_start() -> None:
    known_until = START + timedelta(hours=10, minutes=30)
    result = earlier_forecast(hourly(24), HOUR, START + 2 * HOUR, known_until)
    assert result[0].start == START + 2 * HOUR
    assert result[0].eur_per_kwh == pytest.approx(0.052)
    # Hour 10 is half published: its prediction ends with the published prices.
    assert result[-1].start == START + 10 * HOUR
    assert result[-1].end == known_until
    assert len(result) == 9
    assert earlier_forecast(hourly(24), HOUR, START, None) == []
