"""Investments and how much of them has been paid back.

Savings come from the ledger (``IntervalRecord.savings``): what the energy
would have cost without solar and battery, minus what it actually cost.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class Investment:
    """Money spent on something that should pay itself back."""

    name: str
    bought_on: date
    amount_eur: float
    category: str = "other"
    """For example solar, battery, inverter, installation."""
    note: str = ""


@dataclass(frozen=True, slots=True)
class Payback:
    """Progress towards paying back the investments."""

    invested: float
    saved: float
    since: date | None
    days: int

    @property
    def remaining(self) -> float:
        """Money still to be saved (0 when paid back)."""
        return max(0.0, self.invested - self.saved)

    @property
    def percent(self) -> float:
        """Share paid back, 0-100+."""
        if self.invested <= 0:
            return 0.0
        return 100.0 * self.saved / self.invested

    @property
    def saved_per_day(self) -> float:
        """Average savings per day so far."""
        return self.saved / self.days if self.days > 0 else 0.0

    @property
    def days_left(self) -> int | None:
        """Estimated days until paid back at the average pace so far."""
        if self.invested <= 0:
            return None
        if self.remaining == 0:
            return 0
        if self.saved_per_day <= 0:
            return None
        return round(self.remaining / self.saved_per_day)


def payback(
    investments: Iterable[Investment], saved_eur: float, today: date
) -> Payback:
    """Summarise payback of the investments given total savings so far."""
    items = list(investments)
    since = min((item.bought_on for item in items), default=None)
    days = (today - since).days if since else 0
    return Payback(
        invested=sum(item.amount_eur for item in items),
        saved=saved_eur,
        since=since,
        days=max(0, days),
    )
