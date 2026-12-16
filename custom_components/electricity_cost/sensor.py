"""Sensors of a site: prices now, costs so far, battery and payback."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device import async_entity_id_to_device
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .const import DOMAIN
from .coordinator import SiteCoordinator, SiteData
from .domain.summary import Summary
from .domain.tariffs import incl_vat

EUR = "EUR"
EUR_KWH = "EUR/kWh"
CENTS_KWH = "c/kWh"
# Price lists of today, tomorrow and the forecast: shown, but too big for the
# database.
PRICE_LISTS = frozenset(
    {"raw_today", "raw_tomorrow", "today", "tomorrow", "forecast", "forecast_earlier"}
)
PARALLEL_UPDATES = 0


def _round(value: float | None, digits: int = 5) -> float | None:
    return None if value is None else round(value, digits)


def _summary_attrs(summary: Summary) -> dict[str, Any]:
    return {
        "imported_kwh": round(summary.imported_kwh, 3),
        "exported_kwh": round(summary.exported_kwh, 3),
        "spot_cost": round(summary.spot_cost, 2),
        "margin_cost": round(summary.margin_cost, 2),
        "transfer_cost": round(summary.transfer_cost, 2),
        "tax_cost": round(summary.tax_cost, 2),
        "fixed_cost": round(summary.fixed_cost, 2),
        "export_revenue": round(summary.export_revenue, 2),
        "average_price": _round(summary.avg_price),
        "average_spot_price": _round(summary.avg_spot),
    }


@dataclass(frozen=True, kw_only=True)
class SiteSensorDescription(SensorEntityDescription):
    """How to read one sensor from the site data."""

    value: Callable[[SiteData], float | int | str | None]
    attrs: Callable[[SiteData], dict[str, Any]] | None = None


def _buy_attrs(data: SiteData) -> dict[str, Any]:
    if data.buy is None:
        return {}
    parts = data.buy.parts_incl_vat()
    return {
        **{f"{name}_price": round(value, 5) for name, value in parts.items()},
        "vat_percent": data.buy.vat_percent,
        "supplier": data.buy.supplier,
        "grid_operator": data.buy.grid_operator,
    }


def _payback_attrs(data: SiteData) -> dict[str, Any]:
    p = data.payback
    return {
        "invested": round(p.invested, 2),
        "saved": round(p.saved, 2),
        "remaining": round(p.remaining, 2),
        "saved_per_day": round(p.saved_per_day, 2),
        "days_left": p.days_left,
        "since": p.since.isoformat() if p.since else None,
    }


def _money(
    key: str, value: Callable[[SiteData], float | None], **kw: Any
) -> SiteSensorDescription:
    return SiteSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=EUR,
        suggested_display_precision=2,
        value=lambda data: _round(value(data), 4),
        **kw,
    )


def _price(
    key: str, value: Callable[[SiteData], float | None], **kw: Any
) -> SiteSensorDescription:
    return SiteSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=EUR_KWH,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=4,
        value=value,
        **kw,
    )


def _energy(
    key: str, value: Callable[[SiteData], float | None]
) -> SiteSensorDescription:
    return SiteSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value=value,
    )


SENSORS: tuple[SiteSensorDescription, ...] = (
    _price("spot_price", lambda d: _round(d.spot)),
    _price(
        "buy_price",
        lambda d: _round(d.buy.total_incl_vat if d.buy else None),
        attrs=_buy_attrs,
    ),
    SiteSensorDescription(
        key="buy_price_cents",
        translation_key="buy_price_cents",
        native_unit_of_measurement=CENTS_KWH,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value=lambda d: round(d.buy.total_incl_vat * 100, 3) if d.buy else None,
    ),
    _price("sell_price", lambda d: _round(d.sell.net if d.sell else None)),
    _price(
        "spot_price_incl_vat",
        lambda d: _round(
            incl_vat(d.spot, d.buy.vat_percent)
            if d.buy and d.spot is not None
            else None
        ),
    ),
    _money(
        "cost_today",
        lambda d: d.today.net_cost,
        attrs=lambda d: _summary_attrs(d.today),
    ),
    _money(
        "cost_month",
        lambda d: d.month.net_cost,
        attrs=lambda d: _summary_attrs(d.month),
    ),
    _money(
        "cost_year", lambda d: d.year.net_cost, attrs=lambda d: _summary_attrs(d.year)
    ),
    _price("average_price_today", lambda d: _round(d.today.avg_price)),
    _price("average_price_month", lambda d: _round(d.month.avg_price)),
    _price("average_price_year", lambda d: _round(d.year.avg_price)),
    _energy("energy_today", lambda d: d.today.imported_kwh),
    _energy("energy_month", lambda d: d.month.imported_kwh),
    _money("export_revenue_month", lambda d: d.month.export_revenue),
    _energy("solar_today", lambda d: d.today.solar_kwh),
    _energy("solar_month", lambda d: d.month.solar_kwh),
    _price("battery_price", lambda d: _round(d.battery.cost_per_kwh)),
    _energy("battery_energy", lambda d: d.battery.stored_kwh),
    _money("savings_total", lambda d: d.total.savings),
    SiteSensorDescription(
        key="payback",
        translation_key="payback",
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=1,
        value=lambda d: round(d.payback.percent, 2) if d.payback.invested else None,
        attrs=_payback_attrs,
    ),
    SiteSensorDescription(
        key="last_interval",
        translation_key="last_interval",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda d: d.last_interval,  # type: ignore[arg-type,return-value]
        attrs=lambda d: {
            "waiting_for_price": d.waiting_for_price.isoformat()
            if d.waiting_for_price
            else None
        },
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the sensors of a site."""
    coordinator: SiteCoordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        SiteSensor(coordinator, description) for description in SENSORS
    ]
    entities.append(DayDetailSensor(coordinator))
    for device in coordinator.ledger.meters.devices:
        entities.append(DeviceCostSensor(coordinator, device, "device_cost_today"))
        entities.append(DeviceCostSensor(coordinator, device, "device_cost_month"))
    async_add_entities(entities)


class SiteEntity(CoordinatorEntity[SiteCoordinator]):
    """Common parts of the site's entities."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: SiteCoordinator) -> None:
        """Attach to the site device."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            entry_type=DeviceEntryType.SERVICE,
            translation_key="site",
            translation_placeholders={"site": coordinator.ledger.site},
            manufacturer="Electricity Cost Tracker",
            model=f"Spot area {coordinator.ledger.area}",
        )


class SiteSensor(SiteEntity, SensorEntity):
    """A value of the site."""

    entity_description: SiteSensorDescription
    _unrecorded_attributes = PRICE_LISTS

    def __init__(
        self, coordinator: SiteCoordinator, description: SiteSensorDescription
    ) -> None:
        """Create from a description."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{description.key}"

    @property
    def native_value(self) -> Any:
        """Read the value from the latest data."""
        return self.entity_description.value(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Extra details, if the description has them."""
        data = self.coordinator.data
        attrs = (
            dict(self.entity_description.attrs(data))
            if self.entity_description.attrs
            else {}
        )
        key = self.entity_description.key
        model = self.coordinator.ledger.model.prices
        prices = self.coordinator.prices
        if key == "buy_price":
            attrs |= prices.as_nordpool_attributes(
                lambda at, spot: model.buy_price(at, spot).total_incl_vat
            )
        elif key == "spot_price":
            attrs |= prices.as_nordpool_attributes(lambda _at, spot: spot)
        elif key == "buy_price_cents":
            attrs |= _cents_attrs(self.coordinator, data)
        return attrs or None


def _cents_attrs(coordinator: SiteCoordinator, data: SiteData) -> dict[str, Any]:
    """Return the attributes of the custom Nord Pool integration, in c/kWh.

    Templates and cards written for ``sensor.nordpool`` keep working when
    this sensor takes over its entity ID.
    """
    model = coordinator.ledger.model.prices
    attrs = coordinator.prices.as_nordpool_attributes(
        lambda at, spot: model.buy_price(at, spot).total_incl_vat,
        scale=100,
        datetimes=True,
    )
    extra = None
    if data.buy is not None and data.spot is not None:
        extra = round(
            data.buy.total_incl_vat - incl_vat(data.spot, data.buy.vat_percent), 7
        )
    return {
        **attrs,
        "unit": "kWh",
        "currency": "EUR",
        "region": coordinator.ledger.area,
        "price_in_cents": True,
        "additional_costs_current_hour": extra,
    }


class DayDetailSensor(SiteEntity, SensorEntity):
    """The cost of the chosen day, with every quarter in the attributes."""

    _attr_translation_key = "day_detail"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = EUR
    _attr_suggested_display_precision = 2
    _unrecorded_attributes = frozenset({"quarters", "devices"})

    def __init__(self, coordinator: SiteCoordinator) -> None:
        """Create for a site."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_day_detail"

    @property
    def native_value(self) -> float | None:
        """Net cost of the day."""
        detail = self.coordinator.day_detail
        return round(detail.summary.net_cost, 4) if detail else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Totals and the quarters of the day."""
        detail = self.coordinator.day_detail
        return detail.attributes() if detail else None


class DeviceCostSensor(SensorEntity, CoordinatorEntity[SiteCoordinator]):
    """What a metered device's energy cost, shown on that device."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = EUR
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: SiteCoordinator, source: str, key: str) -> None:
        """Link to the device of the ``source`` energy sensor, if it has one."""
        super().__init__(coordinator)
        self._source = source
        self._key = key
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{key}_{slugify(source)}"
        device = async_entity_id_to_device(coordinator.hass, source)
        if device is not None:
            # Shown on the metered device itself, e.g. "Tvättmaskin".
            self.device_entry = device
            self._attr_translation_key = key
        else:
            # No device of its own: show it on the site, named after the source.
            self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry_id)})
            self._attr_translation_key = f"{key}_named"
            state = coordinator.hass.states.get(source)
            self._attr_translation_placeholders = {
                "device": state.name if state else source
            }

    @property
    def native_value(self) -> float:
        """Cost so far today or this month."""
        data = self.coordinator.data
        summary = data.today if self._key == "device_cost_today" else data.month
        return round(summary.devices_cost.get(self._source, 0.0), 4)
