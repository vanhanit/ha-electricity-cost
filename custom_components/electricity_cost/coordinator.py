"""Live data of one site for its sensors."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device import async_entity_id_to_device
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .domain.battery import BatteryState
from .domain.day_detail import DayDetail, build_day_detail
from .domain.intervals import (
    INTERVAL,
    Interval,
    floor_interval,
    local_day_bounds,
    month_bounds,
)
from .domain.payback import Payback, payback
from .domain.summary import Summary
from .domain.tariffs import BuyPrice, FixedFees, SellPrice
from .site_ledger import SiteLedger
from .spot_prices import SpotPriceManager

_LOGGER = logging.getLogger(__name__)
UPDATE_INTERVAL = timedelta(minutes=5)


@dataclass(frozen=True, slots=True)
class SiteData:
    """What the sensors show."""

    spot: float | None
    buy: BuyPrice | None
    sell: SellPrice | None
    fees: FixedFees | None
    today: Summary
    month: Summary
    year: Summary
    total: Summary
    battery: BatteryState
    payback: Payback
    last_interval: datetime | None
    waiting_for_price: datetime | None


class SiteCoordinator(DataUpdateCoordinator[SiteData]):
    """Prices new intervals and gathers totals every five minutes."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        ledger: SiteLedger,
        prices: SpotPriceManager,
    ) -> None:
        """Set up for one site."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {ledger.site}",
            update_interval=UPDATE_INTERVAL,
        )
        self.ledger = ledger
        self.prices = prices
        self._catch_up: asyncio.Task[None] | None = None
        self.selected_day: date | None = None
        """The day shown quarter by quarter; None means today."""
        self.day_detail: DayDetail | None = None

    @property
    def shown_day(self) -> date:
        """The day the detail sensor shows."""
        return self.selected_day or dt_util.now().date()

    async def async_select_day(self, day: date | None) -> None:
        """Show ``day`` quarter by quarter (None: today)."""
        self.selected_day = day
        await self._async_load_day()
        self.async_update_listeners()

    async def _async_load_day(self) -> None:
        day = self.shown_day
        tz = dt_util.get_default_time_zone()
        start, end = local_day_bounds(day, tz)
        records = await self.hass.async_add_executor_job(
            self.ledger.db.read, start, end
        )
        names = {}
        for source in self.ledger.meters.devices:
            device = async_entity_id_to_device(self.hass, source)
            state = self.hass.states.get(source)
            if device is not None:
                names[source] = device.name_by_user or device.name or source
            elif state is not None:
                names[source] = state.name
        self.day_detail = build_day_detail(day, records, dt_util.as_local, names)

    async def _async_catch_up(self) -> None:
        """Price old history in the background, then refresh the sensors."""
        try:
            written = await self.ledger.async_catch_up()
            _LOGGER.info("%s: priced %s older intervals", self.ledger.site, written)
        finally:
            self._catch_up = None
        await self.async_request_refresh()

    @callback
    def async_schedule_recalculation(
        self, start: datetime, on_done: Callable[[], None] | None = None
    ) -> None:
        """Price the history again from ``start`` in the background.

        The sensors keep the old totals until each week is priced again.
        """
        self.config_entry.async_create_background_task(
            self.hass,
            self._async_recalculate(start, on_done),
            f"{DOMAIN} recalculate {self.ledger.site}",
        )

    async def _async_recalculate(
        self, start: datetime, on_done: Callable[[], None] | None
    ) -> None:
        written = await self.ledger.async_recalculate(start)
        _LOGGER.info("%s: priced %s intervals again", self.ledger.site, written)
        if on_done is not None:
            on_done()
        await self.async_request_refresh()

    async def _async_update_data(self) -> SiteData:
        now = dt_util.utcnow()
        if not self.ledger.busy:
            # While history is priced again the old records are still shown.
            await self.ledger.async_update(now, max_chunks=1)
        if self.ledger.behind and self._catch_up is None:
            self._catch_up = self.config_entry.async_create_background_task(
                self.hass,
                self._async_catch_up(),
                f"{DOMAIN} catch up {self.ledger.site}",
            )
        db = self.ledger.db
        run = self.hass.async_add_executor_job
        local = dt_util.as_local(now)
        tz = local.tzinfo or dt_util.get_default_time_zone()
        day_start = dt_util.start_of_local_day(local)
        month_start, _ = month_bounds(now, tz)
        year_start = local.replace(
            month=1, day=1, hour=0, minute=0, second=0, microsecond=0
        )
        today = await run(db.summary, day_start, None)
        month = await run(db.summary, month_start, None)
        year = await run(db.summary, year_start, None)
        total = await run(db.summary, None, None)
        battery = await run(db.battery_before, now)
        last = await run(db.last_start)

        model = self.ledger.model.prices
        spot = self.prices.current(now)

        await self._async_load_day()
        quarter = floor_interval(now)
        return SiteData(
            spot=spot,
            buy=model.buy_price(now, spot) if spot is not None else None,
            sell=model.sell_price(now, spot) if spot is not None else None,
            fees=model.fixed_fees(Interval(quarter, quarter + INTERVAL)),
            today=today,
            month=month,
            year=year,
            total=total,
            battery=battery,
            payback=payback(self.ledger.model.investments, total.savings, local.date()),
            last_interval=last,
            waiting_for_price=self.ledger.waiting_for_price,
        )
