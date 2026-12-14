"""When to ask Nord Pool for prices.

Tomorrow's prices appear around 12:45 CET. Asking before that is pointless,
so the integration waits until then and asks every few minutes until
tomorrow is complete; after that it is quiet until the next day.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, tzinfo
from typing import Final
from zoneinfo import ZoneInfo

from ..domain.intervals import ensure_utc

CET: Final = ZoneInfo("Europe/Berlin")
PUBLISH_TIME_CET: Final = time(12, 45)
RETRY: Final = timedelta(minutes=5)


def publish_moment(now: datetime, tz: tzinfo) -> datetime:
    """When the prices for the site's tomorrow are published.

    Judged by the site's calendar day, so 00:30 in Helsinki (still the day
    before in CET) already waits for the coming afternoon.
    """
    local_day = ensure_utc(now).astimezone(tz).date()
    return datetime.combine(local_day, PUBLISH_TIME_CET, CET)


def next_fetch(
    now: datetime,
    tz: tzinfo,
    *,
    have_today: bool,
    have_tomorrow: bool,
    retry: timedelta = RETRY,
) -> datetime:
    """Return when to fetch next.

    - Missing today's prices (first start, outage): retry soon.
    - Before publish time: wait for it.
    - After publish time without tomorrow: retry every ``retry``.
    - Tomorrow already known: wait for the next publish time.
    """
    now = ensure_utc(now)
    if not have_today:
        return now + retry
    publish = publish_moment(now, tz)
    if have_tomorrow:
        return publish_moment(now + timedelta(days=1), tz).astimezone(now.tzinfo)
    if now < publish:
        return publish.astimezone(now.tzinfo)
    return now + retry
