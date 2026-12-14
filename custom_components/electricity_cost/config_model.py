"""Turn a config entry and its subentries into domain objects.

Prices are entered in the UI the way price lists print them: cents per kWh
and euros per month, usually incl. VAT. The domain works in EUR/kWh excl.
VAT, so this module converts, using the VAT rate valid on each item's start
date.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, tzinfo
from typing import Any

from .const import (
    CONF_AMOUNT,
    CONF_CATEGORY,
    CONF_COMPANY,
    CONF_FIXED_PRICE,
    CONF_MARGIN,
    CONF_MONTHLY_FEE,
    CONF_NAME,
    CONF_NOTE,
    CONF_PRICES_INCLUDE_VAT,
    CONF_PRICING,
    CONF_PRODUCT,
    CONF_PRODUCTION_TRANSFER,
    CONF_TAX,
    CONF_TRANSFER,
    CONF_VALID_FROM,
    CONF_VALID_UNTIL,
    CONF_VAT_PERCENT,
    SUBENTRY_GRID,
    SUBENTRY_INVESTMENT,
    SUBENTRY_SALE,
    SUBENTRY_SUPPLY,
    SUBENTRY_TAX,
    SUBENTRY_VAT,
)
from .domain.payback import Investment
from .domain.periods import PeriodList
from .domain.tariffs import (
    ElectricityTax,
    GridTariff,
    PriceModel,
    Pricing,
    SaleContract,
    SupplyContract,
    VatRate,
    excl_vat,
)

CENT = 0.01


@dataclass(frozen=True, slots=True)
class RawItem:
    """One subentry: its type and data."""

    kind: str
    data: Mapping[str, Any]


def _date(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _optional_date(value: Any) -> date | None:
    return _date(value) if value else None


@dataclass(frozen=True, slots=True)
class SiteModel:
    """Everything the price calculation needs for one site."""

    prices: PriceModel
    investments: tuple[Investment, ...]


def build_site_model(items: Iterable[RawItem], tz: tzinfo) -> SiteModel:
    """Build the domain model from subentries."""
    items = list(items)
    vat = PeriodList(
        VatRate(
            valid_from=_date(item.data[CONF_VALID_FROM]),
            percent=float(item.data[CONF_VAT_PERCENT]),
            valid_until=_optional_date(item.data.get(CONF_VALID_UNTIL)),
        )
        for item in items
        if item.kind == SUBENTRY_VAT
    )

    def net(data: Mapping[str, Any], key: str, cents: bool = True) -> float:
        """Read a price, convert c -> EUR and remove VAT if entered with VAT."""
        value = float(data.get(key) or 0.0) * (CENT if cents else 1.0)
        if data.get(CONF_PRICES_INCLUDE_VAT, True):
            rate = vat.active_on(_date(data[CONF_VALID_FROM]))
            value = excl_vat(value, rate.percent if rate else 0.0)
        return value

    def common(data: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "valid_from": _date(data[CONF_VALID_FROM]),
            "valid_until": _optional_date(data.get(CONF_VALID_UNTIL)),
            "note": str(data.get(CONF_NOTE) or ""),
        }

    supply: list[SupplyContract] = []
    grid: list[GridTariff] = []
    sale: list[SaleContract] = []
    tax: list[ElectricityTax] = []
    investments: list[Investment] = []
    for item in items:
        data = item.data
        if item.kind == SUBENTRY_SUPPLY:
            supply.append(
                SupplyContract(
                    supplier=str(data[CONF_COMPANY]),
                    pricing=Pricing(data.get(CONF_PRICING, Pricing.SPOT)),
                    margin_eur_per_kwh=net(data, CONF_MARGIN),
                    fixed_eur_per_kwh=net(data, CONF_FIXED_PRICE),
                    monthly_fee_eur=net(data, CONF_MONTHLY_FEE, cents=False),
                    **common(data),
                )
            )
        elif item.kind == SUBENTRY_GRID:
            grid.append(
                GridTariff(
                    operator=str(data[CONF_COMPANY]),
                    product=str(data.get(CONF_PRODUCT) or ""),
                    transfer_eur_per_kwh=net(data, CONF_TRANSFER),
                    monthly_fee_eur=net(data, CONF_MONTHLY_FEE, cents=False),
                    production_transfer_eur_per_kwh=net(data, CONF_PRODUCTION_TRANSFER),
                    **common(data),
                )
            )
        elif item.kind == SUBENTRY_SALE:
            sale.append(
                SaleContract(
                    buyer=str(data[CONF_COMPANY]),
                    pricing=Pricing(data.get(CONF_PRICING, Pricing.SPOT)),
                    # Small producers sell without VAT: prices are taken as is.
                    margin_eur_per_kwh=float(data.get(CONF_MARGIN) or 0) * CENT,
                    fixed_eur_per_kwh=float(data.get(CONF_FIXED_PRICE) or 0) * CENT,
                    monthly_fee_eur=net(data, CONF_MONTHLY_FEE, cents=False),
                    **common(data),
                )
            )
        elif item.kind == SUBENTRY_TAX:
            tax.append(
                ElectricityTax(
                    valid_from=_date(data[CONF_VALID_FROM]),
                    eur_per_kwh=net(data, CONF_TAX),
                    name=str(data.get(CONF_NAME) or ""),
                    valid_until=_optional_date(data.get(CONF_VALID_UNTIL)),
                )
            )
        elif item.kind == SUBENTRY_INVESTMENT:
            investments.append(
                Investment(
                    name=str(data[CONF_NAME]),
                    bought_on=_date(data[CONF_VALID_FROM]),
                    amount_eur=float(data[CONF_AMOUNT]),
                    category=str(data.get(CONF_CATEGORY) or "other"),
                    note=str(data.get(CONF_NOTE) or ""),
                )
            )
    return SiteModel(
        prices=PriceModel(
            tz=tz,
            vat=vat,
            tax=PeriodList(tax),
            supply=PeriodList(supply),
            grid=PeriodList(grid),
            sale=PeriodList(sale),
        ),
        investments=tuple(sorted(investments, key=lambda i: i.bought_on)),
    )
