from datetime import date, datetime

import pytest

from custom_components.electricity_cost.domain.battery import BatteryState
from custom_components.electricity_cost.domain.flows import Meters
from custom_components.electricity_cost.domain.ledger import (
    IntervalInput,
    SolarValuation,
    price_interval,
)
from custom_components.electricity_cost.domain.payback import Investment, payback
from custom_components.electricity_cost.domain.summary import (
    Period,
    SpotComparison,
    Summary,
    day_average_spots,
    day_weighted_spot,
    period_start,
    summarize,
)
from custom_components.electricity_cost.domain.tariffs import PriceModel

from .conftest import HEL, interval_at


def test_grid_only_interval(model: PriceModel) -> None:
    data = IntervalInput(
        interval=interval_at(12),
        spot_eur_per_kwh=0.10,
        meters=Meters(grid_import=1.0),
        devices_kwh={"washer": 0.4},
    )
    record, battery = price_interval(data, model, BatteryState())
    buy = model.buy_price(data.interval.start, 0.10)
    assert record.energy_cost == pytest.approx(buy.total_incl_vat)
    assert record.spot_cost == pytest.approx(0.10 * 1.255)
    assert record.house_price == pytest.approx(buy.total_incl_vat)
    assert record.devices_cost["washer"] == pytest.approx(0.4 * buy.total_incl_vat)
    assert record.untracked_kwh == pytest.approx(0.6)
    assert record.savings == pytest.approx(0.0)
    assert record.net_cost == pytest.approx(record.energy_cost + record.fixed_cost)
    assert battery == BatteryState()


def test_solar_and_battery_savings(model: PriceModel) -> None:
    # Night: charge 2 kWh from grid at a low price.
    night = IntervalInput(
        interval=interval_at(1),
        spot_eur_per_kwh=0.01,
        meters=Meters(grid_import=2.0, battery_charge=2.0),
    )
    record, battery = price_interval(night, model, BatteryState())
    assert record.flows.load == 0
    assert battery.stored_kwh == 2.0
    night_price = model.buy_price(night.interval.start, 0.01).total_incl_vat
    assert battery.cost_per_kwh == pytest.approx(night_price)

    # Evening: price is high, the house runs on the battery.
    evening = IntervalInput(
        interval=interval_at(16),
        spot_eur_per_kwh=0.40,
        meters=Meters(grid_import=0.0, battery_discharge=1.0),
    )
    record, battery = price_interval(evening, model, battery)
    evening_price = model.buy_price(evening.interval.start, 0.40).total_incl_vat
    assert record.battery_savings == pytest.approx(evening_price - night_price)
    assert record.house_price == pytest.approx(night_price)
    assert record.savings == pytest.approx(evening_price)  # nothing bought
    assert battery.stored_kwh == pytest.approx(1.0)


def test_solar_opportunity_valuation(model: PriceModel) -> None:
    data = IntervalInput(
        interval=interval_at(10),
        spot_eur_per_kwh=0.05,
        meters=Meters(grid_import=0, grid_export=0.5, solar=2.0, battery_charge=1.0),
    )
    free, battery_free = price_interval(data, model, BatteryState())
    opp, battery_opp = price_interval(
        data, model, BatteryState(), solar_valuation=SolarValuation.OPPORTUNITY
    )
    assert battery_free.cost_per_kwh == 0
    assert battery_opp.cost_per_kwh == pytest.approx(opp.sell_price)
    assert free.house_price == 0
    assert free.export_revenue == pytest.approx(0.5 * free.sell_price)
    assert free.solar_savings == pytest.approx(
        0.5 * free.buy_price + 0.5 * free.sell_price
    )


def test_summarize_by_local_month(model: PriceModel) -> None:
    records = []
    battery = BatteryState()
    # 21:45 UTC on 31 Dec... use 14 Dec intervals plus one on 1 Dec.
    for hour, day in ((12, 14), (13, 14), (12, 1)):
        record, battery = price_interval(
            IntervalInput(
                interval_at(hour, day=day),
                spot_eur_per_kwh=0.1 * hour / 12,
                meters=Meters(grid_import=1.0),
                devices_kwh={"fridge": 0.1},
            ),
            model,
            battery,
        )
        records.append(record)
    months = summarize(records, Period.MONTH, HEL)
    assert len(months) == 1
    month = months[0]
    assert month.start == date(2026, 12, 1)
    assert month.imported_kwh == pytest.approx(3.0)
    assert month.avg_spot == pytest.approx((0.1 + 0.1 * 13 / 12 + 0.1) / 3)
    assert month.market_spot == pytest.approx((0.1 + 0.1 * 13 / 12 + 0.1) / 3)
    assert month.avg_price == pytest.approx((month.energy_cost + month.fixed_cost) / 3)
    assert month.devices_cost["fridge"] > 0
    days = summarize(records, Period.DAY, HEL)
    assert [d.start for d in days] == [date(2026, 12, 1), date(2026, 12, 14)]
    assert summarize([], Period.DAY, HEL) == []


def test_period_start() -> None:
    day = date(2026, 12, 17)  # Thursday
    assert period_start(day, Period.WEEK) == date(2026, 12, 14)
    assert period_start(day, Period.MONTH) == date(2026, 12, 1)
    assert period_start(day, Period.YEAR) == date(2026, 1, 1)
    assert period_start(day, Period.DAY) == day


def test_payback() -> None:
    items = [
        Investment("Solar panels", date(2027, 5, 1), 6000, "solar"),
        Investment("Battery", date(2027, 6, 1), 4000, "battery"),
    ]
    result = payback(items, saved_eur=1000, today=date(2028, 5, 1))
    assert result.invested == 10000
    assert result.percent == pytest.approx(10.0)
    assert result.days == 366
    assert result.days_left == round(9000 / (1000 / 366))
    assert payback([], 0, date(2028, 1, 1)).days_left is None
    assert payback(items, 20000, date(2028, 1, 1)).days_left == 0


def test_consumption_weighted_spot_against_the_market() -> None:
    """Use in the cheap hour only: below the plain average of the period."""
    model = PriceModel(tz=HEL)
    battery = BatteryState()
    summary = Summary()
    for hour, spot, used in ((2, 0.10, 1.0), (18, 0.30, 0.0)):
        record, battery = price_interval(
            IntervalInput(
                interval_at(hour),
                spot_eur_per_kwh=spot,
                meters=Meters(grid_import=used),
            ),
            model,
            battery,
        )
        summary.add(record)
    assert summary.avg_spot == pytest.approx(0.10)
    assert summary.market_spot == pytest.approx(0.20)
    assert Summary().market_spot is None


def test_day_weighted_spot_takes_out_the_season() -> None:
    """Below the average every day, yet above the plain average of all hours.

    A winter day with much use at dear prices and a summer day with little
    use at cheap prices: the plain average of the two days flatters the
    market, the day-weighted average does not.
    """
    winter = datetime(2026, 1, 15, tzinfo=HEL)
    summer = datetime(2026, 7, 15, tzinfo=HEL)
    points = [
        (winter.replace(hour=2), 10.0, 0.08),  # cheap night, most use
        (winter.replace(hour=18), 1.0, 0.12),
        (summer.replace(hour=2), 0.0, 0.01),
        (summer.replace(hour=18), 1.0, 0.03),  # little use, dearest summer hour
    ]
    yours = (10 * 0.08 + 1 * 0.12 + 1 * 0.03) / 12
    plain = (0.08 + 0.12 + 0.01 + 0.03) / 4
    assert yours > plain
    weighted = day_weighted_spot(points, HEL)
    assert weighted == pytest.approx((11 * 0.10 + 1 * 0.02) / 12)
    assert yours < weighted
    # One day: the plain average of that day.
    assert day_weighted_spot(points[:2], HEL) == pytest.approx(0.10)
    # A day starts at local midnight, not UTC midnight.
    late = datetime(2026, 1, 15, 23, 30, tzinfo=HEL)
    assert day_weighted_spot([(late, 1.0, 0.5), (winter, 1.0, 0.1)], HEL) == (
        pytest.approx(0.3)
    )
    assert day_weighted_spot([(winter, 0.0, 0.1)], HEL) is None
    assert day_weighted_spot([], HEL) is None


def test_day_average_per_interval_and_consumer_comparison() -> None:
    night = datetime(2026, 1, 15, 0, 30, tzinfo=HEL)
    evening = datetime(2026, 1, 15, 23, 30, tzinfo=HEL)
    next_day = datetime(2026, 1, 16, 0, 0, tzinfo=HEL)
    averages = day_average_spots(
        [("a", night, 0.1), ("b", evening, 0.3), ("c", next_day, 0.5)], HEL
    )
    assert averages == pytest.approx({"a": 0.2, "b": 0.2, "c": 0.5})
    comparison = SpotComparison(kwh=2.0, spot_kwh=0.2, reference_kwh=0.3)
    assert comparison.average_spot == pytest.approx(0.1)
    assert comparison.reference == pytest.approx(0.15)
    assert SpotComparison().average_spot is None
    assert SpotComparison().reference is None
