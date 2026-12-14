"""Historical day-ahead prices from the ENTSO-E Transparency Platform.

Needs a free security token (register at transparency.entsoe.eu and ask for
"Restful API access"). Prices go back many years, hourly before
1 October 2025 and every 15 minutes after. One request may cover at most a
year.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import re
from typing import Final
import xml.etree.ElementTree as ET

import aiohttp

from .base import AuthenticationError, PricePoint, ProviderError, to_quarters

API_URL: Final = "https://web-api.tp.entsoe.eu/api"
TIMEOUT: Final = aiohttp.ClientTimeout(total=60)
MAX_SPAN: Final = timedelta(days=365)
AREAS: Final = {
    "FI": "10YFI-1--------U",
    "SE1": "10Y1001A1001A44P",
    "SE2": "10Y1001A1001A45N",
    "SE3": "10Y1001A1001A46L",
    "SE4": "10Y1001A1001A47J",
    "EE": "10Y1001A1001A39I",
}
_RESOLUTION = re.compile(r"^PT(\d+)M$")


def _local(tag: str) -> str:
    """Tag name without its XML namespace."""
    return tag.rsplit("}", 1)[-1]


def _child(element: ET.Element, name: str) -> ET.Element | None:
    return next((c for c in element if _local(c.tag) == name), None)


def _text(element: ET.Element, *path: str) -> str:
    current: ET.Element | None = element
    for name in path:
        current = _child(current, name) if current is not None else None
    if current is None or current.text is None:
        raise ProviderError(f"ENTSO-E answer misses {'/'.join(path)}")
    return current.text.strip()


def _parse_time(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%MZ").replace(tzinfo=UTC)


def parse_document(xml_text: str) -> list[PricePoint]:
    """Read an A44 price document into 15-minute points (EUR/kWh).

    Curve type A03 leaves out a point when the price equals the previous
    one, so missing positions take the previous price.
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as err:
        raise ProviderError(f"ENTSO-E answer is not XML: {err}") from err
    if _local(root.tag) == "Acknowledgement_MarketDocument":
        reason = _child(root, "Reason")
        text = _text(reason, "text") if reason is not None else "unknown reason"
        if "No matching data" in text:
            return []
        raise ProviderError(f"ENTSO-E: {text}")

    raw: list[tuple[datetime, datetime, float]] = []
    for series in (c for c in root if _local(c.tag) == "TimeSeries"):
        for period in (c for c in series if _local(c.tag) == "Period"):
            start = _parse_time(_text(period, "timeInterval", "start"))
            end = _parse_time(_text(period, "timeInterval", "end"))
            match = _RESOLUTION.match(_text(period, "resolution"))
            if not match:
                raise ProviderError("unsupported ENTSO-E resolution")
            step = timedelta(minutes=int(match.group(1)))
            prices: dict[int, float] = {}
            for point in (c for c in period if _local(c.tag) == "Point"):
                position = int(_text(point, "position"))
                prices[position] = float(_text(point, "price.amount")) / 1000
            count = int((end - start) / step)
            last: float | None = None
            for position in range(1, count + 1):
                last = prices.get(position, last)
                if last is None:
                    continue
                slot = start + step * (position - 1)
                raw.append((slot, slot + step, last))
    return to_quarters(raw)


class EntsoeProvider:
    """Fetch day-ahead prices from ENTSO-E."""

    name = "ENTSO-E"

    def __init__(
        self, session: aiohttp.ClientSession, token: str, area: str = "FI"
    ) -> None:
        """Use the given HTTP session and security token."""
        if area not in AREAS:
            raise ValueError(f"unknown area {area}")
        self._session = session
        self._token = token
        self.area = area

    async def _async_request(self, start: datetime, end: datetime) -> str:
        domain = AREAS[self.area]
        params = {
            "securityToken": self._token,
            "documentType": "A44",
            "in_Domain": domain,
            "out_Domain": domain,
            "periodStart": start.astimezone(UTC).strftime("%Y%m%d%H%M"),
            "periodEnd": end.astimezone(UTC).strftime("%Y%m%d%H%M"),
        }
        try:
            async with self._session.get(
                API_URL, params=params, timeout=TIMEOUT
            ) as response:
                text = await response.text()
                if response.status == 401:
                    raise AuthenticationError("ENTSO-E refused the token")
                if response.status not in (200, 400):
                    raise ProviderError(f"ENTSO-E answered {response.status}")
                return text
        except (aiohttp.ClientError, TimeoutError) as err:
            raise ProviderError(f"ENTSO-E request failed: {err}") from err

    async def async_fetch(self, start: datetime, end: datetime) -> list[PricePoint]:
        """Prices of ``[start, end)``, a year per request."""
        points: list[PricePoint] = []
        current = start
        while current < end:
            chunk_end = min(end, current + MAX_SPAN)
            text = await self._async_request(current, chunk_end)
            points.extend(
                p for p in parse_document(text) if current <= p.start < chunk_end
            )
            current = chunk_end
        return points
