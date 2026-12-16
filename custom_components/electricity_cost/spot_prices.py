"""Spot prices shared by all sites of the same bidding area.

Prices are kept in Home Assistant's storage, so a restart or a Nord Pool
outage never loses them. One ``SpotPriceManager`` per area fetches new
prices on the publish schedule and tells its listeners when they change.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta, tzinfo
import logging
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import SPOT_STORAGE_KEY, STORAGE_VERSION
from .domain.forecast import (
    ForecastPrice,
    earlier_forecast,
    future_forecast,
    overlap_error,
)
from .domain.intervals import INTERVAL, floor_interval, local_day_bounds
from .domain.price_stats import day_stats
from .providers.base import PricePoint, PriceProvider, ProviderError, is_complete_day
from .providers.forecast import NordpoolPredictFiProvider
from .providers.nordpool import NordPoolProvider
from .providers.schedule import next_fetch

_LOGGER = logging.getLogger(__name__)
SAVE_DELAY = 10
# The prediction is published several times a day.
FORECAST_REFRESH = timedelta(hours=3)
FORECAST_AREAS = frozenset({"FI"})


class SpotPriceStore:
    """All known spot prices of all areas, EUR/kWh excl. VAT."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Create the store; call ``async_load`` before use."""
        self._store: Store[dict[str, dict[str, float]]] = Store(
            hass, STORAGE_VERSION, SPOT_STORAGE_KEY, private=False, atomic_writes=True
        )
        self._areas: dict[str, dict[datetime, float]] = {}

    async def async_load(self) -> None:
        """Read stored prices."""
        data = await self._store.async_load() or {}
        self._areas = {
            area: {datetime.fromisoformat(k): v for k, v in prices.items()}
            for area, prices in data.items()
        }

    def _data(self) -> dict[str, dict[str, float]]:
        return {
            area: {k.isoformat(): v for k, v in sorted(prices.items())}
            for area, prices in self._areas.items()
        }

    def merge(self, area: str, points: Iterable[PricePoint]) -> int:
        """Add or replace prices; return how many changed."""
        prices = self._areas.setdefault(area, {})
        changed = 0
        for point in points:
            if prices.get(point.start) != point.eur_per_kwh:
                prices[point.start] = point.eur_per_kwh
                changed += 1
        if changed:
            self._store.async_delay_save(self._data, SAVE_DELAY)
        return changed

    def get(self, area: str, start: datetime) -> float | None:
        """Price of the interval starting at ``start``."""
        return self._areas.get(area, {}).get(floor_interval(start))

    def range(self, area: str, start: datetime, end: datetime) -> list[PricePoint]:
        """Known prices in ``[start, end)``, oldest first."""
        prices = self._areas.get(area, {})
        return [
            PricePoint(moment, prices[moment])
            for moment in sorted(prices)
            if start <= moment < end
        ]

    def last_end(self, area: str) -> datetime | None:
        """End of the newest known price."""
        prices = self._areas.get(area)
        return max(prices) + INTERVAL if prices else None

    def first(self, area: str) -> datetime | None:
        """Start of the oldest known price."""
        prices = self._areas.get(area)
        return min(prices) if prices else None

    def missing_days(self, area: str, start: date, end: date, tz: tzinfo) -> list[date]:
        """Local days in ``[start, end)`` without a full set of prices."""
        missing = []
        day = start
        while day < end:
            day_start, day_end = local_day_bounds(day, tz)
            if not is_complete_day(self.range(area, day_start, day_end), day, tz):
                missing.append(day)
            day += timedelta(days=1)
        return missing


class SpotPriceManager:
    """Keeps the prices of one area up to date."""

    def __init__(
        self,
        hass: HomeAssistant,
        store: SpotPriceStore,
        area: str,
        provider: PriceProvider | None = None,
    ) -> None:
        """Use Nord Pool unless another provider is given (tests).

        Areas with a price prediction (FI) also get predicted prices for
        the days after the published ones.
        """
        self.hass = hass
        self.store = store
        self.area = area
        session = async_get_clientsession(hass)
        self.provider: PriceProvider = provider or NordPoolProvider(session, area)
        self.forecaster: NordpoolPredictFiProvider | None = (
            NordpoolPredictFiProvider(session) if area in FORECAST_AREAS else None
        )
        self._predicted: list[PricePoint] = []
        self.forecast_error: str | None = None
        self.forecast_updated: datetime | None = None
        self._unsub_forecast: CALLBACK_TYPE | None = None
        self._listeners: list[Callable[[], None]] = []
        self.fill_lock = asyncio.Lock()
        self._unsub_timer: CALLBACK_TYPE | None = None
        self.last_error: str | None = None
        self.last_success: datetime | None = None
        self.next_fetch: datetime | None = None

    @property
    def tz(self) -> tzinfo:
        """Home Assistant's time zone."""
        return dt_util.get_default_time_zone()

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> CALLBACK_TYPE:
        """Call ``update`` whenever prices change."""
        self._listeners.append(update)

        @callback
        def remove() -> None:
            self._listeners.remove(update)

        return remove

    @property
    def has_listeners(self) -> bool:
        """Whether any site still uses this area."""
        return bool(self._listeners)

    @property
    def listener_count(self) -> int:
        """How many sites use this area."""
        return len(self._listeners)

    def day_points(self, day: date) -> list[PricePoint]:
        """Prices of a local day."""
        start, end = local_day_bounds(day, self.tz)
        return self.store.range(self.area, start, end)

    def has_day(self, day: date) -> bool:
        """Whether a local day is complete."""
        return is_complete_day(self.day_points(day), day, self.tz)

    def current(self, now: datetime | None = None) -> float | None:
        """Spot price right now."""
        return self.store.get(self.area, now or dt_util.utcnow())

    async def async_refresh(self, now: datetime | None = None) -> None:
        """Fetch today and tomorrow if not known, then plan the next fetch."""
        now = now or dt_util.utcnow()
        today = dt_util.as_local(now).date()
        tomorrow = today + timedelta(days=1)
        wanted = [day for day in (today, tomorrow) if not self.has_day(day)]
        if wanted:
            start, _ = local_day_bounds(wanted[0], self.tz)
            _, end = local_day_bounds(wanted[-1], self.tz)
            try:
                points = await self.provider.async_fetch(start, end)
            except ProviderError as err:
                if self.last_error != str(err):
                    _LOGGER.warning("Could not fetch %s prices: %s", self.area, err)
                self.last_error = str(err)
            else:
                self.last_error = None
                self.last_success = now
                if self.store.merge(self.area, points):
                    self._notify()
        self._schedule(now, today, tomorrow)

    async def async_fill(
        self, provider: PriceProvider, start: datetime, end: datetime
    ) -> int:
        """Load older prices (ENTSO-E); return how many were added or changed."""
        points = await provider.async_fetch(start, end)
        changed = self.store.merge(self.area, points)
        if changed:
            self._notify()
        return changed

    @callback
    def _schedule(self, now: datetime, today: date, tomorrow: date) -> None:
        self.async_stop()
        when = next_fetch(
            now,
            self.tz,
            have_today=self.has_day(today),
            have_tomorrow=self.has_day(tomorrow),
        )
        self.next_fetch = when

        async def _fire(moment: datetime) -> None:
            self._unsub_timer = None
            await self.async_refresh(moment)

        self._unsub_timer = async_track_point_in_utc_time(
            self.hass, _fire, when.astimezone(UTC)
        )

    async def async_refresh_forecast(self, now: datetime | None = None) -> None:
        """Fetch the newest price prediction, if the area has one."""
        if self.forecaster is None:
            return
        try:
            predicted = await self.forecaster.async_fetch_forecast()
        except ProviderError as err:
            if self.forecast_error != str(err):
                _LOGGER.warning("Could not fetch the %s forecast: %s", self.area, err)
            self.forecast_error = str(err)
            return
        self.forecast_error = None
        self.forecast_updated = now or dt_util.utcnow()
        if predicted != self._predicted:
            self._predicted = predicted
            self._notify()

    @callback
    def async_start_forecast(self) -> None:
        """Fetch the prediction now and every few hours."""
        if self.forecaster is None or self._unsub_forecast is not None:
            return

        async def _fire(now: datetime) -> None:
            await self.async_refresh_forecast(now)

        self._unsub_forecast = async_track_time_interval(
            self.hass, _fire, FORECAST_REFRESH
        )
        self.hass.async_create_background_task(
            self.async_refresh_forecast(), f"electricity_cost forecast {self.area}"
        )

    def forecast(self, now: datetime | None = None) -> list[ForecastPrice]:
        """Predicted prices from where the published ones end."""
        if self.forecaster is None:
            return []
        return future_forecast(
            self._predicted,
            self.forecaster.resolution,
            self.store.last_end(self.area),
            now or dt_util.utcnow(),
        )

    def earlier_forecast(self, start: datetime) -> list[ForecastPrice]:
        """Return the newest prediction for published prices from ``start``."""
        if self.forecaster is None:
            return []
        return earlier_forecast(
            self._predicted,
            self.forecaster.resolution,
            start,
            self.store.last_end(self.area),
        )

    def forecast_quality(self) -> dict[str, Any]:
        """How far the prediction was off where prices are now published."""
        if self.forecaster is None or not self._predicted:
            return {"hours_compared": 0, "mean_abs_error": None}
        start = self._predicted[0].start
        end = self._predicted[-1].start + self.forecaster.resolution
        hours, error = overlap_error(
            self._predicted,
            self.forecaster.resolution,
            self.store.range(self.area, start, end),
        )
        return {
            "hours_compared": hours,
            "mean_abs_error": None if error is None else round(error, 5),
        }

    @callback
    def async_stop(self) -> None:
        """Cancel the planned fetches."""
        if self._unsub_timer:
            self._unsub_timer()
            self._unsub_timer = None
        if self._unsub_forecast:
            self._unsub_forecast()
            self._unsub_forecast = None

    @callback
    def _notify(self) -> None:
        for update in list(self._listeners):
            update()

    def as_nordpool_attributes(
        self,
        vat_and_fees: Callable[[datetime, float], float],
        *,
        scale: float = 1.0,
        datetimes: bool = False,
    ) -> dict[str, Any]:
        """Attributes in the style of the custom Nord Pool integration.

        ``vat_and_fees`` turns a spot price into the price to show and
        ``scale`` its unit (100 for cents), so templates written for that
        integration keep working. With ``datetimes`` the start and end of
        each price are datetime objects, as that integration has them.
        """
        now = dt_util.now()
        today = now.date()
        tomorrow = today + timedelta(days=1)
        digits = 3 if scale >= 100 else 5

        def raw(day: date) -> list[dict[str, Any]]:
            items = []
            for p in self.day_points(day):
                start = dt_util.as_local(p.start)
                end = dt_util.as_local(p.start + INTERVAL)
                items.append(
                    {
                        "start": start if datetimes else start.isoformat(),
                        "end": end if datetimes else end.isoformat(),
                        "value": round(
                            vat_and_fees(p.start, p.eur_per_kwh) * scale, digits
                        ),
                    }
                )
            return items

        raw_today, raw_tomorrow = raw(today), raw(tomorrow)
        stats = day_stats(
            [
                (
                    item["start"]
                    if datetimes
                    else datetime.fromisoformat(item["start"]),
                    item["value"],
                )
                for item in raw_today
            ],
            now,
            digits,
        )

        def listed(prices: list[ForecastPrice]) -> list[dict[str, Any]]:
            return [
                {
                    "start": dt_util.as_local(f.start)
                    if datetimes
                    else dt_util.as_local(f.start).isoformat(),
                    "end": dt_util.as_local(f.end)
                    if datetimes
                    else dt_util.as_local(f.end).isoformat(),
                    "value": round(
                        vat_and_fees(f.start, f.eur_per_kwh) * scale, digits
                    ),
                }
                for f in prices
            ]

        midnight = dt_util.start_of_local_day(now)
        return {
            **stats,
            "raw_today": raw_today,
            "raw_tomorrow": raw_tomorrow,
            "today": [item["value"] for item in raw_today],
            "tomorrow": [item["value"] for item in raw_tomorrow],
            "tomorrow_valid": self.has_day(tomorrow),
            "forecast": listed(self.forecast()),
            "forecast_earlier": listed(self.earlier_forecast(midnight)),
            "forecast_source": self.forecaster.name if self.forecaster else None,
        }
