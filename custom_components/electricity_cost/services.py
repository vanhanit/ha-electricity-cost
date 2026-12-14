"""Actions: recalculate, summaries for drill-down, prices and backfill."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .const import (
    CONF_ENTSOE_TOKEN,
    DOMAIN,
    SERVICE_BACKFILL_PRICES,
    SERVICE_GET_PRICES,
    SERVICE_GET_SUMMARY,
    SERVICE_RECALCULATE,
)
from .domain.intervals import floor_interval
from .domain.summary import Period, Summary, period_start
from .providers.base import AuthenticationError, ProviderError
from .providers.entsoe import EntsoeProvider

ATTR_ENTRY = "config_entry_id"
ATTR_START = "start"
ATTR_END = "end"
ATTR_PERIOD = "period"
PERIODS = ["quarter", "hour", *[p.value for p in Period]]
MAX_FINE_DAYS = 62

_ENTRY: dict[vol.Marker, Any] = {vol.Required(ATTR_ENTRY): cv.string}
RECALCULATE_SCHEMA = vol.Schema({**_ENTRY, vol.Required(ATTR_START): cv.date})
SUMMARY_SCHEMA = vol.Schema(
    {
        **_ENTRY,
        vol.Required(ATTR_START): cv.date,
        vol.Optional(ATTR_END): cv.date,
        vol.Optional(ATTR_PERIOD, default="day"): vol.In(PERIODS),
    }
)
PRICES_SCHEMA = vol.Schema(
    {**_ENTRY, vol.Required(ATTR_START): cv.date, vol.Optional(ATTR_END): cv.date}
)


def _coordinator(hass: HomeAssistant, call: ServiceCall) -> Any:
    entry = hass.config_entries.async_get_entry(call.data[ATTR_ENTRY])
    if entry is None or entry.domain != DOMAIN:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="unknown_entry"
        )
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="entry_not_loaded"
        )
    return entry.runtime_data


def _local_start(day: date) -> datetime:
    return dt_util.start_of_local_day(day)


def _range(call: ServiceCall) -> tuple[date, date]:
    start: date = call.data[ATTR_START]
    end: date = call.data.get(ATTR_END) or dt_util.now().date() + timedelta(days=1)
    if end <= start:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="end_before_start"
        )
    return start, end


def summary_dict(summary: Summary) -> dict[str, Any]:
    """Convert a summary to plain numbers, rounded for display."""

    def r(value: float | None, digits: int = 4) -> float | None:
        return None if value is None else round(value, digits)

    return {
        "start": summary.start.isoformat() if summary.start else None,
        "intervals": summary.intervals,
        "imported_kwh": r(summary.imported_kwh, 3),
        "exported_kwh": r(summary.exported_kwh, 3),
        "load_kwh": r(summary.load_kwh, 3),
        "solar_kwh": r(summary.solar_kwh, 3),
        "solar_to_house_kwh": r(summary.solar_to_house_kwh, 3),
        "solar_to_battery_kwh": r(summary.solar_to_battery_kwh, 3),
        "solar_to_grid_kwh": r(summary.solar_to_grid_kwh, 3),
        "spot_cost": r(summary.spot_cost),
        "margin_cost": r(summary.margin_cost),
        "transfer_cost": r(summary.transfer_cost),
        "tax_cost": r(summary.tax_cost),
        "energy_cost": r(summary.energy_cost),
        "fixed_cost": r(summary.fixed_cost),
        "export_revenue": r(summary.export_revenue),
        "net_cost": r(summary.net_cost),
        "savings": r(summary.savings),
        "average_price": r(summary.avg_price, 5),
        "average_energy_price": r(summary.avg_energy_price, 5),
        "average_spot_price": r(summary.avg_spot, 5),
        "devices_cost": {k: round(v, 4) for k, v in summary.devices_cost.items()},
        "untracked_cost": r(summary.untracked_cost),
    }


def _next_bucket(day: date, period: Period) -> date:
    if period is Period.DAY:
        return day + timedelta(days=1)
    if period is Period.WEEK:
        return day + timedelta(days=7)
    if period is Period.MONTH:
        return (day.replace(day=1) + timedelta(days=32)).replace(day=1)
    return day.replace(year=day.year + 1, month=1, day=1)


async def _async_summary(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    coordinator = _coordinator(hass, call)
    db = coordinator.ledger.db
    start, end = _range(call)
    period_name: str = call.data[ATTR_PERIOD]
    rows: list[dict[str, Any]] = []

    if period_name in ("quarter", "hour"):
        if (end - start).days > MAX_FINE_DAYS:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="range_too_long"
            )
        records = await hass.async_add_executor_job(
            db.read, _local_start(start), _local_start(end)
        )
        buckets: dict[str, Summary] = defaultdict(Summary)
        for record in records:
            moment = dt_util.as_local(datetime.fromisoformat(record.start_iso))
            if period_name == "hour":
                moment = moment.replace(minute=0)
            buckets[moment.isoformat()].add(record)
        for key in sorted(buckets):
            row = summary_dict(buckets[key])
            row["start"] = key
            if period_name == "quarter":
                row["spot_price"] = buckets[key].avg_spot
            rows.append(row)
    else:
        period = Period(period_name)
        bucket = period_start(start, period)
        while bucket < end:
            following = _next_bucket(bucket, period)
            summary = await hass.async_add_executor_job(
                db.summary,
                _local_start(max(bucket, start)),
                _local_start(min(following, end)),
            )
            summary.start = bucket
            if summary.intervals:
                rows.append(summary_dict(summary))
            bucket = following

    total = await hass.async_add_executor_job(
        db.summary, _local_start(start), _local_start(end)
    )
    total.start = start
    return {
        "site": coordinator.ledger.site,
        "period": period_name,
        "rows": rows,
        "total": summary_dict(total),
    }


async def _async_recalculate(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    coordinator = _coordinator(hass, call)
    written = await coordinator.ledger.async_recalculate(
        _local_start(call.data[ATTR_START])
    )
    if coordinator.ledger.behind:
        await coordinator.ledger.async_catch_up()
    await coordinator.async_request_refresh()
    return {"intervals": written}


async def _async_recalculate_all(coordinator: Any, start: datetime) -> None:
    await coordinator.ledger.async_recalculate(start)
    await coordinator.ledger.async_catch_up()
    await coordinator.async_request_refresh()


async def _async_get_prices(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    coordinator = _coordinator(hass, call)
    start, end = _range(call)
    if (end - start).days > MAX_FINE_DAYS:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="range_too_long"
        )
    model = coordinator.ledger.model.prices
    points = coordinator.prices.store.range(
        coordinator.prices.area, _local_start(start), _local_start(end)
    )
    return {
        "area": coordinator.prices.area,
        "prices": [
            {
                "start": dt_util.as_local(p.start).isoformat(),
                "spot": round(p.eur_per_kwh, 5),
                "buy": round(model.buy_price(p.start, p.eur_per_kwh).total_incl_vat, 5),
                "sell": round(model.sell_price(p.start, p.eur_per_kwh).net, 5),
            }
            for p in points
        ],
    }


async def _async_backfill(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    coordinator = _coordinator(hass, call)
    entry = coordinator.config_entry
    token = entry.options.get(CONF_ENTSOE_TOKEN) or entry.data.get(CONF_ENTSOE_TOKEN)
    if not token:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_entsoe_token"
        )
    start, end = _range(call)
    provider = EntsoeProvider(
        async_get_clientsession(hass), token, coordinator.prices.area
    )
    try:
        changed = await coordinator.prices.async_fill(
            provider, _local_start(start), floor_interval(_local_start(end))
        )
    except AuthenticationError as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="entsoe_auth"
        ) from err
    except ProviderError as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="provider_error",
            translation_placeholders={"error": str(err)},
        ) from err
    first = await hass.async_add_executor_job(coordinator.ledger.db.first_start)
    recalculate = changed > 0 and (first is None or first > _local_start(start))
    if recalculate:
        # Older prices exist now: price the history that could not be priced.
        entry.async_create_background_task(
            hass,
            _async_recalculate_all(coordinator, _local_start(start)),
            f"{DOMAIN} recalculate {coordinator.ledger.site}",
        )
    tz = dt_util.get_default_time_zone()
    missing = coordinator.prices.store.missing_days(
        coordinator.prices.area, start, end, tz
    )
    return {
        "changed": changed,
        "recalculating": recalculate,
        "missing_days": [day.isoformat() for day in missing],
    }


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions (once)."""

    def wrap(handler: Any) -> Any:
        async def _call(call: ServiceCall) -> ServiceResponse:
            return await handler(hass, call)  # type: ignore[no-any-return]

        return _call

    for name, handler, schema, response in (
        (
            SERVICE_RECALCULATE,
            _async_recalculate,
            RECALCULATE_SCHEMA,
            SupportsResponse.OPTIONAL,
        ),
        (SERVICE_GET_SUMMARY, _async_summary, SUMMARY_SCHEMA, SupportsResponse.ONLY),
        (SERVICE_GET_PRICES, _async_get_prices, PRICES_SCHEMA, SupportsResponse.ONLY),
        (
            SERVICE_BACKFILL_PRICES,
            _async_backfill,
            PRICES_SCHEMA,
            SupportsResponse.OPTIONAL,
        ),
    ):
        hass.services.async_register(
            DOMAIN, name, wrap(handler), schema=schema, supports_response=response
        )
