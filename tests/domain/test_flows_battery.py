import pytest

from custom_components.electricity_cost.domain.battery import (
    BatteryState,
    step_battery,
)
from custom_components.electricity_cost.domain.flows import Meters, split_flows


def test_grid_only() -> None:
    flows = split_flows(Meters(grid_import=1.2))
    assert flows.load == 1.2
    assert flows.grid_to_house == 1.2
    assert flows.solar == 0


def test_solar_covers_house_then_battery_then_grid() -> None:
    # 3 kWh solar, 1 kWh load, 1.5 kWh into the battery, 0.5 kWh exported.
    flows = split_flows(
        Meters(grid_import=0, grid_export=0.5, solar=3, battery_charge=1.5)
    )
    assert flows.load == pytest.approx(1.0)
    assert flows.solar_to_house == pytest.approx(1.0)
    assert flows.solar_to_battery == pytest.approx(1.5)
    assert flows.solar_to_grid == pytest.approx(0.5)
    assert flows.grid_to_battery == 0


def test_grid_charging_at_night() -> None:
    flows = split_flows(Meters(grid_import=2.5, battery_charge=2.0))
    assert flows.load == pytest.approx(0.5)
    assert flows.grid_to_battery == pytest.approx(2.0)
    assert flows.grid_to_house == pytest.approx(0.5)


def test_battery_discharge_to_house_and_grid() -> None:
    flows = split_flows(Meters(grid_import=0, grid_export=1.0, battery_discharge=2.0))
    assert flows.load == pytest.approx(1.0)
    assert flows.battery_to_house == pytest.approx(1.0)
    assert flows.battery_to_grid == pytest.approx(1.0)


def test_negative_meter_refused() -> None:
    with pytest.raises(ValueError, match="grid_import"):
        Meters(grid_import=-1)


def test_battery_weighted_average_cost() -> None:
    state = BatteryState()
    step = step_battery(
        state,
        charged_from_grid_kwh=2,
        grid_price=0.20,
        charged_from_solar_kwh=2,
        solar_value=0.0,
        discharged_kwh=0,
    )
    assert step.state.stored_kwh == 4
    assert step.state.cost_per_kwh == pytest.approx(0.10)  # solar made it cheaper
    assert step.cost_per_kwh_out == 0

    step = step_battery(
        step.state,
        charged_from_grid_kwh=0,
        grid_price=0,
        charged_from_solar_kwh=0,
        solar_value=0,
        discharged_kwh=1,
    )
    assert step.discharged_cost == pytest.approx(0.10)
    assert step.cost_per_kwh_out == pytest.approx(0.10)
    assert step.state.stored_kwh == 3
    assert step.state.cost_per_kwh == pytest.approx(0.10)


def test_battery_losses_raise_price() -> None:
    state = BatteryState(stored_kwh=4, stored_cost=0.4)
    step = step_battery(
        state,
        charged_from_grid_kwh=0,
        grid_price=0,
        charged_from_solar_kwh=0,
        solar_value=0,
        discharged_kwh=0,
        measured_kwh=3.6,
    )
    assert step.state.stored_kwh == 3.6
    assert step.state.cost_per_kwh == pytest.approx(0.4 / 3.6)


def test_battery_empties_and_overdraw_is_priced() -> None:
    state = BatteryState(stored_kwh=1, stored_cost=0.2)
    step = step_battery(
        state,
        charged_from_grid_kwh=0,
        grid_price=0,
        charged_from_solar_kwh=0,
        solar_value=0,
        discharged_kwh=1.5,
    )
    assert step.state == BatteryState()
    assert step.discharged_cost == pytest.approx(0.3)
