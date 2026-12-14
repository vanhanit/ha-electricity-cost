"""Where the energy of one interval came from and went to.

Meters give totals per interval: grid import and export, solar production,
battery charge and discharge. From these the flows are derived with a fixed
priority, the way a typical hybrid inverter works:

1. Solar supplies the house first.
2. Solar surplus charges the battery.
3. Remaining solar is exported.
4. Battery charging not covered by solar came from the grid.
5. Battery discharge supplies the house first; the rest was exported.
6. The rest of the house load came from the grid.

The house load itself is the energy balance:
``load = import + solar + discharge - export - charge``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Meters:
    """Energy through each meter during one interval, in kWh (all >= 0)."""

    grid_import: float
    grid_export: float = 0.0
    solar: float = 0.0
    battery_charge: float = 0.0
    battery_discharge: float = 0.0

    def __post_init__(self) -> None:
        """Meters never run backwards within an interval."""
        for name in (
            "grid_import",
            "grid_export",
            "solar",
            "battery_charge",
            "battery_discharge",
        ):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} is negative")


@dataclass(frozen=True, slots=True)
class Flows:
    """Energy flows of one interval in kWh."""

    load: float
    solar_to_house: float
    solar_to_battery: float
    solar_to_grid: float
    grid_to_house: float
    grid_to_battery: float
    battery_to_house: float
    battery_to_grid: float

    @property
    def solar(self) -> float:
        """All solar production."""
        return self.solar_to_house + self.solar_to_battery + self.solar_to_grid


def split_flows(meters: Meters) -> Flows:
    """Derive the flows of an interval from its meter readings."""
    load = max(
        0.0,
        meters.grid_import
        + meters.solar
        + meters.battery_discharge
        - meters.grid_export
        - meters.battery_charge,
    )
    solar_to_house = min(meters.solar, load)
    surplus = meters.solar - solar_to_house
    solar_to_battery = min(meters.battery_charge, surplus)
    solar_to_grid = surplus - solar_to_battery
    grid_to_battery = meters.battery_charge - solar_to_battery

    battery_to_house = min(meters.battery_discharge, load - solar_to_house)
    battery_to_grid = meters.battery_discharge - battery_to_house
    grid_to_house = max(0.0, load - solar_to_house - battery_to_house)

    return Flows(
        load=load,
        solar_to_house=solar_to_house,
        solar_to_battery=solar_to_battery,
        solar_to_grid=solar_to_grid,
        grid_to_house=grid_to_house,
        grid_to_battery=grid_to_battery,
        battery_to_house=battery_to_house,
        battery_to_grid=battery_to_grid,
    )
