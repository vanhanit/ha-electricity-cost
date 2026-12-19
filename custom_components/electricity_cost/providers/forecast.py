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

from ..domain.forecast import ForecastVersion
from .base import PricePoint, ProviderError

API_URL: Final = (
    "https://raw.githubusercontent.com/vividfog/nordpool-predict-fi/"
    "main/deploy/prediction.json"
)
HISTORY_URL: Final = "https://api.github.com/repos/vividfog/nordpool-predict-fi/commits"
VERSION_URL: Final = (
    "https://raw.githubusercontent.com/vividfog/nordpool-predict-fi/"
    "{ref}/deploy/prediction.json"
)
PREDICTION_PATH: Final = "deploy/prediction.json"
HISTORY_PAGES: Final = 10
TIMEOUT: Final = aiohttp.ClientTimeout(total=30)
# The model predicts consumer prices with the Finnish VAT of 25.5 %.
PREDICTION_VAT: Final = 1.255
SOURCE_NAME: Final = "Nordpool Predict FI"
HOUR: Final = timedelta(hours=1)


def parse_versions(payload: Any) -> list[ForecastVersion]:
    """Turn a page of GitHub commits into published versions."""
    if not isinstance(payload, list):
        raise ProviderError("unexpected commit list")
    try:
        return [
            ForecastVersion(
                datetime.fromisoformat(item["commit"]["committer"]["date"]),
                item["sha"],
            )
            for item in payload
        ]
    except (KeyError, TypeError, ValueError) as err:
        raise ProviderError(f"unexpected commit entry: {err}") from err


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

    async def _get(self, url: str, params: dict[str, Any] | None = None) -> Any:
        try:
            async with self._session.get(
                url, params=params, timeout=TIMEOUT
            ) as response:
                if response.status != 200:
                    raise ProviderError(f"{url} answered {response.status}")
                # GitHub serves the file as text/plain.
                return await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise ProviderError(f"prediction request failed: {err}") from err

    async def async_fetch_forecast(self) -> list[PricePoint]:
        """Return every predicted hour, past ones included."""
        return parse_prediction(await self._get(API_URL))

    async def async_fetch_versions(self, since: datetime) -> list[ForecastVersion]:
        """Return the runs of the model published since ``since``.

        The prediction file is kept in git, one commit per run, so its
        history tells what was predicted at any time.
        """
        versions: list[ForecastVersion] = []
        for page in range(1, HISTORY_PAGES + 1):
            items = parse_versions(
                await self._get(
                    HISTORY_URL,
                    {
                        "path": PREDICTION_PATH,
                        "since": since.astimezone(UTC).isoformat(),
                        "per_page": 100,
                        "page": page,
                    },
                )
            )
            versions.extend(items)
            if len(items) < 100:
                break
        return versions

    async def async_fetch_version(self, version: ForecastVersion) -> list[PricePoint]:
        """Return the prediction of one published run."""
        return parse_prediction(await self._get(VERSION_URL.format(ref=version.ref)))
