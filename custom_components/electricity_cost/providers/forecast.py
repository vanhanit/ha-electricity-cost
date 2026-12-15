"""Predicted spot prices for Finland from Nordpool Predict FI.

Nordpool Predict FI (https://github.com/vividfog/nordpool-predict-fi, MIT)
is an open machine learning model that predicts the Finnish day-ahead price
about a week ahead from wind, weather, nuclear and transmission forecasts.
It publishes its prediction several times a day as plain JSON:

``GET https://raw.githubusercontent.com/vividfog/nordpool-predict-fi/main/deploy/prediction.json``

The answer is ``[[<hour start, unix ms>, <price, c/kWh incl. VAT>], ...]``,
one entry per hour, including a few days of the past. Prices here are
EUR/kWh excl. VAT, like every other price in this integration, so the
Finnish VAT the model adds is taken off again.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Final

import aiohttp

from .base import PricePoint, ProviderError

API_URL: Final = (
    "https://raw.githubusercontent.com/vividfog/nordpool-predict-fi/"
    "main/deploy/prediction.json"
)
TIMEOUT: Final = aiohttp.ClientTimeout(total=30)
# The model predicts consumer prices with the Finnish VAT of 25.5 %.
PREDICTION_VAT: Final = 1.255
SOURCE_NAME: Final = "Nordpool Predict FI"
HOUR: Final = timedelta(hours=1)


def parse_prediction(payload: Any) -> list[PricePoint]:
    """Turn the JSON answer into hourly points, EUR/kWh excl. VAT."""
    if not isinstance(payload, list):
        raise ProviderError("unexpected prediction: not a list")
    points: dict[datetime, PricePoint] = {}
    for item in payload:
        try:
            millis, cents = item[0], item[1]
            start = datetime.fromtimestamp(float(millis) / 1000, UTC)
            price = float(cents) / 100 / PREDICTION_VAT
        except (IndexError, KeyError, TypeError, ValueError) as err:
            raise ProviderError(f"unexpected prediction entry {item!r}") from err
        if start.minute or start.second:
            continue  # only whole hours are predicted
        points[start] = PricePoint(start, round(price, 6))
    return [points[key] for key in sorted(points)]


class NordpoolPredictFiProvider:
    """Fetch the hourly price prediction for the FI area."""

    name = SOURCE_NAME
    resolution = HOUR

    def __init__(self, session: aiohttp.ClientSession) -> None:
        """Use the given HTTP session."""
        self._session = session

    async def async_fetch_forecast(self) -> list[PricePoint]:
        """Return every predicted hour, past ones included."""
        try:
            async with self._session.get(API_URL, timeout=TIMEOUT) as response:
                if response.status != 200:
                    raise ProviderError(f"prediction answered {response.status}")
                # GitHub serves the file as text/plain.
                payload = await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise ProviderError(f"prediction request failed: {err}") from err
        return parse_prediction(payload)
