"""Contracts, tariffs and taxes, and the price they give at a moment.

Stored amounts exclude VAT. Values entered including VAT are converted when
they are entered (see :func:`excl_vat`). VAT is added when prices are
calculated, using the VAT rate valid at that moment.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, tzinfo
from enum import StrEnum

from .intervals import Interval, month_bounds
from .periods import PeriodList


class Pricing(StrEnum):
    """How the energy price of a contract is set."""

    SPOT = "spot"
    FIXED = "fixed"


def excl_vat(amount: float, vat_percent: float) -> float:
    """Remove VAT from an amount."""
    return amount / (1 + vat_percent / 100)


def incl_vat(amount: float, vat_percent: float) -> float:
    """Add VAT to an amount."""
    return amount * (1 + vat_percent / 100)


@dataclass(frozen=True, slots=True)
class VatRate:
    """VAT percentage on electricity from a date."""

    valid_from: date
    percent: float
    valid_until: date | None = None


@dataclass(frozen=True, slots=True)
class ElectricityTax:
    """Electricity tax (incl. security of supply fee) per kWh, excl. VAT."""

    valid_from: date
    eur_per_kwh: float
    name: str = ""
    valid_until: date | None = None


@dataclass(frozen=True, slots=True)
class SupplyContract:
    """Contract with the company that sells you electricity."""

    valid_from: date
    supplier: str
    pricing: Pricing = Pricing.SPOT
    margin_eur_per_kwh: float = 0.0
    fixed_eur_per_kwh: float = 0.0
    monthly_fee_eur: float = 0.0
    valid_until: date | None = None
    note: str = ""

    def energy_price(self, spot_eur_per_kwh: float) -> tuple[float, float]:
        """Return (spot part, margin part) of the energy price, excl. VAT."""
        if self.pricing is Pricing.FIXED:
            return self.fixed_eur_per_kwh, 0.0
        return spot_eur_per_kwh, self.margin_eur_per_kwh


@dataclass(frozen=True, slots=True)
class GridTariff:
    """Grid operator's distribution tariff (transfer) for the connection."""

    valid_from: date
    operator: str
    product: str
    transfer_eur_per_kwh: float
    monthly_fee_eur: float
    production_transfer_eur_per_kwh: float = 0.0
    valid_until: date | None = None
    note: str = ""


@dataclass(frozen=True, slots=True)
class SaleContract:
    """Contract with the company that buys your surplus electricity."""

    valid_from: date
    buyer: str
    pricing: Pricing = Pricing.SPOT
    margin_eur_per_kwh: float = 0.0
    fixed_eur_per_kwh: float = 0.0
    monthly_fee_eur: float = 0.0
    valid_until: date | None = None
    note: str = ""

    def energy_price(self, spot_eur_per_kwh: float) -> float:
        """Price paid to you per kWh (spot minus margin, or fixed)."""
        if self.pricing is Pricing.FIXED:
            return self.fixed_eur_per_kwh
        return spot_eur_per_kwh - self.margin_eur_per_kwh


@dataclass(frozen=True, slots=True)
class BuyPrice:
    """Price of one kWh bought from the grid, split by part. Excl. VAT."""

    spot: float
    margin: float
    transfer: float
    tax: float
    vat_percent: float
    supplier: str | None
    grid_operator: str | None

    @property
    def total(self) -> float:
        """Sum of the parts, excl. VAT."""
        return self.spot + self.margin + self.transfer + self.tax

    @property
    def total_incl_vat(self) -> float:
        """Sum of the parts, incl. VAT."""
        return incl_vat(self.total, self.vat_percent)

    def parts_incl_vat(self) -> dict[str, float]:
        """Each part incl. VAT."""
        return {
            "spot": incl_vat(self.spot, self.vat_percent),
            "margin": incl_vat(self.margin, self.vat_percent),
            "transfer": incl_vat(self.transfer, self.vat_percent),
            "tax": incl_vat(self.tax, self.vat_percent),
        }


@dataclass(frozen=True, slots=True)
class SellPrice:
    """Money per kWh sold, after the buyer's margin and production transfer."""

    energy: float
    production_transfer: float
    buyer: str | None

    @property
    def net(self) -> float:
        """What one exported kWh earns (can be negative)."""
        return self.energy - self.production_transfer


@dataclass(frozen=True, slots=True)
class FixedFees:
    """Share of the monthly fees that falls on one interval. Incl. VAT."""

    supplier: float
    grid: float
    sale: float

    @property
    def total(self) -> float:
        """All fixed fees."""
        return self.supplier + self.grid + self.sale


@dataclass(slots=True)
class PriceModel:
    """All price rules of one site."""

    tz: tzinfo
    vat: PeriodList[VatRate] = field(default_factory=PeriodList)
    tax: PeriodList[ElectricityTax] = field(default_factory=PeriodList)
    supply: PeriodList[SupplyContract] = field(default_factory=PeriodList)
    grid: PeriodList[GridTariff] = field(default_factory=PeriodList)
    sale: PeriodList[SaleContract] = field(default_factory=PeriodList)

    def vat_percent(self, at: datetime) -> float:
        """VAT percent valid at a moment (0 if none is configured)."""
        rate = self.vat.active_at(at, self.tz)
        return rate.percent if rate else 0.0

    def buy_price(self, at: datetime, spot_eur_per_kwh: float) -> BuyPrice:
        """Price of a kWh bought at ``at`` with the given spot price."""
        contract = self.supply.active_at(at, self.tz)
        tariff = self.grid.active_at(at, self.tz)
        tax = self.tax.active_at(at, self.tz)
        if contract is None:
            spot, margin = spot_eur_per_kwh, 0.0
        else:
            spot, margin = contract.energy_price(spot_eur_per_kwh)
        return BuyPrice(
            spot=spot,
            margin=margin,
            transfer=tariff.transfer_eur_per_kwh if tariff else 0.0,
            tax=tax.eur_per_kwh if tax else 0.0,
            vat_percent=self.vat_percent(at),
            supplier=contract.supplier if contract else None,
            grid_operator=tariff.operator if tariff else None,
        )

    def sell_price(self, at: datetime, spot_eur_per_kwh: float) -> SellPrice:
        """Money for a kWh exported at ``at``. Small producers pay no VAT."""
        contract = self.sale.active_at(at, self.tz)
        tariff = self.grid.active_at(at, self.tz)
        production = tariff.production_transfer_eur_per_kwh if tariff else 0.0
        return SellPrice(
            energy=contract.energy_price(spot_eur_per_kwh) if contract else 0.0,
            production_transfer=incl_vat(production, self.vat_percent(at)),
            buyer=contract.buyer if contract else None,
        )

    def fixed_fees(self, interval: Interval) -> FixedFees:
        """Monthly fees spread evenly over the hours of the month."""
        month_start, month_end = month_bounds(interval.start, self.tz)
        share = interval.hours / ((month_end - month_start).total_seconds() / 3600)
        vat = self.vat_percent(interval.start)
        contract = self.supply.active_at(interval.start, self.tz)
        tariff = self.grid.active_at(interval.start, self.tz)
        sale = self.sale.active_at(interval.start, self.tz)
        return FixedFees(
            supplier=incl_vat(contract.monthly_fee_eur, vat) * share
            if contract
            else 0.0,
            grid=incl_vat(tariff.monthly_fee_eur, vat) * share if tariff else 0.0,
            sale=incl_vat(sale.monthly_fee_eur, vat) * share if sale else 0.0,
        )
