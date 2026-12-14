"""Things that are valid from a date: contracts, tariffs, tax and VAT rates.

An item is valid from its ``valid_from`` date (local midnight) until the next
item of the same list starts, or until its own ``valid_until`` (exclusive) if
set. Adding a new item never changes the past items, so the history is kept.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable, Iterator, Sequence
from datetime import date, datetime, tzinfo
from typing import Protocol

from .intervals import ensure_utc


class Dated(Protocol):
    """Anything with a validity start (and optional end)."""

    @property
    def valid_from(self) -> date:
        """First local day the item applies to."""

    @property
    def valid_until(self) -> date | None:
        """First local day the item no longer applies to, or None."""


class PeriodList[T: Dated]:
    """Items sorted by ``valid_from``; finds the one valid at a moment."""

    def __init__(self, items: Iterable[T] = ()) -> None:
        """Sort the items and check that no two start on the same day."""
        self._items: list[T] = sorted(items, key=lambda item: item.valid_from)
        starts = [item.valid_from for item in self._items]
        duplicates = {day for day in starts if starts.count(day) > 1}
        if duplicates:
            raise ValueError(
                "two periods start on the same day: "
                + ", ".join(sorted(day.isoformat() for day in duplicates))
            )
        for item in self._items:
            if item.valid_until is not None and item.valid_until <= item.valid_from:
                raise ValueError(
                    f"period starting {item.valid_from} ends before it starts"
                )
        self._starts = starts

    def __iter__(self) -> Iterator[T]:
        """Iterate oldest first."""
        return iter(self._items)

    def __len__(self) -> int:
        """Return the number of items."""
        return len(self._items)

    @property
    def items(self) -> Sequence[T]:
        """The items, oldest first."""
        return tuple(self._items)

    def active_on(self, day: date) -> T | None:
        """Return the item valid on a local day, or None."""
        index = bisect_right(self._starts, day) - 1
        if index < 0:
            return None
        item = self._items[index]
        if item.valid_until is not None and day >= item.valid_until:
            return None
        return item

    def active_at(self, moment: datetime, tz: tzinfo) -> T | None:
        """Return the item valid at a moment, judged by the local date."""
        return self.active_on(ensure_utc(moment).astimezone(tz).date())

    def first_start(self) -> date | None:
        """Return the earliest ``valid_from``, or None for an empty list."""
        return self._starts[0] if self._starts else None
