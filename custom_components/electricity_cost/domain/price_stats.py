"""Day statistics of a price series, as the Nord Pool integration names them.

Plain Python, no Home Assistant imports. Times are local, so "peak" means
08-20 on the wall clock of the site.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from statistics import fmean, median
from typing import Any

PEAK_HOURS = range(8, 20)
OFF_PEAK_1_HOURS = range(8)
OFF_PEAK_2_HOURS = range(20, 24)


def _avg(values: list[float]) -> float | None:
    return fmean(values) if values else None


def day_stats(
    prices: Sequence[tuple[datetime, float]], now: datetime, digits: int = 5
) -> dict[str, Any]:
    """Return average, min, max, median ('mean'), peak and off-peak averages.

    ``prices`` holds (local start, price) of one day; ``now`` picks the
    current price. Empty input gives None for every value.
    """

    def rnd(value: float | None) -> float | None:
        return None if value is None else round(value, digits)

    values = [price for _, price in prices]
    current = None
    for start, price in prices:
        if start <= now:
            current = price
    average = _avg(values)
    return {
        "current_price": rnd(current),
        "average": rnd(average),
        "min": rnd(min(values)) if values else None,
        "max": rnd(max(values)) if values else None,
        "mean": rnd(median(values)) if values else None,
        "peak": rnd(_avg([p for s, p in prices if s.hour in PEAK_HOURS])),
        "off_peak_1": rnd(_avg([p for s, p in prices if s.hour in OFF_PEAK_1_HOURS])),
        "off_peak_2": rnd(_avg([p for s, p in prices if s.hour in OFF_PEAK_2_HOURS])),
        "low_price": (
            current < average if current is not None and average is not None else None
        ),
        "price_percent_to_average": (
            round(current / average, 4)
            if current is not None and average not in (None, 0)
            else None
        ),
    }
