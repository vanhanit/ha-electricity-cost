from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from custom_components.electricity_cost.domain.battery import BatteryState
from custom_components.electricity_cost.domain.flows import Meters
from custom_components.electricity_cost.domain.intervals import INTERVAL, Interval
from custom_components.electricity_cost.domain.ledger import (
    IntervalInput,
    price_interval,
)
from custom_components.electricity_cost.domain.tariffs import PriceModel
from custom_components.electricity_cost.ledger_db import LedgerDatabase

START = datetime(2026, 12, 14, 10, tzinfo=UTC)


def records(count: int) -> list:
    model = PriceModel(tz=ZoneInfo("Europe/Helsinki"))
    battery = BatteryState()
    result = []
    for n in range(count):
        moment = START + INTERVAL * n
        record, battery = price_interval(
            IntervalInput(
                Interval(moment, moment + INTERVAL),
                0.1,
                Meters(grid_import=1.0, battery_charge=0.2),
                {"sensor.a": 0.3},
            ),
            model,
            battery,
        )
        result.append(record)
    return result


@pytest.fixture
def db(tmp_path: Path) -> LedgerDatabase:
    database = LedgerDatabase(tmp_path / "sub" / "site.db")
    database.open()
    return database


def test_roundtrip(db: LedgerDatabase) -> None:
    original = records(8)
    assert db.write(original) == 8
    assert db.write([]) == 0
    loaded = db.read(START, START + timedelta(hours=2))
    assert loaded == original
    assert db.first_start() == START
    assert db.last_start() == START + INTERVAL * 7
    # Writing again replaces, it does not duplicate.
    db.write(original[:2])
    assert len(db.read(START, START + timedelta(hours=2))) == 8


def test_summary_and_battery(db: LedgerDatabase) -> None:
    db.write(records(8))
    summary = db.summary(None, None)
    assert summary.intervals == 8
    assert summary.imported_kwh == pytest.approx(8.0)
    assert summary.spot_cost == pytest.approx(0.8)
    assert summary.market_spot == pytest.approx(summary.spot_sum / 8)
    assert summary.market_spot is not None
    points = db.spot_points(START, START + timedelta(hours=1))
    assert [p[0] for p in points] == [START + INTERVAL * i for i in range(4)]
    assert points[0][1] == pytest.approx(1.0)
    assert summary.devices_cost["sensor.a"] == pytest.approx(8 * 0.3 * 0.1)
    assert db.summary(START + timedelta(hours=1), None).intervals == 4
    battery = db.battery_before(START + timedelta(hours=1))
    assert battery.stored_kwh == pytest.approx(0.8)
    assert battery.cost_per_kwh == pytest.approx(0.1)
    assert db.battery_before(START) == BatteryState()


def test_hourly_sums_and_delete(db: LedgerDatabase) -> None:
    db.write(records(8))
    before, hours = db.hourly_sums(START + timedelta(hours=1), {"kwh": "m_grid_import"})
    assert before == {"kwh": 4.0}
    assert hours == [("2026-12-14T11", {"kwh": 4.0})]
    dev_before, dev_hours = db.device_hourly_sums(START)
    assert dev_before == {}
    assert dev_hours[0][0] == "2026-12-14T10"
    db.delete_from(START + timedelta(hours=1))
    assert db.last_start() == START + INTERVAL * 3
    db.delete_from(START)
    assert db.last_start() is None
    assert db.first_start() is None


def test_replace_range(db: LedgerDatabase) -> None:
    original = records(8)
    db.write(original)
    hour = START + timedelta(hours=1)
    # Only the first two of the four records of the second hour come back.
    assert db.replace_range(hour, hour + timedelta(hours=1), original[4:6]) == 2
    assert db.summary(None, None).intervals == 6
    assert db.last_start() == START + INTERVAL * 5
    # The first hour is untouched, devices included.
    assert db.read(START, hour) == original[:4]
    assert db.summary(hour, None).devices_cost["sensor.a"] == pytest.approx(0.06)
    assert db.replace_range(START, hour, []) == 0
    assert db.first_start() == hour


def test_replace_range_is_one_transaction(db: LedgerDatabase) -> None:
    """A failed swap leaves the old records in place."""
    original = records(4)
    db.write(original)
    broken = records(1)
    object.__setattr__(broken[0], "spot_cost", "not a number")
    with pytest.raises(ValueError, match="not a number"):
        db.replace_range(START, START + timedelta(hours=1), broken)
    assert db.read(START, START + timedelta(hours=1)) == original


def test_spot_per_consumer(db: LedgerDatabase) -> None:
    """The heater runs in the cheap quarter, the rest when it is dear."""
    model = PriceModel(tz=ZoneInfo("Europe/Helsinki"))
    battery = BatteryState()
    written = []
    for n, (spot, heater) in enumerate(((0.05, 0.9), (0.15, 0.1))):
        moment = START + INTERVAL * n
        record, battery = price_interval(
            IntervalInput(
                Interval(moment, moment + INTERVAL),
                spot,
                Meters(grid_import=1.0),
                {"sensor.heater": heater},
            ),
            model,
            battery,
        )
        written.append(record)
    db.write(written)
    result = db.consumer_spot(
        START, START + timedelta(hours=1), ZoneInfo("Europe/Helsinki")
    )
    heater = result["sensor.heater"]
    assert heater.kwh == pytest.approx(1.0)
    assert heater.average_spot == pytest.approx(0.9 * 0.05 + 0.1 * 0.15)
    assert heater.reference == pytest.approx(0.10)
    rest = result[None]
    assert rest.kwh == pytest.approx(1.0)
    assert rest.average_spot == pytest.approx(0.1 * 0.05 + 0.9 * 0.15)
    # The temporary table is gone: a second call works.
    assert db.consumer_spot(START, START + timedelta(hours=1), ZoneInfo("UTC"))
