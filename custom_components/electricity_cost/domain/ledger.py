"""The cost of one 15-minute interval, everything included.

``price_interval`` is the single place where meter readings, prices, the
battery and the devices meet. It is a pure function: the same input always
gives the same record, so history can be recalculated whenever a price
period is added or corrected.

All money in a record is in EUR incl. VAT (what you actually pay), except
``spot_excl_vat`` which is kept for reference. Energy is in kWh.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from .battery import BatteryState, step_battery
from .flows import Flows, Meters, split_flows
from .intervals import Interval
from .tariffs import PriceModel


class SolarValuation(StrEnum):
    """What a kWh of own solar energy is worth when it is used or stored."""

    FREE = "free"
    """Solar energy costs nothing."""
    OPPORTUNITY = "opportunity"
    """Solar energy is worth what it would have earned if sold."""


@dataclass(frozen=True, slots=True)
class IntervalInput:
    """Everything known about one interval."""

    interval: Interval
    spot_eur_per_kwh: float
    """Spot price excl. VAT."""
    meters: Meters
    devices_kwh: Mapping[str, float] = field(default_factory=dict)
    """Energy of individually metered devices, by device id."""
    battery_measured_kwh: float | None = None
    """Energy in the battery at the end of the interval, if known."""


@dataclass(frozen=True, slots=True)
class IntervalRecord:
    """Cost and use of one interval. Money in EUR incl. VAT."""

    start_iso: str
    spot_excl_vat: float
    supplier: str | None
    grid_operator: str | None
    buyer: str | None

    # Prices per kWh
    buy_price: float
    sell_price: float
    house_price: float
    """Average cost of a kWh used in the house, from all sources."""

    # Energy
    meters: Meters
    flows: Flows

    # Money
    spot_cost: float
    margin_cost: float
    transfer_cost: float
    tax_cost: float
    supplier_fee: float
    grid_fee: float
    sale_fee: float
    export_revenue: float

    # Battery
    battery_kwh: float
    battery_price: float
    battery_discharged_cost: float

    # Savings compared with a house without solar and battery
    solar_savings: float
    battery_savings: float

    devices_cost: Mapping[str, float]
    untracked_kwh: float
    untracked_cost: float

    @property
    def energy_cost(self) -> float:
        """What the imported energy cost."""
        return self.spot_cost + self.margin_cost + self.transfer_cost + self.tax_cost

    @property
    def fixed_cost(self) -> float:
        """Share of the monthly fees that falls on this interval."""
        return self.supplier_fee + self.grid_fee + self.sale_fee

    @property
    def net_cost(self) -> float:
        """Paid minus earned."""
        return self.energy_cost + self.fixed_cost - self.export_revenue

    @property
    def counterfactual_cost(self) -> float:
        """Energy cost if the whole load had been bought from the grid."""
        return self.flows.load * self.buy_price

    @property
    def savings(self) -> float:
        """Money saved by solar and battery in this interval."""
        return self.counterfactual_cost - (self.energy_cost - self.export_revenue)


def price_interval(
    data: IntervalInput,
    model: PriceModel,
    battery: BatteryState,
    *,
    solar_valuation: SolarValuation = SolarValuation.FREE,
) -> tuple[IntervalRecord, BatteryState]:
    """Price one interval and advance the battery."""
    at = data.interval.start
    buy = model.buy_price(at, data.spot_eur_per_kwh)
    sell = model.sell_price(at, data.spot_eur_per_kwh)
    fees = model.fixed_fees(data.interval)
    parts = buy.parts_incl_vat()
    buy_total = buy.total_incl_vat
    flows = split_flows(data.meters)

    solar_value = (
        max(0.0, sell.net) if solar_valuation is SolarValuation.OPPORTUNITY else 0.0
    )
    step = step_battery(
        battery,
        charged_from_grid_kwh=flows.grid_to_battery,
        grid_price=buy_total,
        charged_from_solar_kwh=flows.solar_to_battery,
        solar_value=solar_value,
        discharged_kwh=data.meters.battery_discharge,
        measured_kwh=data.battery_measured_kwh,
    )
    battery_out_price = step.cost_per_kwh_out

    house_cost = (
        flows.grid_to_house * buy_total
        + flows.solar_to_house * solar_value
        + flows.battery_to_house * battery_out_price
    )
    house_price = house_cost / flows.load if flows.load > 0 else buy_total

    devices_cost = {
        device: max(0.0, kwh) * house_price for device, kwh in data.devices_kwh.items()
    }
    tracked_kwh = sum(max(0.0, kwh) for kwh in data.devices_kwh.values())
    untracked_kwh = max(0.0, flows.load - tracked_kwh)

    imported = data.meters.grid_import
    exported = data.meters.grid_export
    record = IntervalRecord(
        start_iso=at.isoformat(),
        spot_excl_vat=data.spot_eur_per_kwh,
        supplier=buy.supplier,
        grid_operator=buy.grid_operator,
        buyer=sell.buyer,
        buy_price=buy_total,
        sell_price=sell.net,
        house_price=house_price,
        meters=data.meters,
        flows=flows,
        spot_cost=imported * parts["spot"],
        margin_cost=imported * parts["margin"],
        transfer_cost=imported * parts["transfer"],
        tax_cost=imported * parts["tax"],
        supplier_fee=fees.supplier,
        grid_fee=fees.grid,
        sale_fee=fees.sale,
        export_revenue=exported * sell.net,
        battery_kwh=step.state.stored_kwh,
        battery_price=step.state.cost_per_kwh,
        battery_discharged_cost=step.discharged_cost,
        solar_savings=flows.solar_to_house * buy_total + flows.solar_to_grid * sell.net,
        battery_savings=flows.battery_to_house * (buy_total - battery_out_price)
        + flows.battery_to_grid * (sell.net - battery_out_price),
        devices_cost=devices_cost,
        untracked_kwh=untracked_kwh,
        untracked_cost=untracked_kwh * house_price,
    )
    return record, step.state
