from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.electricity_cost.domain.intervals import (
    Interval,
    floor_interval,
    intervals_in_local_day,
    iter_intervals,
    local_day_bounds,
    month_bounds,
)
from custom_components.electricity_cost.domain.periods import PeriodList

HEL = ZoneInfo("Europe/Helsinki")


def test_floor_interval() -> None:
    moment = datetime(2026, 12, 14, 10, 29, 59, tzinfo=UTC)
    assert floor_interval(moment) == datetime(2026, 12, 14, 10, 15, tzinfo=UTC)


def test_naive_refused() -> None:
    with pytest.raises(ValueError, match="naive"):
        floor_interval(datetime(2026, 1, 1))


@pytest.mark.parametrize(
    ("day", "count"),
    [(date(2026, 12, 14), 96), (date(2026, 3, 29), 92), (date(2026, 10, 25), 100)],
)
def test_intervals_in_day_handles_dst(day: date, count: int) -> None:
    assert intervals_in_local_day(day, HEL) == count
    start, end = local_day_bounds(day, HEL)
    assert len(list(iter_intervals(start, end))) == count


def test_month_bounds_local() -> None:
    start, end = month_bounds(datetime(2026, 12, 31, 22, 30, tzinfo=UTC), HEL)
    # 22:30 UTC on Dec 31 is already January in Helsinki.
    assert start == datetime(2026, 12, 31, 22, tzinfo=UTC)
    assert end == datetime(2027, 1, 31, 22, tzinfo=UTC)


def test_interval() -> None:
    interval = Interval(
        datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 1, 0, 15, tzinfo=UTC)
    )
    assert interval.hours == 0.25
    assert interval.contains(datetime(2026, 1, 1, 0, 5, tzinfo=UTC))
    assert not interval.contains(interval.end)
    with pytest.raises(ValueError, match="before"):
        Interval(interval.end, interval.start)


@dataclass(frozen=True)
class Item:
    valid_from: date
    name: str
    valid_until: date | None = None


def test_period_list_picks_active_item() -> None:
    periods = PeriodList(
        [
            Item(date(2026, 4, 1), "b"),
            Item(date(2025, 1, 1), "a", valid_until=date(2025, 6, 1)),
        ]
    )
    assert periods.first_start() == date(2025, 1, 1)
    assert periods.active_on(date(2024, 12, 31)) is None
    assert periods.active_on(date(2025, 3, 1)).name == "a"  # type: ignore[union-attr]
    assert periods.active_on(date(2025, 7, 1)) is None  # gap after valid_until
    assert periods.active_on(date(2026, 4, 1)).name == "b"  # type: ignore[union-attr]
    # 22:30 UTC on 31 March is 1 April in Helsinki.
    moment = datetime(2026, 3, 31, 21, 30, tzinfo=UTC)
    assert periods.active_at(moment, HEL).name == "b"  # type: ignore[union-attr]
    assert len(periods) == 2


def test_period_list_validation() -> None:
    with pytest.raises(ValueError, match="same day"):
        PeriodList([Item(date(2026, 1, 1), "a"), Item(date(2026, 1, 1), "b")])
    with pytest.raises(ValueError, match="ends before"):
        PeriodList([Item(date(2026, 1, 1), "a", valid_until=date(2026, 1, 1))])
