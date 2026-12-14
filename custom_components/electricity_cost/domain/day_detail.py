"""One day of the ledger, quarter by quarter, for a chart.

Plain Python, no Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from .ledger import IntervalRecord
from .summary import Summary


@dataclass(frozen=True, slots=True)
class DayDetail:
    """What a day cost, in total and per 15 minutes."""

    day: date
    summary: Summary
    quarters: list[dict[str, Any]] = field(default_factory=list)
    devices: dict[str, float] = field(default_factory=dict)

    def attributes(self) -> dict[str, Any]:
        """Attributes for the sensor that shows the day."""
        s = self.summary
        return {
            "day": self.day.isoformat(),
            "intervals": s.intervals,
            "imported_kwh": round(s.imported_kwh, 3),
            "exported_kwh": round(s.exported_kwh, 3),
            "solar_kwh": round(s.solar_kwh, 3),
            "spot_cost": round(s.spot_cost, 4),
            "margin_cost": round(s.margin_cost, 4),
            "transfer_cost": round(s.transfer_cost, 4),
            "tax_cost": round(s.tax_cost, 4),
            "fixed_cost": round(s.fixed_cost, 4),
            "export_revenue": round(s.export_revenue, 4),
            "average_price": None if s.avg_price is None else round(s.avg_price, 5),
            "devices": {name: round(cost, 4) for name, cost in self.devices.items()},
            "quarters": self.quarters,
        }


def build_day_detail(
    day: date,
    records: Iterable[IntervalRecord],
    to_local: Callable[[datetime], datetime],
    device_names: Mapping[str, str] | None = None,
) -> DayDetail:
    """Summarize ``records`` (one day) and list each quarter.

    Each quarter has its local start, kWh bought, sold and used, the cost
    of the energy (all parts incl. VAT), the buy price and the spot price
    excl. VAT. Device costs are summed per device for the day, named with
    ``device_names`` when given.
    """
    names = device_names or {}
    summary = Summary()
    quarters = []
    for record in records:
        summary.add(record)
        energy_cost = (
            record.spot_cost
            + record.margin_cost
            + record.transfer_cost
            + record.tax_cost
        )
        quarters.append(
            {
                "start": to_local(datetime.fromisoformat(record.start_iso)).isoformat(),
                "import_kwh": round(record.meters.grid_import, 4),
                "export_kwh": round(record.meters.grid_export, 4),
                "load_kwh": round(record.flows.load, 4),
                "cost": round(energy_cost - record.export_revenue, 5),
                "price": round(record.buy_price, 5),
                "spot": round(record.spot_excl_vat, 5),
            }
        )
    devices = {
        names.get(source, source): cost for source, cost in summary.devices_cost.items()
    }
    return DayDetail(day, summary, quarters, devices)
