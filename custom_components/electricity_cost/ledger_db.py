"""The 15-minute ledger of one site, kept in a small SQLite file.

Home Assistant's own statistics keep hourly data; the ledger keeps every
15-minute interval with all its parts, so any period can be drilled into
and everything can be recalculated when a price is corrected.

All methods block and must run in the executor.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import fields
from datetime import datetime, tzinfo
from pathlib import Path
import sqlite3

from .domain.battery import BatteryState
from .domain.flows import Flows, Meters
from .domain.intervals import ensure_utc
from .domain.ledger import IntervalRecord
from .domain.summary import SpotComparison, Summary, day_average_spots

SCHEMA_VERSION = 1
_METER_FIELDS = [f.name for f in fields(Meters)]
_FLOW_FIELDS = [f.name for f in fields(Flows)]
_TEXT_FIELDS = ["supplier", "grid_operator", "buyer"]
_SKIP = {"start_iso", "meters", "flows", "devices_cost", *_TEXT_FIELDS}
_NUMBER_FIELDS = [f.name for f in fields(IntervalRecord) if f.name not in _SKIP]
_COLUMNS = (
    ["start"]
    + _TEXT_FIELDS
    + _NUMBER_FIELDS
    + [f"m_{name}" for name in _METER_FIELDS]
    + [f"f_{name}" for name in _FLOW_FIELDS]
)


def _key(moment: datetime) -> str:
    """Text key of a moment, comparable as text (UTC, ISO 8601)."""
    return ensure_utc(moment).isoformat()


def _range(start: datetime | None, end: datetime | None) -> tuple[str, list[str]]:
    clauses, params = [], []
    if start is not None:
        clauses.append("start >= ?")
        params.append(_key(start))
    if end is not None:
        clauses.append("start < ?")
        params.append(_key(end))
    return ("WHERE " + " AND ".join(clauses) if clauses else ""), params


ENERGY_COST = "(spot_cost + margin_cost + transfer_cost + tax_cost)"
FIXED_COST = "(supplier_fee + grid_fee + sale_fee)"
SAVINGS = f"(f_load * buy_price - {ENERGY_COST} + export_revenue)"
_SUMS = {
    "imported_kwh": "m_grid_import",
    "exported_kwh": "m_grid_export",
    "load_kwh": "f_load",
    "solar_kwh": "f_solar_to_house + f_solar_to_battery + f_solar_to_grid",
    "solar_to_house_kwh": "f_solar_to_house",
    "solar_to_battery_kwh": "f_solar_to_battery",
    "solar_to_grid_kwh": "f_solar_to_grid",
    "spot_cost": "spot_cost",
    "margin_cost": "margin_cost",
    "transfer_cost": "transfer_cost",
    "tax_cost": "tax_cost",
    "fixed_cost": FIXED_COST,
    "export_revenue": "export_revenue",
    "savings": SAVINGS,
    "spot_kwh_weighted": "spot_excl_vat * m_grid_import",
    "spot_sum": "spot_excl_vat",
    "untracked_cost": "untracked_cost",
}


class LedgerDatabase:
    """Read and write interval records."""

    def __init__(self, path: Path) -> None:
        """Remember where the file is; ``open`` creates it."""
        self.path = path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn

    def open(self) -> None:
        """Create the file and tables if needed."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        numbers = ", ".join(
            f"{name} REAL NOT NULL"
            for name in _COLUMNS
            if name not in ("start", *_TEXT_FIELDS)
        )
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS intervals ("
                "start TEXT PRIMARY KEY, supplier TEXT, grid_operator TEXT, "
                f"buyer TEXT, {numbers})"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS device_costs ("
                "start TEXT NOT NULL, device TEXT NOT NULL, cost REAL NOT NULL, "
                "PRIMARY KEY (start, device))"
            )
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def write(self, records: Iterable[IntervalRecord]) -> int:
        """Insert or replace records; return how many were written."""
        with self._connect() as conn:
            return self._write(conn, records)

    def replace_range(
        self, start: datetime, end: datetime, records: Iterable[IntervalRecord]
    ) -> int:
        """Swap the records of ``[start, end)`` for ``records`` in one transaction.

        Readers see either the old records or the new ones, never an empty
        range, so sensors keep their values while history is priced again.
        """
        params = (_key(start), _key(end))
        with self._connect() as conn:
            conn.execute("DELETE FROM intervals WHERE start >= ? AND start < ?", params)
            conn.execute(
                "DELETE FROM device_costs WHERE start >= ? AND start < ?", params
            )
            return self._write(conn, records)

    @staticmethod
    def _write(conn: sqlite3.Connection, records: Iterable[IntervalRecord]) -> int:
        rows = []
        device_rows: list[tuple[str, str, float]] = []
        for record in records:
            rows.append(
                [record.start_iso]
                + [getattr(record, name) for name in _TEXT_FIELDS]
                + [float(getattr(record, name)) for name in _NUMBER_FIELDS]
                + [float(getattr(record.meters, name)) for name in _METER_FIELDS]
                + [float(getattr(record.flows, name)) for name in _FLOW_FIELDS]
            )
            device_rows.extend(
                (record.start_iso, device, cost)
                for device, cost in record.devices_cost.items()
            )
        if not rows:
            return 0
        placeholders = ", ".join("?" for _ in _COLUMNS)
        conn.executemany(
            f"INSERT OR REPLACE INTO intervals ({', '.join(_COLUMNS)}) "
            f"VALUES ({placeholders})",
            rows,
        )
        conn.executemany(
            "DELETE FROM device_costs WHERE start = ?",
            [(row[0],) for row in rows],
        )
        conn.executemany(
            "INSERT INTO device_costs (start, device, cost) VALUES (?, ?, ?)",
            device_rows,
        )
        return len(rows)

    def read(self, start: datetime, end: datetime) -> list[IntervalRecord]:
        """Return the records in ``[start, end)``, oldest first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM intervals WHERE start >= ? AND start < ? ORDER BY start",
                (_key(start), _key(end)),
            ).fetchall()
            devices: dict[str, dict[str, float]] = {}
            for row in conn.execute(
                "SELECT start, device, cost FROM device_costs "
                "WHERE start >= ? AND start < ?",
                (_key(start), _key(end)),
            ):
                devices.setdefault(row["start"], {})[row["device"]] = row["cost"]
        return [
            IntervalRecord(
                start_iso=row["start"],
                meters=Meters(**{n: row[f"m_{n}"] for n in _METER_FIELDS}),
                flows=Flows(**{n: row[f"f_{n}"] for n in _FLOW_FIELDS}),
                devices_cost=devices.get(row["start"], {}),
                **{n: row[n] for n in _TEXT_FIELDS},
                **{n: row[n] for n in _NUMBER_FIELDS},
            )
            for row in rows
        ]

    def last_start(self) -> datetime | None:
        """Start of the newest record."""
        with self._connect() as conn:
            row = conn.execute("SELECT MAX(start) AS start FROM intervals").fetchone()
        return datetime.fromisoformat(row["start"]) if row["start"] else None

    def first_start(self) -> datetime | None:
        """Start of the oldest record."""
        with self._connect() as conn:
            row = conn.execute("SELECT MIN(start) AS start FROM intervals").fetchone()
        return datetime.fromisoformat(row["start"]) if row["start"] else None

    def battery_before(self, start: datetime) -> BatteryState:
        """Battery state at the end of the last record before ``start``."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT battery_kwh, battery_price FROM intervals "
                "WHERE start < ? ORDER BY start DESC LIMIT 1",
                (_key(start),),
            ).fetchone()
        if row is None:
            return BatteryState()
        return BatteryState(
            stored_kwh=row["battery_kwh"],
            stored_cost=row["battery_kwh"] * row["battery_price"],
        )

    def summary(self, start: datetime | None, end: datetime | None) -> Summary:
        """Totals of ``[start, end)``; None means open-ended."""
        where, params = _range(start, end)
        columns = ", ".join(
            f"COALESCE(SUM({expr}), 0) AS {name}" for name, expr in _SUMS.items()
        )
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS intervals, {columns} FROM intervals {where}",
                params,
            ).fetchone()
            devices = {
                r["device"]: r["cost"]
                for r in conn.execute(
                    "SELECT device, SUM(cost) AS cost FROM device_costs "
                    f"{where} GROUP BY device",
                    params,
                )
            }
        result = Summary(intervals=row["intervals"], devices_cost=devices)
        for name in _SUMS:
            setattr(result, name, float(row[name]))
        return result

    def spot_points(
        self, start: datetime, end: datetime
    ) -> list[tuple[datetime, float, float]]:
        """(start, imported kWh, spot excl. VAT) of ``[start, end)``, oldest first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT start, m_grid_import, spot_excl_vat FROM intervals "
                "WHERE start >= ? AND start < ? ORDER BY start",
                (_key(start), _key(end)),
            ).fetchall()
        return [(datetime.fromisoformat(r[0]), r[1], r[2]) for r in rows]

    def consumer_spot(
        self, start: datetime, end: datetime, tz: tzinfo
    ) -> dict[str | None, SpotComparison]:
        """Spot price per device in ``[start, end)``, against the day average.

        A device's energy in an interval is its cost over the interval's
        house price. The key None holds what no device measured.
        """
        params = (_key(start), _key(end))
        result: dict[str | None, SpotComparison] = {}
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT start, spot_excl_vat FROM intervals "
                "WHERE start >= ? AND start < ?",
                params,
            ).fetchall()
            averages = day_average_spots(
                ((r[0], datetime.fromisoformat(r[0]), r[1]) for r in rows), tz
            )
            conn.execute(
                "CREATE TEMP TABLE day_spot (start TEXT PRIMARY KEY, average REAL)"
            )
            try:
                conn.executemany("INSERT INTO day_spot VALUES (?, ?)", averages.items())
                queries = (
                    "SELECT d.device AS device, "
                    "SUM(d.cost / i.house_price) AS kwh, "
                    "SUM(d.cost / i.house_price * i.spot_excl_vat) AS spot_kwh, "
                    "SUM(d.cost / i.house_price * a.average) AS reference_kwh "
                    "FROM device_costs d JOIN intervals i ON i.start = d.start "
                    "JOIN day_spot a ON a.start = d.start "
                    "WHERE d.start >= ? AND d.start < ? AND i.house_price != 0 "
                    "GROUP BY d.device",
                    "SELECT NULL AS device, SUM(i.untracked_kwh) AS kwh, "
                    "SUM(i.untracked_kwh * i.spot_excl_vat) AS spot_kwh, "
                    "SUM(i.untracked_kwh * a.average) AS reference_kwh "
                    "FROM intervals i JOIN day_spot a ON a.start = i.start "
                    "WHERE i.start >= ? AND i.start < ?",
                )
                for query in queries:
                    for row in conn.execute(query, params):
                        if row["kwh"] is not None:
                            result[row["device"]] = SpotComparison(
                                row["kwh"], row["spot_kwh"], row["reference_kwh"]
                            )
            finally:
                conn.execute("DROP TABLE day_spot")
        return result

    def hourly_sums(
        self, start: datetime, columns: dict[str, str]
    ) -> tuple[dict[str, float], list[tuple[str, dict[str, float]]]]:
        """Totals before ``start`` and per hour from ``start`` on.

        ``columns`` maps a name to an SQL expression over ``intervals``.
        Used to write cumulative statistics.
        """
        exprs = ", ".join(
            f'COALESCE(SUM({expr}), 0) AS "{name}"' for name, expr in columns.items()
        )
        with self._connect() as conn:
            before = conn.execute(
                f"SELECT {exprs} FROM intervals WHERE start < ?", (_key(start),)
            ).fetchone()
            hours = conn.execute(
                f"SELECT substr(start, 1, 13) AS hour, {exprs} FROM intervals "
                "WHERE start >= ? GROUP BY hour ORDER BY hour",
                (_key(start),),
            ).fetchall()
        return (
            {name: float(before[name]) for name in columns},
            [
                (row["hour"], {name: float(row[name]) for name in columns})
                for row in hours
            ],
        )

    def device_hourly_sums(
        self, start: datetime
    ) -> tuple[dict[str, float], list[tuple[str, dict[str, float]]]]:
        """Like ``hourly_sums`` for the cost of each device."""
        with self._connect() as conn:
            before = {
                r["device"]: float(r["cost"])
                for r in conn.execute(
                    "SELECT device, SUM(cost) AS cost FROM device_costs "
                    "WHERE start < ? GROUP BY device",
                    (_key(start),),
                )
            }
            hours: dict[str, dict[str, float]] = {}
            for r in conn.execute(
                "SELECT substr(start, 1, 13) AS hour, device, SUM(cost) AS cost "
                "FROM device_costs WHERE start >= ? GROUP BY hour, device "
                "ORDER BY hour",
                (_key(start),),
            ):
                hours.setdefault(r["hour"], {})[r["device"]] = float(r["cost"])
        return before, sorted(hours.items())

    def delete_from(self, start: datetime) -> None:
        """Remove records from ``start`` on (before recalculating)."""
        with self._connect() as conn:
            conn.execute("DELETE FROM intervals WHERE start >= ?", (_key(start),))
            conn.execute("DELETE FROM device_costs WHERE start >= ?", (_key(start),))
