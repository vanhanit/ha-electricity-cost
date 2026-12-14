"""What every price source returns."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from typing import Protocol

from ..domain.intervals import INTERVAL, ensure_utc, local_day_bounds


class ProviderError(Exception):
    """A price source failed (network, bad answer, bad key)."""


class AuthenticationError(ProviderError):
    """The price source refused the key or token."""


@dataclass(frozen=True, slots=True)
class PricePoint:
    """Spot price of one interval, EUR/kWh excl. VAT."""

    start: datetime
    eur_per_kwh: float

    def __post_init__(self) -> None:
        """Keep starts in UTC."""
        object.__setattr__(self, "start", ensure_utc(self.start))


class PriceProvider(Protocol):
    """A source of spot prices."""

    name: str

    async def async_fetch(self, start: datetime, end: datetime) -> list[PricePoint]:
        """Return the prices of ``[start, end)``; may be partial or empty."""


def to_quarters(points: Iterable[tuple[datetime, datetime, float]]) -> list[PricePoint]:
    """Spread prices of any length (15 or 60 min) over 15-minute points.

    Each input is ``(start, end, eur_per_kwh)``. Hourly prices become four
    equal 15-minute prices, which is how they were billed.
    """
    result: dict[datetime, PricePoint] = {}
    for start, end, price in points:
        current = ensure_utc(start)
        stop = ensure_utc(end)
        while current < stop:
            result[current] = PricePoint(current, price)
            current += INTERVAL
    return [result[key] for key in sorted(result)]


def is_complete_day(points: Iterable[PricePoint], day: date, tz: tzinfo) -> bool:
    """Whether every interval of the local ``day`` has a price."""
    start, end = local_day_bounds(day, tz)
    starts = {point.start for point in points if start <= point.start < end}
    return len(starts) == int((end - start) / INTERVAL)
