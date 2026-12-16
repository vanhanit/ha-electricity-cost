"""Predicted prices that continue where the published ones end."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ..providers.base import PricePoint
from .intervals import INTERVAL, ensure_utc


def _floor(moment: datetime, resolution: timedelta) -> datetime:
    step = int(resolution.total_seconds())
    seconds = int(ensure_utc(moment).timestamp())
    return datetime.fromtimestamp(seconds - seconds % step, UTC)


@dataclass(frozen=True, slots=True)
class ForecastPrice:
    """A predicted spot price, EUR/kWh excl. VAT, for ``[start, end)``."""

    start: datetime
    end: datetime
    eur_per_kwh: float


def future_forecast(
    predicted: Sequence[PricePoint],
    resolution: timedelta,
    known_until: datetime | None,
    now: datetime,
) -> list[ForecastPrice]:
    """Return the predicted prices after the last published one.

    A prediction never replaces a published price: an hour that is partly
    published starts where the published prices end. Hours that are over
    are left out.
    """
    now = ensure_utc(now)
    begin = max(ensure_utc(known_until), now) if known_until else now
    result = []
    for point in predicted:
        start, end = point.start, point.start + resolution
        if end <= begin:
            continue
        if known_until is not None and start < known_until:
            start = ensure_utc(known_until)
        result.append(ForecastPrice(start, end, point.eur_per_kwh))
    return result


def earlier_forecast(
    predicted: Sequence[PricePoint],
    resolution: timedelta,
    start: datetime,
    known_until: datetime | None,
) -> list[ForecastPrice]:
    """Return what was predicted for ``[start, known_until)``.

    These are hours that now have published prices, so a chart can show
    the prediction next to what the price turned out to be. An hour that
    is only partly published ends where the published prices end.
    """
    if known_until is None:
        return []
    start, known_until = ensure_utc(start), ensure_utc(known_until)
    result = []
    for point in predicted:
        begin, end = point.start, min(point.start + resolution, known_until)
        if begin < start or begin >= known_until:
            continue
        result.append(ForecastPrice(begin, end, point.eur_per_kwh))
    return result


def overlap_error(
    predicted: Sequence[PricePoint],
    resolution: timedelta,
    published: Sequence[PricePoint],
) -> tuple[int, float | None]:
    """Mean absolute error of the prediction over published hours.

    Return how many hours could be compared and the error in EUR/kWh,
    so the user can see how far the prediction usually is off.
    """
    actual: dict[datetime, list[float]] = {}
    for point in published:
        actual.setdefault(_floor(point.start, resolution), []).append(point.eur_per_kwh)
    full = int(resolution / INTERVAL)
    errors = [
        abs(point.eur_per_kwh - sum(values) / len(values))
        for point in predicted
        if len(values := actual.get(point.start, [])) == full
    ]
    if not errors:
        return 0, None
    return len(errors), sum(errors) / len(errors)
