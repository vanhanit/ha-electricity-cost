"""Keeps one site's ledger and statistics up to date.

Each run prices the intervals that finished since the last run. It stops at
the first interval without a spot price, so nothing is priced wrongly; that
interval is retried when prices arrive. A recalculation prices the ledger
again from a date, a week at a time, and swaps each week in one transaction,
which is how corrected or newly added price periods reach the history while
the sensors keep showing the old totals until the new ones are ready.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import async_add_external_statistics
from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import get_instance
from homeassistant.util import dt as dt_util, slugify

from .config_model import SiteModel
from .const import DOMAIN
from .domain.battery import BatteryState
from .domain.flows import Meters
from .domain.intervals import INTERVAL, Interval, floor_interval, iter_intervals
from .domain.ledger import IntervalInput, IntervalRecord, SolarValuation, price_interval
from .ledger_db import ENERGY_COST, FIXED_COST, SAVINGS, LedgerDatabase
from .meters import async_energy_by_quarter
from .spot_prices import SpotPriceStore

_LOGGER = logging.getLogger(__name__)
CHUNK = timedelta(days=7)
SETTLE = timedelta(minutes=10)
"""How long after an interval ends before its 5-minute statistics exist."""
RECHECK = timedelta(hours=2)
"""Recent intervals are priced again on every run: a meter's hourly
statistics arrive after the hour, and fill gaps in its 5-minute data."""

MONEY = {
    "net_cost": f"{ENERGY_COST} + {FIXED_COST} - export_revenue",
    "energy_cost": ENERGY_COST,
    "spot_cost": "spot_cost",
    "margin_cost": "margin_cost",
    "transfer_cost": "transfer_cost",
    "tax_cost": "tax_cost",
    "fixed_cost": FIXED_COST,
    "export_revenue": "export_revenue",
    "savings": SAVINGS,
    "untracked_cost": "untracked_cost",
}
ENERGY = {
    "grid_import": "m_grid_import",
    "grid_export": "m_grid_export",
    "load": "f_load",
    "solar": "f_solar_to_house + f_solar_to_battery + f_solar_to_grid",
    "solar_to_house": "f_solar_to_house",
    "solar_to_battery": "f_solar_to_battery",
    "solar_to_grid": "f_solar_to_grid",
    "battery_to_house": "f_battery_to_house",
    "untracked": "untracked_kwh",
}


STATISTIC_NAMES = {
    "sv": {
        "net_cost": "Nettokostnad",
        "energy_cost": "Energikostnad",
        "spot_cost": "Spotpris",
        "margin_cost": "Påslag",
        "transfer_cost": "Överföring",
        "tax_cost": "Elskatt",
        "fixed_cost": "Fasta avgifter",
        "export_revenue": "Intäkt såld el",
        "savings": "Besparing",
        "untracked_cost": "Övrig förbrukning kostnad",
        "grid_import_kwh": "Köpt el",
        "grid_export_kwh": "Såld el",
        "load_kwh": "Förbrukning",
        "solar_kwh": "Solproduktion",
        "solar_to_house_kwh": "Sol till huset",
        "solar_to_battery_kwh": "Sol till batteri",
        "solar_to_grid_kwh": "Sol till nätet",
        "battery_to_house_kwh": "Batteri till huset",
        "untracked_kwh": "Övrig förbrukning",
    }
}


@dataclass(frozen=True, slots=True)
class SiteMeters:
    """Entity ids of a site's meters (energy, cumulative)."""

    grid_import: str
    grid_export: str | None = None
    solar: str | None = None
    battery_charge: str | None = None
    battery_discharge: str | None = None
    battery_energy: str | None = None
    devices: Sequence[str] = field(default_factory=tuple)

    def all(self) -> list[str]:
        """Every cumulative energy meter."""
        ids = [
            self.grid_import,
            self.grid_export,
            self.solar,
            self.battery_charge,
            self.battery_discharge,
            *self.devices,
        ]
        return [entity_id for entity_id in ids if entity_id]


class SiteLedger:
    """Prices intervals of one site and publishes statistics."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        site: str,
        area: str,
        meters: SiteMeters,
        model: SiteModel,
        db: LedgerDatabase,
        prices: SpotPriceStore,
        history_start: datetime | None,
        solar_valuation: SolarValuation,
        device_names: dict[str, str] | None = None,
    ) -> None:
        """Wire the ledger; nothing runs until ``async_update``."""
        self.hass = hass
        self.site = site
        self.slug = slugify(site)
        self.area = area
        self.meters = meters
        self.model = model
        self.db = db
        self.prices = prices
        self.history_start = history_start
        self.solar_valuation = solar_valuation
        self.device_names = device_names or {}
        self.waiting_for_price: datetime | None = None
        self.behind = False
        self._lock = asyncio.Lock()
        self._scanned_until: datetime | None = None
        """Where pricing has looked: weeks without meter data are not
        looked at again, so a gap in the readings is stepped over."""

    async def _run[R](self, func: Callable[..., R], *args: Any) -> R:
        return await self.hass.async_add_executor_job(func, *args)

    def _origin(self) -> datetime | None:
        """Return the earliest interval that can be priced."""
        first_price = self.prices.first(self.area)
        candidates = [moment for moment in (self.history_start, first_price) if moment]
        return floor_interval(max(candidates)) if candidates else None

    @property
    def busy(self) -> bool:
        """Whether pricing is running (a recalculation can take minutes)."""
        return self._lock.locked()

    async def async_start_point(self) -> datetime | None:
        """Where pricing continues: after the last record, or the history start."""
        last = await self._run(self.db.last_start)
        start = last + INTERVAL if last is not None else self._origin()
        if start is not None and self._scanned_until is not None:
            return max(start, self._scanned_until)
        return start

    async def async_update(
        self, now: datetime | None = None, *, max_chunks: int | None = None
    ) -> int:
        """Price finished intervals; return how many were written.

        With ``max_chunks`` at most that many weeks are priced; ``behind``
        then tells whether more is left.
        """
        async with self._lock:
            end = floor_interval((now or dt_util.utcnow()) - SETTLE)
            await self._async_recheck(end)
            start = await self.async_start_point()
            written = 0
            chunks = 0
            while start is not None and start < end:
                if max_chunks is not None and chunks >= max_chunks:
                    break
                chunk_end = min(end, start + CHUNK)
                count, stopped_at = await self._async_price_range(start, chunk_end)
                written += count
                chunks += 1
                if stopped_at is not None:
                    self._scanned_until = stopped_at
                    start = None
                    break
                self._scanned_until = start = chunk_end
            self.behind = start is not None and start < end
            return written

    async def _async_recheck(self, end: datetime) -> None:
        """Price the intervals of the last two hours again, if the ledger is current."""
        last = await self._run(self.db.last_start)
        window = end - RECHECK
        if last is None or last < window:
            return
        origin = self._origin()
        if origin is not None:
            window = max(window, origin)
        _, stopped_at = await self._async_price_range(
            window, last + INTERVAL, replace=True
        )
        if stopped_at is None:
            await self._async_publish_statistics(window)

    async def async_recalculate(self, start: datetime) -> int:
        """Price the ledger again from ``start``; return how many were written.

        Old records stay readable until their week has been priced again.
        """
        async with self._lock:
            written = await self._async_reprice(floor_interval(start))
            self._scanned_until = None
        return written + await self.async_update()

    async def _async_reprice(self, start: datetime) -> int:
        first = await self._run(self.db.first_start)
        last = await self._run(self.db.last_start)
        if first is None or last is None:
            return 0
        # Older days than the ledger holds are priced if prices now reach
        # them; days before a later history start are dropped.
        origin = self._origin() or first
        begin = max(start, origin)
        publish_from = begin
        if first < origin <= last and start < origin:
            await self._run(self.db.replace_range, first, origin, [])
            publish_from = first
        end = last + INTERVAL
        written = 0
        while begin < end:
            chunk_end = min(end, begin + CHUNK)
            count, stopped_at = await self._async_price_range(
                begin, chunk_end, replace=True
            )
            written += count
            if stopped_at is not None:
                # Prices are missing from here on: price the rest when they come.
                await self._run(self.db.delete_from, stopped_at)
                break
            begin = chunk_end
        await self._async_publish_statistics(publish_from)
        return written

    async def async_catch_up(self) -> int:
        """Price everything that is left, a week at a time."""
        written = 0
        self.behind = True
        while self.behind:
            written += await self.async_update(max_chunks=1)
        return written

    async def _async_price_range(
        self, start: datetime, end: datetime, *, replace: bool = False
    ) -> tuple[int, datetime | None]:
        """Price ``[start, end)``; with ``replace`` its old records are swapped.

        Statistics are published here for new intervals only; a recalculation
        publishes once when it is done.
        """
        energy = await async_energy_by_quarter(self.hass, self.meters.all(), start, end)
        battery_levels = await self._async_battery_levels(start, end)
        battery: BatteryState = await self._run(self.db.battery_before, start)
        imports = energy.get(self.meters.grid_import, {})

        def kwh(entity_id: str | None, moment: datetime) -> float:
            return energy.get(entity_id, {}).get(moment, 0.0) if entity_id else 0.0

        records: list[IntervalRecord] = []
        stopped_at: datetime | None = None
        for moment in iter_intervals(start, end):
            if moment not in imports:
                continue  # meter offline or no statistics: nothing to price
            spot = self.prices.get(self.area, moment)
            if spot is None:
                stopped_at = moment
                break
            data = IntervalInput(
                interval=Interval(moment, moment + INTERVAL),
                spot_eur_per_kwh=spot,
                meters=Meters(
                    grid_import=imports[moment],
                    grid_export=kwh(self.meters.grid_export, moment),
                    solar=kwh(self.meters.solar, moment),
                    battery_charge=kwh(self.meters.battery_charge, moment),
                    battery_discharge=kwh(self.meters.battery_discharge, moment),
                ),
                devices_kwh={
                    device: energy[device][moment]
                    for device in self.meters.devices
                    if moment in energy.get(device, {})
                },
                battery_measured_kwh=battery_levels.get(moment + INTERVAL),
            )
            record, battery = price_interval(
                data, self.model.prices, battery, solar_valuation=self.solar_valuation
            )
            records.append(record)

        if stopped_at != self.waiting_for_price:
            if stopped_at is not None:
                _LOGGER.info(
                    "%s: waiting for the spot price of %s", self.site, stopped_at
                )
            self.waiting_for_price = stopped_at
        if replace:
            written = await self._run(
                self.db.replace_range, start, stopped_at or end, records
            )
        else:
            written = await self._run(self.db.write, records)
        if written and not replace:
            await self._async_publish_statistics(
                datetime.fromisoformat(records[0].start_iso)
            )
        return written, stopped_at

    async def _async_battery_levels(
        self, start: datetime, end: datetime
    ) -> dict[datetime, float]:
        """Measured battery energy at quarter boundaries (kWh), if configured."""
        if not self.meters.battery_energy:
            return {}
        from homeassistant.components.recorder.statistics import (  # noqa: PLC0415
            statistics_during_period,
        )

        rows = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            start,
            end + INTERVAL,
            {self.meters.battery_energy},
            "5minute",
            {"energy": "kWh"},
            {"mean"},
        )
        levels: dict[datetime, float] = {}
        for row in rows.get(self.meters.battery_energy, []):
            moment = dt_util.utc_from_timestamp(float(row["start"])) + timedelta(
                minutes=5
            )
            mean = row.get("mean")
            if moment == floor_interval(moment) and mean is not None:
                levels[moment] = float(mean)
        return levels

    def statistic_id(self, metric: str) -> str:
        """External statistic id, e.g. ``electricity_cost:hemma_net_cost``."""
        return f"{DOMAIN}:{self.slug}_{metric}"

    async def _async_publish_statistics(self, start: datetime) -> None:
        """Write hourly cumulative statistics from the hour of ``start`` on."""
        hour = start.replace(minute=0, second=0, microsecond=0)
        columns = {**MONEY, **{f"{k}_energy": v for k, v in ENERGY.items()}}
        before, hours = await self._run(self.db.hourly_sums, hour, columns)
        for name in columns:
            is_energy = name.endswith("_energy")
            metric = name.removesuffix("_energy") if is_energy else name
            self._add_statistics(
                metric if not is_energy else f"{metric}_kwh",
                "kWh" if is_energy else "EUR",
                before[name],
                [(h, values[name]) for h, values in hours],
            )
        dev_before, dev_hours = await self._run(self.db.device_hourly_sums, hour)
        for device in self.meters.devices:
            self._add_statistics(
                f"device_{slugify(device)}_cost",
                "EUR",
                dev_before.get(device, 0.0),
                [(h, values.get(device, 0.0)) for h, values in dev_hours],
                name=self.device_names.get(device, device),
            )

    def _add_statistics(
        self,
        metric: str,
        unit: str,
        total_before: float,
        hours: list[tuple[str, float]],
        name: str | None = None,
    ) -> None:
        if not hours:
            return
        total = total_before
        rows: list[StatisticData] = []
        for hour_key, value in hours:
            total += value
            rows.append(
                StatisticData(
                    start=datetime.fromisoformat(f"{hour_key}:00:00+00:00"),
                    state=value,
                    sum=total,
                )
            )
        names = STATISTIC_NAMES.get(self.hass.config.language, {})
        label = name or names.get(metric) or metric.replace("_", " ")
        metadata = StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=f"{self.site} {label}",
            source=DOMAIN,
            statistic_id=self.statistic_id(metric),
            unit_class="energy" if unit == "kWh" else None,
            unit_of_measurement=unit,
        )
        async_add_external_statistics(self.hass, metadata, rows)
