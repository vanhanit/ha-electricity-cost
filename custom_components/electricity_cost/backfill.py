"""Fill in old spot prices and price the history they make possible."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
import logging
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .const import CONF_ENTSOE_TOKEN
from .providers.base import PriceProvider
from .providers.elering import AREAS as ELERING_AREAS, EleringProvider
from .providers.entsoe import EntsoeProvider

if TYPE_CHECKING:
    from .coordinator import SiteCoordinator

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BackfillResult:
    """What a backfill did."""

    source: str
    changed: int
    recalculated: bool
    missing_days: list[date]


def history_provider(
    hass: HomeAssistant, coordinator: SiteCoordinator
) -> PriceProvider | None:
    """ENTSO-E if a token is set, else Elering if it covers the area."""
    entry = coordinator.config_entry
    token = entry.options.get(CONF_ENTSOE_TOKEN) or entry.data.get(CONF_ENTSOE_TOKEN)
    session = async_get_clientsession(hass)
    area = coordinator.prices.area
    if token:
        return EntsoeProvider(session, token, area)
    if area in ELERING_AREAS:
        return EleringProvider(session, area)
    return None


async def async_backfill(
    hass: HomeAssistant,
    coordinator: SiteCoordinator,
    provider: PriceProvider,
    start: date,
    end: date,
) -> BackfillResult:
    """Fetch the missing days of ``[start, end)`` and reprice the history.

    Only the span from the first to the last missing day is asked for. If
    older prices arrived than the ledger begins with, the ledger is priced
    again from ``start``.
    """
    manager = coordinator.prices
    tz = dt_util.get_default_time_zone()
    changed = 0
    async with manager.fill_lock:
        missing = manager.store.missing_days(manager.area, start, end, tz)
        if missing:
            changed = await manager.async_fill(
                provider,
                dt_util.start_of_local_day(missing[0]),
                dt_util.start_of_local_day(missing[-1] + timedelta(days=1)),
            )
        missing = manager.store.missing_days(manager.area, start, end, tz)

    ledger = coordinator.ledger
    first = await hass.async_add_executor_job(ledger.db.first_start)
    recalculate = changed > 0 and (
        first is None or first > dt_util.start_of_local_day(start)
    )
    if recalculate:
        await ledger.async_recalculate(dt_util.start_of_local_day(start))
        await ledger.async_catch_up()
        await coordinator.async_request_refresh()
    return BackfillResult(provider.name, changed, recalculate, missing)


async def async_auto_backfill(
    hass: HomeAssistant, coordinator: SiteCoordinator
) -> None:
    """At setup: fill prices from the site's history start, if any are missing."""
    ledger = coordinator.ledger
    if ledger.history_start is None:
        return
    provider = history_provider(hass, coordinator)
    if provider is None:
        return
    start = dt_util.as_local(ledger.history_start).date()
    end = dt_util.now().date()
    try:
        result = await async_backfill(hass, coordinator, provider, start, end)
    except Exception as err:
        _LOGGER.warning(
            "%s: could not fetch old prices from %s: %s",
            ledger.site,
            provider.name,
            err,
        )
        return
    if result.changed:
        _LOGGER.info(
            "%s: %s gave %s old prices; %s days still missing",
            ledger.site,
            result.source,
            result.changed,
            len(result.missing_days),
        )
