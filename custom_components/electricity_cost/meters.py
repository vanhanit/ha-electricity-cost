"""Energy per 15 minutes from Home Assistant's statistics.

Home Assistant keeps 5-minute statistics for a while (ten days by default)
and hourly statistics forever. Intervals are built from the 5-minute data
where it exists; the hourly data fills gaps and older history, where it is
split evenly over the four quarters.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import get_instance
from homeassistant.util import dt as dt_util

from .domain.intervals import INTERVAL, floor_interval

FIVE_MINUTES = timedelta(minutes=5)
HOUR = timedelta(hours=1)
UNITS = {"energy": "kWh"}


def _start(row: Mapping[str, Any]) -> datetime:
    value = row["start"]
    if isinstance(value, datetime):
        return dt_util.as_utc(value)
    return dt_util.utc_from_timestamp(float(value))


def combine(
    five_minute: Iterable[Mapping[str, Any]], hourly: Iterable[Mapping[str, Any]]
) -> dict[datetime, float]:
    """Merge rows into kWh per quarter.

    A quarter with all three 5-minute rows is taken as it is. Where an hour
    has gaps, e.g. while a meter was offline, the hour's total is kept: what
    the complete quarters do not account for goes to the others, in
    proportion to their 5-minute rows (the reading after a gap holds the
    energy of the whole gap), or evenly if they have none. Without an hourly
    row (the current hour) the 5-minute rows are used as they are.
    """
    fine: dict[datetime, list[float]] = defaultdict(list)
    for row in five_minute:
        if row.get("change") is not None:
            fine[floor_interval(_start(row))].append(max(0.0, float(row["change"])))
    partial = {start: sum(values) for start, values in fine.items()}
    complete = {start for start, values in fine.items() if len(values) == 3}
    quarters = dict(partial)
    for row in hourly:
        if row.get("change") is None:
            continue
        hour = _start(row)
        starts = [hour + INTERVAL * n for n in range(4)]
        missing = [start for start in starts if start not in complete]
        if not missing:
            continue
        known = sum(partial[start] for start in starts if start in complete)
        rest = max(0.0, float(row["change"]) - known)
        weights = [partial.get(start, 0.0) for start in missing]
        total = sum(weights)
        for start, weight in zip(missing, weights, strict=True):
            share = weight / total if total > 0 else 1 / len(missing)
            quarters[start] = rest * share
    return quarters


async def async_energy_by_quarter(
    hass: HomeAssistant, entity_ids: Iterable[str], start: datetime, end: datetime
) -> dict[str, dict[datetime, float]]:
    """KWh per 15-minute interval in ``[start, end)`` for each entity."""
    ids = {entity_id for entity_id in entity_ids if entity_id}
    if not ids:
        return {}
    recorder = get_instance(hass)
    five = await recorder.async_add_executor_job(
        statistics_during_period,
        hass,
        start,
        end,
        ids,
        "5minute",
        UNITS,
        {"change"},
    )
    hourly = await recorder.async_add_executor_job(
        statistics_during_period,
        hass,
        start.replace(minute=0),
        end,
        ids,
        "hour",
        UNITS,
        {"change"},
    )
    result = {}
    for entity_id in ids:
        quarters = combine(five.get(entity_id, []), hourly.get(entity_id, []))
        result[entity_id] = {k: v for k, v in quarters.items() if start <= k < end}
    return result
