"""Historical and current spot prices from Elering, no key needed.

Elering, the Estonian transmission system operator, publishes the Nord Pool
day-ahead prices of the Baltic and Finnish areas through an open API:

``GET https://dashboard.elering.ee/api/nps/price?start=<ISO>&end=<ISO>``

The answer holds, per area (``fi``, ``ee``, ``lv``, ``lt``), a list of
``{"timestamp": <unix seconds, UTC>, "price": <EUR/MWh>}``, one per hour
before 1 October 2025 and one per 15 minutes after. Each entry gives only
its start; it lasts until the next one.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Final

import aiohttp

from .base import PricePoint, ProviderError, to_quarters

API_URL: Final = "https://dashboard.elering.ee/api/nps/price"
TIMEOUT: Final = aiohttp.ClientTimeout(total=60)
MAX_SPAN: Final = timedelta(days=92)
AREAS: Final = {"FI": "fi", "EE": "ee", "LV": "lv", "LT": "lt"}
HOUR: Final = timedelta(hours=1)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def parse_prices(
    payload: dict[str, Any], area: str, end: datetime | None = None
) -> list[PricePoint]:
    """Turn an answer into 15-minute points (EUR/kWh).

    An entry lasts until the next one; the last one lasts as long as the
    one before it (an hour if it is alone), but never past ``end``.
    """
    if not payload.get("success", False):
        raise ProviderError("Elering answered without success")
    try:
        entries = sorted(
            (
                datetime.fromtimestamp(int(item["timestamp"]), UTC),
                float(item["price"]) / 1000,
            )
            for item in payload["data"].get(AREAS[area], [])
        )
    except (KeyError, TypeError, ValueError) as err:
        raise ProviderError(f"unexpected Elering answer: {err}") from err
    raw = []
    for index, (start, price) in enumerate(entries):
        if index + 1 < len(entries):
            stop = entries[index + 1][0]
            # A gap of more than an hour means missing data, not a long price.
            stop = min(stop, start + HOUR)
        elif index > 0:
            stop = start + min(start - entries[index - 1][0], HOUR)
        else:
            stop = start + HOUR
        if end is not None:
            stop = min(stop, end)
        if stop > start:
            raw.append((start, stop, price))
    return to_quarters(raw)


class EleringProvider:
    """Fetch day-ahead prices of FI, EE, LV or LT from Elering."""

    name = "Elering"

    def __init__(self, session: aiohttp.ClientSession, area: str = "FI") -> None:
        """Use the given HTTP session."""
        if area not in AREAS:
            raise ValueError(f"Elering has no prices for area {area}")
        self._session = session
        self.area = area

    async def async_fetch(self, start: datetime, end: datetime) -> list[PricePoint]:
        """Prices of ``[start, end)``, in requests of at most 92 days."""
        points: list[PricePoint] = []
        current = start
        while current < end:
            chunk_end = min(end, current + MAX_SPAN)
            # Ask a bit past the end so the last entry's length is known.
            params = {"start": _iso(current), "end": _iso(chunk_end + HOUR)}
            try:
                async with self._session.get(
                    API_URL, params=params, timeout=TIMEOUT
                ) as response:
                    if response.status != 200:
                        raise ProviderError(f"Elering answered {response.status}")
                    payload = await response.json()
            except (aiohttp.ClientError, TimeoutError) as err:
                raise ProviderError(f"Elering request failed: {err}") from err
            points.extend(
                p
                for p in parse_prices(payload, self.area)
                if current <= p.start < chunk_end
            )
            current = chunk_end
        return points
