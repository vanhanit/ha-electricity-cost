"""What the energy stored in the battery cost.

The battery is treated as one pool with a weighted average cost per kWh:

- Charging adds the kWh and what they cost (grid price of that interval, or
  the value given to solar energy).
- Discharging takes kWh out at the current average cost.
- Losses: if the measured state of charge shows less energy than the pool,
  the pool's kWh are lowered but its cost is kept, so the remaining kWh get
  more expensive. Without a state-of-charge sensor, losses show up when the
  pool runs empty while it still had cost in it.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class BatteryState:
    """Energy in the battery and what it cost."""

    stored_kwh: float = 0.0
    stored_cost: float = 0.0

    @property
    def cost_per_kwh(self) -> float:
        """Average cost of a stored kWh (0 when empty)."""
        if self.stored_kwh <= 1e-9:
            return 0.0
        return self.stored_cost / self.stored_kwh


@dataclass(frozen=True, slots=True)
class BatteryStep:
    """Result of one interval."""

    state: BatteryState
    discharged_cost: float
    """Cost of the kWh taken out in this interval (excl. wear)."""
    cost_per_kwh_out: float
    """Average cost per kWh taken out (0 when nothing was taken out)."""


def step_battery(
    state: BatteryState,
    *,
    charged_from_grid_kwh: float,
    grid_price: float,
    charged_from_solar_kwh: float,
    solar_value: float,
    discharged_kwh: float,
    measured_kwh: float | None = None,
) -> BatteryStep:
    """Advance the battery by one interval.

    Discharge happens at the average cost from before this interval's
    charging; within 15 minutes a battery rarely does both.
    """
    cost_per_kwh_out = state.cost_per_kwh
    out_kwh = min(discharged_kwh, state.stored_kwh)
    discharged_cost = out_kwh * cost_per_kwh_out

    stored_kwh = state.stored_kwh - out_kwh
    stored_cost = max(0.0, state.stored_cost - discharged_cost)
    if stored_kwh <= 1e-9:
        # Empty: any cost left is energy lost on the way; it has been spent.
        stored_kwh, stored_cost = 0.0, 0.0

    stored_kwh += charged_from_grid_kwh + charged_from_solar_kwh
    stored_cost += charged_from_grid_kwh * grid_price
    stored_cost += charged_from_solar_kwh * solar_value

    if measured_kwh is not None and 0 <= measured_kwh < stored_kwh:
        # Losses: fewer kWh, same money.
        stored_kwh = measured_kwh

    return BatteryStep(
        state=BatteryState(stored_kwh=stored_kwh, stored_cost=stored_cost),
        discharged_cost=discharged_cost
        + max(0.0, discharged_kwh - out_kwh) * cost_per_kwh_out,
        cost_per_kwh_out=cost_per_kwh_out if discharged_kwh > 0 else 0.0,
    )
