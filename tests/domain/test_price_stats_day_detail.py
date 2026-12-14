from datetime import date, datetime, timedelta

import pytest

from custom_components.electricity_cost.domain.battery import BatteryState
from custom_components.electricity_cost.domain.day_detail import build_day_detail
from custom_components.electricity_cost.domain.flows import Meters
from custom_components.electricity_cost.domain.ledger import (
    IntervalInput,
    price_interval,
)
from custom_components.electricity_cost.domain.price_stats import day_stats
from custom_components.electricity_cost.domain.tariffs import PriceModel

from .conftest import HEL, interval_at

DAY = datetime(2026, 12, 14, tzinfo=HEL)


def hourly(values: list[float]) -> list[tuple[datetime, float]]:
    return [(DAY + timedelta(hours=h), v) for h, v in enumerate(values)]


def test_day_stats() -> None:
    # 0-7: 1, 8-19: 3, 20-23: 2
    prices = hourly([1.0] * 8 + [3.0] * 12 + [2.0] * 4)
    stats = day_stats(prices, DAY + timedelta(hours=9, minutes=5))
    assert stats["current_price"] == 3.0
    assert stats["off_peak_1"] == 1.0
    assert stats["peak"] == 3.0
    assert stats["off_peak_2"] == 2.0
    assert stats["min"] == 1.0
    assert stats["max"] == 3.0
    assert stats["mean"] == 2.5  # the median, as in the Nord Pool integration
    assert stats["average"] == pytest.approx((8 + 36 + 8) / 24, abs=1e-5)
    assert stats["low_price"] is False
    assert stats["price_percent_to_average"] == pytest.approx(3 / (52 / 24), abs=1e-4)


def test_day_stats_empty_and_before_first() -> None:
    assert set(day_stats([], DAY).values()) == {None}
    stats = day_stats(hourly([1.0, 2.0]), DAY - timedelta(minutes=1))
    assert stats["current_price"] is None
    assert stats["low_price"] is None
    assert stats["price_percent_to_average"] is None


def test_build_day_detail(model: PriceModel) -> None:
    records = []
    battery = BatteryState()
    for hour, kwh in ((10, 1.0), (11, 2.0)):
        record, battery = price_interval(
            IntervalInput(
                interval=interval_at(hour),
                spot_eur_per_kwh=0.10,
                meters=Meters(grid_import=kwh),
                devices_kwh={"sensor.washer": kwh / 2},
            ),
            model,
            battery,
        )
        records.append(record)
    detail = build_day_detail(
        date(2026, 12, 14),
        records,
        lambda moment: moment.astimezone(HEL),
        {"sensor.washer": "Tvättmaskin"},
    )
    attrs = detail.attributes()
    assert attrs["day"] == "2026-12-14"
    assert attrs["intervals"] == 2
    assert attrs["imported_kwh"] == 3.0
    first, second = attrs["quarters"]
    assert first["start"].startswith("2026-12-14T")
    assert first["start"].endswith("+02:00")
    assert first["import_kwh"] == 1.0
    assert second["cost"] == pytest.approx(2 * first["cost"], abs=1e-4)
    assert first["spot"] == 0.1
    assert first["price"] == pytest.approx(records[0].buy_price, abs=1e-5)
    assert attrs["devices"] == {
        "Tvättmaskin": pytest.approx(
            sum(r.devices_cost["sensor.washer"] for r in records), abs=1e-4
        )
    }
    assert detail.summary.net_cost == pytest.approx(sum(r.net_cost for r in records))
