from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.electricity_cost.domain.intervals import Interval
from custom_components.electricity_cost.domain.periods import PeriodList
from custom_components.electricity_cost.domain.tariffs import (
    ElectricityTax,
    GridTariff,
    PriceModel,
    Pricing,
    SaleContract,
    SupplyContract,
    VatRate,
)

HEL = ZoneInfo("Europe/Helsinki")


def interval_at(hour: int, minute: int = 0, day: int = 14) -> Interval:
    start = datetime(2026, 12, day, hour, minute, tzinfo=UTC)
    return Interval(start, start + timedelta(minutes=15))


@pytest.fixture
def model() -> PriceModel:
    """Vasa Elnät 'Allmän el' from 1.4.2026 with two supply contracts."""
    return PriceModel(
        tz=HEL,
        vat=PeriodList(
            [VatRate(date(2024, 1, 1), 24.0), VatRate(date(2024, 9, 1), 25.5)]
        ),
        tax=PeriodList([ElectricityTax(date(2024, 1, 1), 0.02253)]),
        supply=PeriodList(
            [
                SupplyContract(
                    date(2026, 1, 1),
                    "Supplier A",
                    margin_eur_per_kwh=0.004,
                    monthly_fee_eur=3.0,
                ),
                SupplyContract(
                    date(2026, 12, 15),
                    "Supplier B",
                    pricing=Pricing.FIXED,
                    fixed_eur_per_kwh=0.08,
                ),
            ]
        ),
        grid=PeriodList(
            [
                GridTariff(
                    date(2026, 4, 1),
                    "Vasa Elnät",
                    "Allmän el 3x25 A",
                    transfer_eur_per_kwh=0.0385,
                    monthly_fee_eur=9.17,
                    production_transfer_eur_per_kwh=0.002,
                )
            ]
        ),
        sale=PeriodList(
            [SaleContract(date(2026, 1, 1), "Buyer", margin_eur_per_kwh=0.003)]
        ),
    )
