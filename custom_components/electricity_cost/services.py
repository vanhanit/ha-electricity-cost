"""Actions: recalculate, summaries for drill-down, prices and backfill."""

from __future__ import annotations

from bisect import bisect_left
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
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .backfill import async_backfill, history_provider
from .const import (
    DOMAIN,
    SERVICE_BACKFILL_FORECAST,
    SERVICE_BACKFILL_PRICES,
    SERVICE_GET_PRICES,
    SERVICE_GET_SUMMARY,
    SERVICE_RECALCULATE,
)
from .domain.summary import (
    Period,
    SpotComparison,
    Summary,
    day_weighted_spot,
    period_start,
)
from .providers.base import AuthenticationError, ProviderError

ATTR_ENTRY = "config_entry_id"
ATTR_START = "start"
ATTR_END = "end"
ATTR_PERIOD = "period"
ATTR_FORECAST = "forecast"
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
ATTR_DAYS = "days"
FORECAST_BACKFILL_SCHEMA = vol.Schema(
    {**_ENTRY, vol.Optional(ATTR_DAYS, default=62): vol.All(int, vol.Range(1, 62))}
)
PRICES_SCHEMA = vol.Schema(
    {
        **_ENTRY,
        vol.Required(ATTR_START): cv.date,
        vol.Optional(ATTR_END): cv.date,
        vol.Optional(ATTR_FORECAST, default=False): cv.boolean,
    }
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


def _spot_dict(comparison: SpotComparison) -> dict[str, float | None]:
    """Return a consumer's spot price and its day-weighted average, rounded."""

    def r(value: float | None, digits: int) -> float | None:
        return None if value is None else round(value, digits)

    return {
        "kwh": r(comparison.kwh, 3),
        "average_spot_price": r(comparison.average_spot, 5),
        "market_spot_price_day_weighted": r(comparison.reference, 5),
    }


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
        "market_spot_price": r(summary.market_spot, 5),
        "market_spot_price_day_weighted": r(summary.day_weighted_spot, 5),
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
    tz = dt_util.get_default_time_zone()
    points = await hass.async_add_executor_job(
        db.spot_points, _local_start(start), _local_start(end)
    )
    moments = [point[0] for point in points]

    def weighted(first: datetime, last: datetime) -> float | None:
        """Day-weighted spot of the points in ``[first, last)``."""
        low = bisect_left(moments, first)
        high = bisect_left(moments, last)
        return day_weighted_spot(points[low:high], tz)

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
        length = timedelta(hours=1) if period_name == "hour" else timedelta(minutes=15)
        for key in sorted(buckets):
            first = datetime.fromisoformat(key)
            buckets[key].day_weighted_spot = weighted(first, first + length)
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
            summary.day_weighted_spot = weighted(
                _local_start(max(bucket, start)), _local_start(min(following, end))
            )
            if summary.intervals:
                rows.append(summary_dict(summary))
            bucket = following

    total = await hass.async_add_executor_job(
        db.summary, _local_start(start), _local_start(end)
    )
    total.start = start
    total.day_weighted_spot = day_weighted_spot(points, tz)
    consumers = await hass.async_add_executor_job(
        db.consumer_spot, _local_start(start), _local_start(end), tz
    )
    totals = summary_dict(total)
    totals["devices_spot"] = {
        device: _spot_dict(comparison)
        for device, comparison in consumers.items()
        if device is not None
    }
    untracked = consumers.get(None)
    totals["untracked_spot"] = _spot_dict(untracked) if untracked else None
    return {
        "site": coordinator.ledger.site,
        "period": period_name,
        "rows": rows,
        "total": totals,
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
    response: dict[str, Any] = {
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
    if call.data[ATTR_FORECAST]:
        response["forecast_source"] = (
            coordinator.prices.forecaster.name
            if coordinator.prices.forecaster
            else None
        )
        response["forecast"] = [
            {
                "start": dt_util.as_local(f.start).isoformat(),
                "end": dt_util.as_local(f.end).isoformat(),
                "spot": round(f.eur_per_kwh, 5),
                "buy": round(model.buy_price(f.start, f.eur_per_kwh).total_incl_vat, 5),
            }
            for f in coordinator.prices.forecast()
        ]
    return response


async def _async_backfill(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    coordinator = _coordinator(hass, call)
    provider = history_provider(hass, coordinator)
    if provider is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_history_source"
        )
    start, end = _range(call)
    try:
        result = await async_backfill(hass, coordinator, provider, start, end)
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
    return {
        "source": result.source,
        "changed": result.changed,
        "recalculated": result.recalculated,
        "missing_days": [day.isoformat() for day in result.missing_days],
    }


async def _async_backfill_forecast(
    hass: HomeAssistant, call: ServiceCall
) -> ServiceResponse:
    coordinator = _coordinator(hass, call)
    if coordinator.prices.forecaster is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_forecast"
        )
    try:
        result = await coordinator.prices.async_backfill_forecast(call.data[ATTR_DAYS])
    except ProviderError as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="provider_error",
            translation_placeholders={"error": str(err)},
        ) from err
    return dict(result)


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
        (
            SERVICE_BACKFILL_FORECAST,
            _async_backfill_forecast,
            FORECAST_BACKFILL_SCHEMA,
            SupportsResponse.OPTIONAL,
        ),
    ):
        hass.services.async_register(
            DOMAIN, name, wrap(handler), schema=schema, supports_response=response
        )
