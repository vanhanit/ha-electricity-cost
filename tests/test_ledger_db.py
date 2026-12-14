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
