"""Energy per 15 minutes from Home Assistant's statistics.

Home Assistant keeps 5-minute statistics for about ten days and hourly
statistics forever. Recent intervals are built from the 5-minute data;
older ones from the hourly data, split evenly over the four quarters.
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
    """Merge rows into kWh per quarter, preferring complete 5-minute data."""
    fine: dict[datetime, list[float]] = defaultdict(list)
    for row in five_minute:
        if row.get("change") is not None:
            fine[floor_interval(_start(row))].append(max(0.0, float(row["change"])))
    quarters = {
        start: sum(values) for start, values in fine.items() if len(values) == 3
    }
    for row in hourly:
        if row.get("change") is None:
            continue
        hour = _start(row)
        starts = [hour + INTERVAL * n for n in range(4)]
        if any(start in quarters for start in starts):
            continue
        share = max(0.0, float(row["change"])) / 4
        for start in starts:
            quarters[start] = share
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
