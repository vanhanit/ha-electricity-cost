from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
import itertools
import json
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp
import pytest

from custom_components.electricity_cost.domain.intervals import local_day_bounds
from custom_components.electricity_cost.providers.base import (
    AuthenticationError,
    PricePoint,
    ProviderError,
    is_complete_day,
    to_quarters,
)
from custom_components.electricity_cost.providers.entsoe import (
    EntsoeProvider,
    parse_document,
)
from custom_components.electricity_cost.providers.forecast import (
    NordpoolPredictFiProvider,
    parse_prediction,
    parse_versions,
)
from custom_components.electricity_cost.providers.nordpool import (
    NordPoolProvider,
    cet_days,
    parse_day,
)
from custom_components.electricity_cost.providers.schedule import next_fetch

FIXTURES = Path(__file__).parent.parent / "fixtures"
HEL = ZoneInfo("Europe/Helsinki")


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


class FakeResponse:
    def __init__(self, status: int, body: Any) -> None:
        self.status = status
        self._body = body

    async def json(self, **_: Any) -> Any:
        return self._body

    async def text(self) -> str:
        return str(self._body)


class FakeSession:
    """Answers GET requests from a list, records the params."""

    def __init__(self, answers: list[FakeResponse | Exception]) -> None:
        self._answers: Iterator[FakeResponse | Exception] = iter(answers)
        self.calls: list[dict[str, str]] = []

    @asynccontextmanager
    async def get(self, url: str, params: dict[str, str] | None = None, **_: Any):  # type: ignore[no-untyped-def]
        self.calls.append(params or {})
        answer = next(self._answers)
        if isinstance(answer, Exception):
            raise answer
        yield answer


# --- base ---------------------------------------------------------------


def test_to_quarters_spreads_hours() -> None:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    points = to_quarters([(start, start + timedelta(hours=1), 0.1)])
    assert [p.start.minute for p in points] == [0, 15, 30, 45]
    assert {p.eur_per_kwh for p in points} == {0.1}


# --- Nord Pool ----------------------------------------------------------


def test_parse_nordpool_day() -> None:
    points, final = parse_day(load("nordpool_2026-12-14.json"), "FI")
    assert final
    assert len(points) == 96
    assert points[0] == PricePoint(datetime(2026, 12, 13, 23, tzinfo=UTC), 0.10192)
    unknown, final = parse_day(load("nordpool_2026-12-14.json"), "SE3")
    assert unknown == []
    assert not final


def test_parse_nordpool_garbage() -> None:
    with pytest.raises(ProviderError):
        parse_day(
            {"multiAreaEntries": [{"deliveryStart": "x", "entryPerArea": {"FI": 1}}]},
            "FI",
        )


def test_helsinki_day_needs_two_cet_days() -> None:
    start, end = local_day_bounds(date(2026, 12, 14), HEL)
    assert cet_days(start, end) == [date(2026, 12, 13), date(2026, 12, 14)]


async def test_nordpool_fetch_local_day() -> None:
    session = FakeSession(
        [FakeResponse(200, load("nordpool_2026-12-14.json")), FakeResponse(204, None)]
    )
    provider = NordPoolProvider(session)  # type: ignore[arg-type]
    start, end = local_day_bounds(date(2026, 12, 15), HEL)
    points = await provider.async_fetch(start, end)
    # Only the first hour of the Helsinki day falls in CET 14 Dec.
    assert len(points) == 4
    assert [c["date"] for c in session.calls] == ["2026-12-14", "2026-12-15"]
    assert session.calls[0]["deliveryArea"] == "FI"
    assert not is_complete_day(points, date(2026, 12, 15), HEL)


async def test_nordpool_errors() -> None:
    provider = NordPoolProvider(
        FakeSession([FakeResponse(500, None), aiohttp.ClientError("boom")])  # type: ignore[arg-type]
    )
    with pytest.raises(ProviderError, match="500"):
        await provider.async_fetch_cet_day(date(2026, 12, 14))
    with pytest.raises(ProviderError, match="boom"):
        await provider.async_fetch_cet_day(date(2026, 12, 14))


async def test_nordpool_empty_body() -> None:
    provider = NordPoolProvider(FakeSession([FakeResponse(200, {})]))  # type: ignore[arg-type]
    assert await provider.async_fetch_cet_day(date(2026, 12, 14)) == []


# --- ENTSO-E ------------------------------------------------------------


def test_parse_entsoe_hourly_and_quarters() -> None:
    points = parse_document((FIXTURES / "entsoe_a44.xml").read_text())
    prices = [round(p.eur_per_kwh, 5) for p in points]
    # Two hours spread to 8 quarters, then 4 quarters with A03 repetition.
    assert prices == [0.04] * 4 + [-0.0025] * 4 + [0.01, 0.01, 0.03, 0.03]
    assert points[0].start == datetime(2025, 9, 30, 21, tzinfo=UTC)


def test_parse_entsoe_acknowledgement() -> None:
    ack = (
        '<Acknowledgement_MarketDocument xmlns="urn:x"><Reason><code>999</code>'
        "<text>No matching data found</text></Reason>"
        "</Acknowledgement_MarketDocument>"
    )
    assert parse_document(ack) == []
    with pytest.raises(ProviderError, match="broken"):
        parse_document(ack.replace("No matching data found", "broken"))
    with pytest.raises(ProviderError, match="not XML"):
        parse_document("<nope")


async def test_entsoe_fetch_splits_years() -> None:
    xml = (FIXTURES / "entsoe_a44.xml").read_text()
    session = FakeSession([FakeResponse(200, xml), FakeResponse(200, xml)])
    provider = EntsoeProvider(session, "token")  # type: ignore[arg-type]
    start = datetime(2024, 10, 1, tzinfo=UTC)
    points = await provider.async_fetch(start, datetime(2025, 10, 2, tzinfo=UTC))
    assert len(session.calls) == 2
    assert session.calls[0]["in_Domain"] == "10YFI-1--------U"
    assert session.calls[0]["periodStart"] == "202410010000"
    assert len(points) == 12


async def test_entsoe_errors() -> None:
    with pytest.raises(ValueError, match="area"):
        EntsoeProvider(FakeSession([]), "t", area="XX")  # type: ignore[arg-type]
    provider = EntsoeProvider(
        FakeSession([FakeResponse(401, ""), FakeResponse(503, "")]),  # type: ignore[arg-type]
        "bad",
    )
    start = datetime(2025, 1, 1, tzinfo=UTC)
    with pytest.raises(AuthenticationError):
        await provider.async_fetch(start, start + timedelta(days=1))
    with pytest.raises(ProviderError, match="503"):
        await provider.async_fetch(start, start + timedelta(days=1))


# --- schedule -----------------------------------------------------------


def hel(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=HEL)


@pytest.mark.parametrize(
    ("now", "have_today", "have_tomorrow", "expected"),
    [
        (hel(14, 9), True, False, hel(14, 13, 45)),  # wait for publish
        (hel(14, 13, 50), True, False, hel(14, 13, 55)),  # poll every 5 min
        (hel(14, 14), True, True, hel(15, 13, 45)),  # done for today
        (hel(15, 0, 30), True, False, hel(15, 13, 45)),  # CET still the 14th
        (hel(14, 9), False, False, hel(14, 9, 5)),  # missing today: retry
    ],
)
def test_next_fetch(
    now: datetime, have_today: bool, have_tomorrow: bool, expected: datetime
) -> None:
    result = next_fetch(now, HEL, have_today=have_today, have_tomorrow=have_tomorrow)
    assert result == expected


# --- Elering ------------------------------------------------------------

from custom_components.electricity_cost.providers.elering import (  # noqa: E402
    EleringProvider,
    parse_prices,
)


def test_parse_elering_hours_then_quarters() -> None:
    """Real answer around the switch to 15-minute prices on 1 Oct 2025."""
    payload = load("elering_2025-09-30.json")
    points = parse_prices(payload, "FI")
    starts = [p.start for p in points]
    assert starts[0] == datetime(2025, 9, 30, 21, tzinfo=UTC)
    # Hourly prices spread over quarters, then real quarters; no gaps.
    assert all(b - a == timedelta(minutes=15) for a, b in pairs(starts))
    first_hour = {p.eur_per_kwh for p in points[:4]}
    assert len(first_hour) == 1
    assert points[0].eur_per_kwh == payload["data"]["fi"][0]["price"] / 1000


def pairs(items: list[datetime]) -> list[tuple[datetime, datetime]]:
    return list(itertools.pairwise(items))


def test_parse_elering_edges() -> None:
    hour = datetime(2025, 1, 1, tzinfo=UTC).timestamp()
    alone = {"success": True, "data": {"fi": [{"timestamp": hour, "price": 50}]}}
    assert len(parse_prices(alone, "FI")) == 4
    gap = {
        "success": True,
        "data": {
            "fi": [
                {"timestamp": hour, "price": 50},
                {"timestamp": hour + 5 * 3600, "price": 60},
            ]
        },
    }
    # A 5-hour hole is missing data, not a 5-hour price.
    assert len(parse_prices(gap, "FI")) == 8
    end = datetime.fromtimestamp(hour, UTC) + timedelta(minutes=30)
    assert len(parse_prices(alone, "FI", end)) == 2
    with pytest.raises(ProviderError, match="success"):
        parse_prices({"success": False}, "FI")
    with pytest.raises(ProviderError, match="unexpected"):
        parse_prices({"success": True, "data": {"fi": [{"price": 1}]}}, "FI")


async def test_elering_fetch_and_errors() -> None:
    payload = load("elering_2025-09-30.json")
    session = FakeSession([FakeResponse(200, payload)])
    provider = EleringProvider(session, "FI")  # type: ignore[arg-type]
    start = datetime(2025, 9, 30, 21, tzinfo=UTC)
    points = await provider.async_fetch(start, start + timedelta(hours=2))
    assert len(points) == 8
    assert session.calls[0]["start"] == "2025-09-30T21:00:00.000Z"
    # One hour past the end, so the last entry's length is known.
    assert session.calls[0]["end"] == "2025-10-01T00:00:00.000Z"

    with pytest.raises(ValueError, match="area"):
        EleringProvider(FakeSession([]), "SE3")  # type: ignore[arg-type]
    failing = EleringProvider(
        FakeSession([FakeResponse(502, None), aiohttp.ClientError("down")]),  # type: ignore[arg-type]
    )
    with pytest.raises(ProviderError, match="502"):
        await failing.async_fetch(start, start + timedelta(hours=1))
    with pytest.raises(ProviderError, match="down"):
        await failing.async_fetch(start, start + timedelta(hours=1))


# --- forecast -----------------------------------------------------------


def test_parse_prediction_takes_off_vat() -> None:
    points = parse_prediction(load("prediction_2026-12-15.json"))
    assert len(points) == 6
    assert points[0].start == datetime(2026, 12, 13, 22, tzinfo=UTC)
    # 16.656 c/kWh incl. 25.5 % VAT -> 0.13272 EUR/kWh excl. VAT
    assert points[0].eur_per_kwh == pytest.approx(0.1665563 / 1.255, abs=1e-6)
    assert [p.start for p in points] == sorted(p.start for p in points)


def test_parse_prediction_skips_part_hours_and_refuses_junk() -> None:
    hour = datetime(2026, 12, 15, tzinfo=UTC).timestamp() * 1000
    points = parse_prediction([[hour, 10.0], [hour + 60_000, 11.0]])
    assert len(points) == 1
    with pytest.raises(ProviderError):
        parse_prediction({"not": "a list"})
    with pytest.raises(ProviderError):
        parse_prediction([[hour]])
    with pytest.raises(ProviderError):
        parse_prediction([["soon", 1.0]])


async def test_prediction_provider_fetches_and_reports_errors() -> None:
    body = load("prediction_2026-12-15.json")
    session = FakeSession([FakeResponse(200, body), FakeResponse(503, None)])
    provider = NordpoolPredictFiProvider(session)  # type: ignore[arg-type]
    assert len(await provider.async_fetch_forecast()) == 6
    with pytest.raises(ProviderError, match="503"):
        await provider.async_fetch_forecast()
    failing = FakeSession([aiohttp.ClientError("down")])
    with pytest.raises(ProviderError, match="down"):
        await NordpoolPredictFiProvider(failing).async_fetch_forecast()  # type: ignore[arg-type]


def commit(sha: str, when: str) -> dict[str, Any]:
    return {"sha": sha, "commit": {"committer": {"date": when}}}


async def test_prediction_history_pages_through_commits() -> None:
    full = [commit(f"a{n}", "2026-12-18T10:00:00Z") for n in range(100)]
    body = load("prediction_2026-12-15.json")
    session = FakeSession(
        [
            FakeResponse(200, full),
            FakeResponse(200, [commit("b", "2026-12-17T07:00:00Z")]),
            FakeResponse(200, body),
        ]
    )
    provider = NordpoolPredictFiProvider(session)  # type: ignore[arg-type]
    versions = await provider.async_fetch_versions(datetime(2026, 12, 1, tzinfo=UTC))
    assert len(versions) == 101
    assert versions[-1].ref == "b"
    assert versions[-1].published_at == datetime(2026, 12, 17, 7, tzinfo=UTC)
    assert session.calls[0]["path"] == "deploy/prediction.json"
    assert session.calls[0]["since"] == "2026-12-01T00:00:00+00:00"
    assert session.calls[1]["page"] == 2
    assert len(await provider.async_fetch_version(versions[-1])) == 6
    with pytest.raises(ProviderError):
        parse_versions({"message": "rate limited"})
    with pytest.raises(ProviderError):
        parse_versions([{"sha": "x"}])
