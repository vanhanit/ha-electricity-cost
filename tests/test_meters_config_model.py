from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.electricity_cost.config_flow import default_subentries
from custom_components.electricity_cost.config_model import RawItem, build_site_model
from custom_components.electricity_cost.const import (
    SUBENTRY_GRID,
    SUBENTRY_INVESTMENT,
    SUBENTRY_SALE,
    SUBENTRY_SUPPLY,
)
from custom_components.electricity_cost.meters import combine

HEL = ZoneInfo("Europe/Helsinki")
T0 = datetime(2026, 12, 14, 10, tzinfo=UTC)


def ts(minute: int, hour: int = 10) -> float:
    return datetime(2026, 12, 14, hour, minute, tzinfo=UTC).timestamp()


def test_combine_prefers_complete_five_minute_data() -> None:
    five = [{"start": ts(m), "change": 0.1} for m in (0, 5, 10, 15, 20)]
    five.append({"start": ts(25), "change": None})
    hourly = [{"start": ts(0), "change": 2.0}, {"start": ts(0, 11), "change": 4.0}]
    quarters = combine(five, hourly)
    first = datetime(2026, 12, 14, 10, tzinfo=UTC)
    assert quarters[first] == pytest.approx(0.3)
    # The rest of the hour's 2.0 kWh goes to its incomplete quarters: 10:15
    # has 5-minute rows, so it gets all of it; the hour total is kept.
    assert quarters[datetime(2026, 12, 14, 10, 15, tzinfo=UTC)] == pytest.approx(1.7)
    assert quarters[datetime(2026, 12, 14, 10, 30, tzinfo=UTC)] == 0.0
    assert sum(v for k, v in quarters.items() if k.hour == 10) == pytest.approx(2.0)
    # 11:00-12:00 only hourly: split in four.
    assert quarters[datetime(2026, 12, 14, 11, 30, tzinfo=UTC)] == 1.0
    assert combine([], [{"start": T0, "change": None}]) == {}


def test_combine_keeps_the_reading_after_a_gap() -> None:
    """The meter was offline; its first reading back holds the whole gap."""
    five = [{"start": ts(m, 17), "change": c} for m, c in ((40, 2.76),)]
    five += [{"start": ts(m, 17), "change": 0.12} for m in (45, 50, 55)]
    hourly = [{"start": ts(0, 17), "change": 3.12}]
    quarters = combine(five, hourly)
    assert quarters[datetime(2026, 12, 14, 17, 30, tzinfo=UTC)] == pytest.approx(2.76)
    assert quarters[datetime(2026, 12, 14, 17, 45, tzinfo=UTC)] == pytest.approx(0.36)
    assert quarters[datetime(2026, 12, 14, 17, 0, tzinfo=UTC)] == 0.0
    assert sum(quarters.values()) == pytest.approx(3.12)


def test_combine_without_hourly_row_uses_five_minute_rows() -> None:
    """The current hour has no hourly row yet: partial quarters count."""
    five = [{"start": ts(m), "change": 0.1} for m in (0, 5, 10, 15)]
    quarters = combine(five, [])
    assert quarters[datetime(2026, 12, 14, 10, tzinfo=UTC)] == pytest.approx(0.3)
    assert quarters[datetime(2026, 12, 14, 10, 15, tzinfo=UTC)] == pytest.approx(0.1)


def test_build_site_model_converts_ui_prices() -> None:
    items = [RawItem(s["subentry_type"], s["data"]) for s in default_subentries()]
    items += [
        RawItem(
            SUBENTRY_GRID,
            {
                "valid_from": "2026-04-01",
                "company": "Vasa Elnät",
                "product": "Allmän el",
                "transfer": 4.83,
                "monthly_fee": 11.51,
                "prices_include_vat": True,
            },
        ),
        RawItem(
            SUBENTRY_SUPPLY,
            {
                "valid_from": "2026-12-01",
                "company": "Supplier",
                "pricing": "spot",
                "margin": 0.502,
                "prices_include_vat": True,
            },
        ),
        RawItem(
            SUBENTRY_SALE,
            {"valid_from": "2026-12-01", "company": "Buyer", "margin": 0.3},
        ),
        RawItem(
            SUBENTRY_INVESTMENT,
            {"valid_from": "2027-05-01", "name": "Panels", "amount": 6000},
        ),
    ]
    site = build_site_model(items, HEL)
    at = datetime(2026, 12, 14, 12, tzinfo=UTC)
    price = site.prices.buy_price(at, 0.10)
    assert price.vat_percent == 25.5
    assert price.transfer == pytest.approx(0.0483 / 1.255)
    assert price.margin == pytest.approx(0.00502 / 1.255)
    assert price.tax == pytest.approx(0.02253)
    assert price.parts_incl_vat()["transfer"] == pytest.approx(0.0483)
    assert price.parts_incl_vat()["tax"] == pytest.approx(0.02827515)
    assert site.prices.sell_price(at, 0.10).net == pytest.approx(0.097)
    assert site.investments[0].bought_on == date(2027, 5, 1)
    # Same tax rate in 2025 (2.82752 c/kWh incl. VAT on a January 2026 bill).
    old = site.prices.buy_price(datetime(2025, 6, 1, tzinfo=UTC), 0.1)
    assert old.tax == pytest.approx(0.02253)
