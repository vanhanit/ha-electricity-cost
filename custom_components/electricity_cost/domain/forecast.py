"""Predicted prices that continue where the published ones end."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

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
    predicted_at: datetime | None = None
    """When the prediction was fetched, for locked predictions."""


@dataclass(frozen=True, slots=True)
class LockedPrediction:
    """The last prediction of an hour made before its price was published."""

    eur_per_kwh: float
    predicted_at: datetime


# Nord Pool's day-ahead auction closes at noon market time (CET) on the day
# before delivery; the prices are published soon after.
MARKET_TZ = ZoneInfo("Europe/Brussels")
AUCTION_CLOSE = time(12, 0)


@dataclass(frozen=True, slots=True)
class ForecastVersion:
    """One published run of the prediction model."""

    published_at: datetime
    ref: str
    """Where to fetch it, e.g. a git commit."""


def auction_close(hour: datetime) -> datetime:
    """When the day-ahead auction for ``hour`` closed (noon CET the day before)."""
    delivery_day = ensure_utc(hour).astimezone(MARKET_TZ).date()
    return datetime.combine(
        delivery_day - timedelta(days=1), AUCTION_CLOSE, tzinfo=MARKET_TZ
    ).astimezone(UTC)


def version_before(
    versions: Sequence[ForecastVersion], deadline: datetime
) -> ForecastVersion | None:
    """Return the newest version published before ``deadline``."""
    deadline = ensure_utc(deadline)
    earlier = [v for v in versions if ensure_utc(v.published_at) < deadline]
    return max(earlier, key=lambda v: v.published_at, default=None)


def lock_predictions(
    locked: dict[datetime, LockedPrediction],
    predicted: Sequence[PricePoint],
    known_until: datetime | None,
    fetched_at: datetime,
    keep: timedelta,
) -> bool:
    """Record the newest prediction of every hour that is not published yet.

    The model predicts each hour again several times a day, and keeps
    changing hours after the fact, once the real weather is known. To
    compare the forecast with what the price became, an hour's prediction
    is frozen when its price is published: the value kept is the last one
    fetched before that. Without published prices nothing is recorded, as
    it is not known which hours are still open. Predictions older than
    ``keep`` are dropped. Return whether ``locked`` changed.
    """
    fetched_at = ensure_utc(fetched_at)
    changed = False
    if known_until is not None:
        known_until = ensure_utc(known_until)
        for point in predicted:
            start = ensure_utc(point.start)
            if start < known_until or start < fetched_at - timedelta(hours=1):
                continue
            previous = locked.get(start)
            if previous is None or previous.eur_per_kwh != point.eur_per_kwh:
                locked[start] = LockedPrediction(point.eur_per_kwh, fetched_at)
                changed = True
    for start in [s for s in locked if s < fetched_at - keep]:
        del locked[start]
        changed = True
    return changed


def locked_forecast(
    locked: dict[datetime, LockedPrediction],
    resolution: timedelta,
    start: datetime,
    known_until: datetime | None,
) -> list[ForecastPrice]:
    """Return the locked predictions of the published hours from ``start``.

    An hour that is only partly published ends where the published prices
    end.
    """
    if known_until is None:
        return []
    start, known_until = ensure_utc(start), ensure_utc(known_until)
    return [
        ForecastPrice(
            begin,
            min(begin + resolution, known_until),
            locked[begin].eur_per_kwh,
            locked[begin].predicted_at,
        )
        for begin in sorted(locked)
        if start <= begin < known_until
    ]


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
