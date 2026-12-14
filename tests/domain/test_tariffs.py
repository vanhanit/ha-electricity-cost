from datetime import UTC, datetime

import pytest

from custom_components.electricity_cost.domain.tariffs import (
    PriceModel,
    excl_vat,
    incl_vat,
)

from .conftest import interval_at


def test_vat_helpers() -> None:
    assert incl_vat(1.0, 25.5) == pytest.approx(1.255)
    assert excl_vat(1.255, 25.5) == pytest.approx(1.0)


def test_buy_price_spot_contract(model: PriceModel) -> None:
    price = model.buy_price(datetime(2026, 12, 14, 12, tzinfo=UTC), 0.10)
    assert price.supplier == "Supplier A"
    assert price.grid_operator == "Vasa Elnät"
    assert price.total == pytest.approx(0.10 + 0.004 + 0.0385 + 0.02253)
    assert price.total_incl_vat == pytest.approx(price.total * 1.255)
    assert sum(price.parts_incl_vat().values()) == pytest.approx(price.total_incl_vat)


def test_contract_change_follows_local_midnight(model: PriceModel) -> None:
    # 22:00 UTC on 14 Dec is 00:00 on 15 Dec in Helsinki: Supplier B.
    before = model.buy_price(datetime(2026, 12, 14, 21, 45, tzinfo=UTC), 0.30)
    after = model.buy_price(datetime(2026, 12, 14, 22, 0, tzinfo=UTC), 0.30)
    assert before.supplier == "Supplier A"
    assert before.spot == 0.30
    assert after.supplier == "Supplier B"
    assert (after.spot, after.margin) == (0.08, 0.0)


def test_negative_spot(model: PriceModel) -> None:
    price = model.buy_price(datetime(2026, 12, 14, 12, tzinfo=UTC), -0.05)
    assert price.spot == -0.05
    sell = model.sell_price(datetime(2026, 12, 14, 12, tzinfo=UTC), -0.05)
    assert sell.net == pytest.approx(-0.05 - 0.003 - 0.002 * 1.255)


def test_unconfigured_model_passes_spot_through() -> None:
    from zoneinfo import ZoneInfo

    empty = PriceModel(tz=ZoneInfo("Europe/Helsinki"))
    price = empty.buy_price(datetime(2026, 1, 1, tzinfo=UTC), 0.1)
    assert price.total_incl_vat == 0.1
    assert price.supplier is None
    assert empty.sell_price(datetime(2026, 1, 1, tzinfo=UTC), 0.1).net == 0.0
    assert empty.fixed_fees(interval_at(12)).total == 0.0


def test_fixed_fees_sum_to_monthly_fee(model: PriceModel) -> None:
    # December 2026 has 31 * 24 hours; fees are spread evenly.
    fees = model.fixed_fees(interval_at(12))
    hours = 31 * 24
    assert fees.grid == pytest.approx(9.17 * 1.255 * 0.25 / hours)
    assert fees.supplier == pytest.approx(3.0 * 1.255 * 0.25 / hours)
    assert fees.sale == 0.0
