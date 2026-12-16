"""Totals and consumption-weighted averages over many intervals.

Used for the day, week, month and year views. The average price is weighted
by consumption, so an expensive hour with little use moves it less than a
cheap hour with a lot of use, which is what your bill feels like.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from enum import StrEnum

from .ledger import IntervalRecord


class Period(StrEnum):
    """Length of a summary bucket."""

    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    YEAR = "year"


def period_start(day: date, period: Period) -> date:
    """First day of the bucket that ``day`` belongs to. Weeks start Monday."""
    if period is Period.DAY:
        return day
    if period is Period.WEEK:
        return day - timedelta(days=day.weekday())
    if period is Period.MONTH:
        return day.replace(day=1)
    return day.replace(month=1, day=1)


@dataclass(slots=True)
class Summary:
    """Totals of a set of intervals. Money in EUR incl. VAT."""

    start: date | None = None
    intervals: int = 0
    imported_kwh: float = 0.0
    exported_kwh: float = 0.0
    load_kwh: float = 0.0
    solar_kwh: float = 0.0
    solar_to_house_kwh: float = 0.0
    solar_to_battery_kwh: float = 0.0
    solar_to_grid_kwh: float = 0.0
    spot_cost: float = 0.0
    margin_cost: float = 0.0
    transfer_cost: float = 0.0
    tax_cost: float = 0.0
    fixed_cost: float = 0.0
    export_revenue: float = 0.0
    savings: float = 0.0
    spot_kwh_weighted: float = 0.0
    spot_sum: float = 0.0
    """Sum of the spot price of every interval, for the plain average."""
    devices_cost: dict[str, float] = field(default_factory=dict)
    untracked_cost: float = 0.0
    day_weighted_spot: float | None = None
    """Daily average spot prices weighted by each day's import.

    Set from the intervals by :func:`day_weighted_spot`; see there.
    """

    def add(self, record: IntervalRecord) -> None:
        """Add one interval."""
        flows = record.flows
        self.intervals += 1
        self.imported_kwh += record.meters.grid_import
        self.exported_kwh += record.meters.grid_export
        self.load_kwh += flows.load
        self.solar_kwh += flows.solar
        self.solar_to_house_kwh += flows.solar_to_house
        self.solar_to_battery_kwh += flows.solar_to_battery
        self.solar_to_grid_kwh += flows.solar_to_grid
        self.spot_cost += record.spot_cost
        self.margin_cost += record.margin_cost
        self.transfer_cost += record.transfer_cost
        self.tax_cost += record.tax_cost
        self.fixed_cost += record.fixed_cost
        self.export_revenue += record.export_revenue
        self.savings += record.savings
        self.spot_kwh_weighted += record.spot_excl_vat * record.meters.grid_import
        self.spot_sum += record.spot_excl_vat
        for device, cost in record.devices_cost.items():
            self.devices_cost[device] = self.devices_cost.get(device, 0.0) + cost
        self.untracked_cost += record.untracked_cost

    @property
    def energy_cost(self) -> float:
        """Cost of imported energy, all parts."""
        return self.spot_cost + self.margin_cost + self.transfer_cost + self.tax_cost

    @property
    def net_cost(self) -> float:
        """Everything paid minus everything earned."""
        return self.energy_cost + self.fixed_cost - self.export_revenue

    @property
    def avg_price(self) -> float | None:
        """Average cost per imported kWh incl. fees (None without import)."""
        if self.imported_kwh <= 0:
            return None
        return (self.energy_cost + self.fixed_cost) / self.imported_kwh

    @property
    def avg_energy_price(self) -> float | None:
        """Average cost per imported kWh without monthly fees."""
        if self.imported_kwh <= 0:
            return None
        return self.energy_cost / self.imported_kwh

    @property
    def avg_spot(self) -> float | None:
        """Consumption-weighted spot price excl. VAT."""
        if self.imported_kwh <= 0:
            return None
        return self.spot_kwh_weighted / self.imported_kwh

    @property
    def market_spot(self) -> float | None:
        """Plain average spot price excl. VAT over the intervals.

        Compared with ``avg_spot`` it shows whether the consumption fell on
        cheaper or dearer hours than the period as a whole.
        """
        if self.intervals <= 0:
            return None
        return self.spot_sum / self.intervals


def day_weighted_spot(
    points: Iterable[tuple[datetime, float, float]], tz: tzinfo
) -> float | None:
    """Average spot price of each local day, weighted by that day's import.

    ``points`` are (start, imported kWh, spot price) of intervals. Over a
    long period the plain average of all hours is a poor yardstick: most
    energy is used in winter, when every hour is dear, so even well-timed
    use looks worse than the year's average. Weighting each day's average
    by the day's use takes the season out and leaves only the timing within
    the day. For a single day it is the plain average.

    None without import.
    """
    days: dict[date, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    for start, imported, spot in points:
        day = days[start.astimezone(tz).date()]
        day[0] += imported
        day[1] += spot
        day[2] += 1
    weight = sum(imported for imported, _, _ in days.values())
    if weight <= 0:
        return None
    return (
        sum(imported * spot_sum / count for imported, spot_sum, count in days.values())
        / weight
    )


def day_average_spots(
    points: Iterable[tuple[str, datetime, float]], tz: tzinfo
) -> dict[str, float]:
    """For each interval key, the plain average spot price of its local day.

    ``points`` are (key, start, spot price) of intervals.
    """
    keys: dict[date, list[str]] = defaultdict(list)
    sums: dict[date, float] = defaultdict(float)
    for key, start, spot in points:
        day = start.astimezone(tz).date()
        keys[day].append(key)
        sums[day] += spot
    return {
        key: sums[day] / len(day_keys)
        for day, day_keys in keys.items()
        for key in day_keys
    }


@dataclass(slots=True)
class SpotComparison:
    """The spot price one consumer paid against the day-weighted average.

    Sums over intervals of the consumer's kWh, kWh times the spot price
    and kWh times the average spot price of the interval's day.
    """

    kwh: float = 0.0
    spot_kwh: float = 0.0
    reference_kwh: float = 0.0

    @property
    def average_spot(self) -> float | None:
        """Spot price weighted by the consumer's use, excl. VAT."""
        return self.spot_kwh / self.kwh if self.kwh > 0 else None

    @property
    def reference(self) -> float | None:
        """Daily average spot prices weighted by the consumer's use per day."""
        return self.reference_kwh / self.kwh if self.kwh > 0 else None


def summarize(
    records: Iterable[IntervalRecord],
    period: Period,
    tz: tzinfo,
    *,
    key: Callable[[IntervalRecord], datetime] | None = None,
) -> list[Summary]:
    """Group records into local-time buckets, oldest first."""
    get_start = key or (lambda record: datetime.fromisoformat(record.start_iso))
    buckets: dict[date, Summary] = defaultdict(Summary)
    for record in records:
        day = get_start(record).astimezone(tz).date()
        bucket_start = period_start(day, period)
        bucket = buckets[bucket_start]
        bucket.start = bucket_start
        bucket.add(record)
    return [buckets[start] for start in sorted(buckets)]
