"""Electricity Cost Tracker: the real cost of electricity, per 15 minutes."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as Date  # "date" is the name of the date platform
import logging
from pathlib import Path
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .backfill import async_auto_backfill
from .config_model import RawItem, build_site_model
from .const import (
    CONF_AREA,
    CONF_BATTERY_CHARGE,
    CONF_BATTERY_DISCHARGE,
    CONF_BATTERY_ENERGY,
    CONF_DEVICES,
    CONF_ENTSOE_TOKEN,
    CONF_GRID_EXPORT,
    CONF_GRID_IMPORT,
    CONF_HISTORY_START,
    CONF_SITE_NAME,
    CONF_SOLAR,
    CONF_SOLAR_VALUATION,
    CONF_VALID_FROM,
    DEFAULT_AREA,
    DOMAIN,
)
from .coordinator import SiteCoordinator
from .domain.ledger import SolarValuation
from .frontend import async_register_card, async_unregister_card
from .ledger_db import LedgerDatabase
from .services import async_setup_services
from .site_ledger import SiteLedger, SiteMeters
from .spot_prices import SpotPriceManager, SpotPriceStore

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.DATE, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type ElectricityCostConfigEntry = ConfigEntry[SiteCoordinator]


@dataclass
class DomainData:
    """Shared by all sites."""

    store: SpotPriceStore
    managers: dict[str, SpotPriceManager] = field(default_factory=dict)
    snapshots: dict[str, dict[str, tuple[str, dict[str, Any]]]] = field(
        default_factory=dict
    )
    pending_recalc: dict[str, Date] = field(default_factory=dict)
    settings: dict[str, dict[str, Any]] = field(default_factory=dict)


async def async_get_domain_data(hass: HomeAssistant) -> DomainData:
    """Shared data, loading the price store the first time."""
    if DOMAIN not in hass.data:
        store = SpotPriceStore(hass)
        await store.async_load()
        hass.data[DOMAIN] = DomainData(store)
    data: DomainData = hass.data[DOMAIN]
    return data


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions and the dashboard card."""
    async_setup_services(hass)
    await async_register_card(hass)
    return True


def _snapshot(entry: ConfigEntry) -> dict[str, tuple[str, dict[str, Any]]]:
    return {
        subentry_id: (sub.subentry_type, dict(sub.data))
        for subentry_id, sub in entry.subentries.items()
    }


def changed_from(
    old: dict[str, tuple[str, dict[str, Any]]],
    new: dict[str, tuple[str, dict[str, Any]]],
) -> Date | None:
    """Earliest start date among added, removed or changed price periods."""
    days = [
        Date.fromisoformat(str(item[1][CONF_VALID_FROM]))
        for key in old.keys() | new.keys()
        if old.get(key) != new.get(key)
        for item in (old.get(key), new.get(key))
        if item is not None and item[1].get(CONF_VALID_FROM)
    ]
    return min(days) if days else None


async def async_setup_entry(
    hass: HomeAssistant, entry: ElectricityCostConfigEntry
) -> bool:
    """Set up a site."""
    shared = await async_get_domain_data(hass)
    conf = {**entry.data, **entry.options}
    area = conf.get(CONF_AREA, DEFAULT_AREA)
    tz = dt_util.get_default_time_zone()

    manager = shared.managers.get(area)
    if manager is None:
        manager = shared.managers[area] = SpotPriceManager(hass, shared.store, area)

    model = build_site_model(
        (RawItem(sub.subentry_type, sub.data) for sub in entry.subentries.values()),
        tz,
    )
    history_start = conf.get(CONF_HISTORY_START)
    db = LedgerDatabase(Path(hass.config.path(DOMAIN, f"{entry.entry_id}.db")))
    await hass.async_add_executor_job(db.open)
    devices = list(conf.get(CONF_DEVICES) or [])
    ledger = SiteLedger(
        hass,
        site=conf[CONF_SITE_NAME],
        area=area,
        meters=SiteMeters(
            grid_import=conf[CONF_GRID_IMPORT],
            grid_export=conf.get(CONF_GRID_EXPORT),
            solar=conf.get(CONF_SOLAR),
            battery_charge=conf.get(CONF_BATTERY_CHARGE),
            battery_discharge=conf.get(CONF_BATTERY_DISCHARGE),
            battery_energy=conf.get(CONF_BATTERY_ENERGY),
            devices=tuple(devices),
        ),
        model=model,
        db=db,
        prices=shared.store,
        history_start=dt_util.start_of_local_day(Date.fromisoformat(history_start))
        if history_start
        else None,
        solar_valuation=SolarValuation(
            conf.get(CONF_SOLAR_VALUATION, SolarValuation.FREE)
        ),
        device_names={
            d: (state.name if (state := hass.states.get(d)) else d) for d in devices
        },
    )

    # Kept until the recalculation is done, so a reload meanwhile resumes it.
    pending = shared.pending_recalc.get(entry.entry_id)
    shared.snapshots[entry.entry_id] = _snapshot(entry)
    shared.settings[entry.entry_id] = _settings(entry)

    coordinator = SiteCoordinator(hass, entry, ledger, manager)
    entry.runtime_data = coordinator

    if not manager.has_listeners:
        await manager.async_refresh()
        manager.async_start_forecast()

    @callback
    def _prices_changed() -> None:
        hass.async_create_task(coordinator.async_request_refresh())

    entry.async_on_unload(manager.async_add_listener(_prices_changed))
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))

    await coordinator.async_config_entry_first_refresh()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if pending is not None:
        _LOGGER.info(
            "%s: price periods changed, recalculating from %s", ledger.site, pending
        )

        @callback
        def _recalculated() -> None:
            if shared.pending_recalc.get(entry.entry_id) == pending:
                del shared.pending_recalc[entry.entry_id]

        coordinator.async_schedule_recalculation(
            dt_util.start_of_local_day(max(pending, Date(1970, 1, 2))),
            on_done=_recalculated,
        )
    entry.async_create_background_task(
        hass,
        async_auto_backfill(hass, coordinator),
        f"{DOMAIN} backfill {ledger.site}",
    )
    return True


def _settings(entry: ConfigEntry) -> dict[str, Any]:
    """Return the settings that change how history is priced (not the token)."""
    conf = {**entry.data, **entry.options}
    conf.pop(CONF_ENTSOE_TOKEN, None)
    return conf


async def _async_entry_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload; recalculate history if price periods or meters changed."""
    shared: DomainData = hass.data[DOMAIN]
    since = changed_from(shared.snapshots.get(entry.entry_id, {}), _snapshot(entry))
    if shared.settings.get(entry.entry_id, {}) != _settings(entry):
        # Other meters or devices: everything is priced again.
        since = Date.min
    if since is not None:
        previous = shared.pending_recalc.get(entry.entry_id)
        shared.pending_recalc[entry.entry_id] = (
            min(since, previous) if previous else since
        )
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(
    hass: HomeAssistant, entry: ElectricityCostConfigEntry
) -> bool:
    """Unload a site; stop fetching prices when no site needs the area."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        shared: DomainData = hass.data[DOMAIN]
        manager = entry.runtime_data.prices
        # The site's own listener is removed right after this returns.
        if manager.listener_count <= 1:
            manager.async_stop()
            shared.managers.pop(manager.area, None)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the site's ledger file, and the card with the last site."""
    path = Path(hass.config.path(DOMAIN, f"{entry.entry_id}.db"))
    if not [
        other
        for other in hass.config_entries.async_entries(DOMAIN)
        if other.entry_id != entry.entry_id
    ]:
        await async_unregister_card(hass)

    def _remove() -> None:
        for suffix in ("", "-wal", "-shm"):
            path.with_name(path.name + suffix).unlink(missing_ok=True)

    await hass.async_add_executor_job(_remove)
