from datetime import UTC, datetime, timedelta

import pytest

from custom_components.electricity_cost.domain.forecast import (
    ForecastVersion,
    LockedPrediction,
    auction_close,
    future_forecast,
    lock_predictions,
    locked_forecast,
    overlap_error,
    version_before,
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


def test_prediction_is_locked_when_the_price_is_published() -> None:
    """An hour keeps the last prediction fetched before it was published."""
    locked: dict[datetime, LockedPrediction] = {}
    keep = timedelta(days=62)
    published_until = START + 10 * HOUR
    morning = START - 2 * HOUR
    assert lock_predictions(locked, hourly(24), published_until, morning, keep)
    assert min(locked) == published_until  # published hours are left alone
    assert locked[START + 12 * HOUR].eur_per_kwh == pytest.approx(0.062)
    assert locked[START + 12 * HOUR].predicted_at == morning

    # A newer prediction updates the open hours ...
    noon = START - HOUR
    assert lock_predictions(locked, hourly(24, 0.07), published_until, noon, keep)
    assert locked[START + 12 * HOUR].eur_per_kwh == pytest.approx(0.082)
    assert locked[START + 12 * HOUR].predicted_at == noon
    # ... until they are published: then later reworks change nothing.
    published_until = START + 24 * HOUR
    later = START + 30 * HOUR
    assert not lock_predictions(locked, hourly(24, 0.09), published_until, later, keep)
    assert locked[START + 12 * HOUR].eur_per_kwh == pytest.approx(0.082)

    # Without published prices nothing is known to be open.
    assert not lock_predictions({}, hourly(24), None, morning, keep)
    # Old predictions are dropped.
    dropped = START + keep + 13 * HOUR
    assert lock_predictions(locked, [], published_until, dropped, keep)
    assert min(locked) == START + 13 * HOUR


def test_locked_forecast_covers_published_hours_from_start() -> None:
    made = START - HOUR
    locked = {
        START + n * HOUR: LockedPrediction(0.05 + n / 1000, made) for n in range(24)
    }
    known_until = START + timedelta(hours=10, minutes=30)
    result = locked_forecast(locked, HOUR, START + 2 * HOUR, known_until)
    assert result[0].start == START + 2 * HOUR
    assert result[0].eur_per_kwh == pytest.approx(0.052)
    assert result[0].predicted_at == made
    # Hour 10 is half published: its prediction ends with the published prices.
    assert result[-1].start == START + 10 * HOUR
    assert result[-1].end == known_until
    assert len(result) == 9
    assert locked_forecast(locked, HOUR, START, None) == []


def test_auction_closes_at_noon_cet_the_day_before_delivery() -> None:
    # 00:00 Helsinki on 20 Dec is still 19 Dec in CET: auctioned on 18 Dec.
    assert auction_close(datetime(2026, 12, 19, 22, tzinfo=UTC)) == datetime(
        2026, 12, 18, 11, tzinfo=UTC
    )
    assert auction_close(datetime(2026, 12, 19, 23, tzinfo=UTC)) == datetime(
        2026, 12, 19, 11, tzinfo=UTC
    )
    # Summer time: noon CEST is 10:00 UTC.
    assert auction_close(datetime(2026, 7, 1, 12, tzinfo=UTC)) == datetime(
        2026, 6, 30, 10, tzinfo=UTC
    )


def test_version_before_takes_the_newest_earlier_run() -> None:
    runs = [
        ForecastVersion(START + timedelta(hours=h), f"r{h}") for h in (3, 9, 12, 15)
    ]
    assert version_before(runs, START + timedelta(hours=11)) == runs[1]
    assert version_before(runs, START + timedelta(hours=12)) == runs[1]
    assert version_before(runs, START) is None
