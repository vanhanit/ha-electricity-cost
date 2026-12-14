"""Nord Pool day-ahead prices from the public data portal.

The portal answers per *delivery day in CET*, which runs 23:00-23:00 UTC in
winter. A day in Helsinki (22:00-22:00 UTC in winter) therefore needs two
CET days. Prices are published around 12:45 CET (13:45 in Finland) for the
next day; before that the portal answers 204 No Content for tomorrow.
Only about two months back are available; use ENTSO-E for older history.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

import aiohttp

from .base import PricePoint, ProviderError, to_quarters

API_URL: Final = "https://dataportal-api.nordpoolgroup.com/api/DayAheadPrices"
CET: Final = ZoneInfo("Europe/Berlin")
TIMEOUT: Final = aiohttp.ClientTimeout(total=30)


def cet_days(start: datetime, end: datetime) -> list[date]:
    """CET delivery days that overlap ``[start, end)``."""
    first = start.astimezone(CET).date()
    last = (end - timedelta(microseconds=1)).astimezone(CET).date()
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def parse_day(payload: dict[str, Any], area: str) -> tuple[list[PricePoint], bool]:
    """Read one portal answer; return the points and whether they are final."""
    try:
        entries = payload["multiAreaEntries"]
        raw = [
            (
                datetime.fromisoformat(entry["deliveryStart"]),
                datetime.fromisoformat(entry["deliveryEnd"]),
                float(entry["entryPerArea"][area]) / 1000,
            )
            for entry in entries
            if entry.get("entryPerArea", {}).get(area) is not None
        ]
    except (KeyError, TypeError, ValueError) as err:
        raise ProviderError(f"unexpected Nord Pool answer: {err}") from err
    final = any(
        state.get("state") == "Final" and area in state.get("areas", [])
        for state in payload.get("areaStates", [])
    )
    return to_quarters(raw), final


class NordPoolProvider:
    """Fetch day-ahead prices for one bidding area."""

    name = "Nord Pool"

    def __init__(
        self, session: aiohttp.ClientSession, area: str = "FI", currency: str = "EUR"
    ) -> None:
        """Use the given HTTP session (the one Home Assistant shares)."""
        self._session = session
        self.area = area
        self.currency = currency

    async def async_fetch_cet_day(self, day: date) -> list[PricePoint]:
        """Prices of one CET delivery day; empty if not published yet."""
        params = {
            "date": day.isoformat(),
            "market": "DayAhead",
            "deliveryArea": self.area,
            "currency": self.currency,
        }
        try:
            async with self._session.get(
                API_URL, params=params, timeout=TIMEOUT
            ) as response:
                if response.status == 204:
                    return []
                if response.status != 200:
                    raise ProviderError(
                        f"Nord Pool answered {response.status} for {day}"
                    )
                payload = await response.json()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise ProviderError(f"Nord Pool request failed: {err}") from err
        if not payload:
            return []
        points, _final = parse_day(payload, self.area)
        return points

    async def async_fetch(self, start: datetime, end: datetime) -> list[PricePoint]:
        """Prices of ``[start, end)`` from all CET days that touch it."""
        points: list[PricePoint] = []
        for day in cet_days(start, end):
            points.extend(
                point
                for point in await self.async_fetch_cet_day(day)
                if start <= point.start < end
            )
        return points
