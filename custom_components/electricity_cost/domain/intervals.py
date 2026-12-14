"""15-minute intervals in UTC.

Intervals are handled in UTC so daylight saving time never creates duplicate
or missing intervals. Days and months are cut in the site's local time zone.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo

INTERVAL = timedelta(minutes=15)


def ensure_utc(moment: datetime) -> datetime:
    """Return ``moment`` in UTC; naive datetimes are refused."""
    if moment.tzinfo is None:
        raise ValueError("naive datetime: a time zone is required")
    return moment.astimezone(UTC)


def floor_interval(moment: datetime) -> datetime:
    """Start of the 15-minute interval that contains ``moment``."""
    moment = ensure_utc(moment)
    return moment.replace(
        minute=moment.minute - moment.minute % 15, second=0, microsecond=0
    )


def iter_intervals(start: datetime, end: datetime) -> Iterator[datetime]:
    """Yield interval starts from ``start`` (floored) up to, not including, ``end``."""
    current = floor_interval(start)
    end = ensure_utc(end)
    while current < end:
        yield current
        current += INTERVAL


def local_day_bounds(day: date, tz: tzinfo) -> tuple[datetime, datetime]:
    """UTC start and end of a calendar day in ``tz`` (23, 24 or 25 hours)."""
    start = datetime.combine(day, time.min, tz)
    end = datetime.combine(day + timedelta(days=1), time.min, tz)
    return start.astimezone(UTC), end.astimezone(UTC)


def intervals_in_local_day(day: date, tz: tzinfo) -> int:
    """Count the 15-minute intervals in a local day: 92, 96 or 100."""
    start, end = local_day_bounds(day, tz)
    return int((end - start) / INTERVAL)


def month_bounds(moment: datetime, tz: tzinfo) -> tuple[datetime, datetime]:
    """UTC start and end of the local calendar month containing ``moment``."""
    local = ensure_utc(moment).astimezone(tz)
    first = local.date().replace(day=1)
    next_first = (first + timedelta(days=32)).replace(day=1)
    return (
        datetime.combine(first, time.min, tz).astimezone(UTC),
        datetime.combine(next_first, time.min, tz).astimezone(UTC),
    )


@dataclass(frozen=True, slots=True)
class Interval:
    """A half-open time range ``[start, end)`` in UTC."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        """Validate the range."""
        if ensure_utc(self.start) >= ensure_utc(self.end):
            raise ValueError("start must be before end")

    @property
    def hours(self) -> float:
        """Length in hours."""
        return (self.end - self.start).total_seconds() / 3600

    def contains(self, moment: datetime) -> bool:
        """Whether ``moment`` falls inside the range."""
        return self.start <= ensure_utc(moment) < self.end
