"""The business's own clock. Days, weeks and months in reports follow it, not the server's clock
(the server online runs on UTC, so an evening check in New York would land on the next day).

APP_TZ sets the zone (default America/New_York). Without the tz database (a plain Windows Python has none)
US Eastern time is worked out by its rule: clocks change on the 2nd Sunday of March and the 1st Sunday of November.
"""
import datetime as dt
import os

NAME = os.getenv("APP_TZ", "America/New_York")

try:
    from zoneinfo import ZoneInfo
    _ZONE = ZoneInfo(NAME)
except Exception:  # noqa: BLE001 - no tz database on this machine
    _ZONE = None


def _nth_sunday(year: int, month: int, n: int) -> dt.date:
    d = dt.date(year, month, 1)
    return d + dt.timedelta(days=(6 - d.weekday()) % 7 + 7 * (n - 1))


def _eastern_offset(utc: dt.datetime) -> dt.timedelta:
    start = dt.datetime.combine(_nth_sunday(utc.year, 3, 2), dt.time(7))   # 2:00 EST = 07:00 UTC
    end = dt.datetime.combine(_nth_sunday(utc.year, 11, 1), dt.time(6))    # 2:00 EDT = 06:00 UTC
    return dt.timedelta(hours=-4 if start <= utc < end else -5)


def local(ts: float | None = None) -> dt.datetime:
    """The business's local date and time (naive) for a Unix time. Default: now."""
    utc = dt.datetime.fromtimestamp(ts, dt.timezone.utc) if ts is not None else dt.datetime.now(dt.timezone.utc)
    if _ZONE is not None:
        return utc.astimezone(_ZONE).replace(tzinfo=None)
    naive = utc.replace(tzinfo=None)
    return naive + _eastern_offset(naive)


def day(ts: float | None = None) -> str:
    """'2026-12-19' in the business's time zone."""
    return local(ts).strftime("%Y-%m-%d")


def today() -> dt.date:
    return local().date()


def _to_ts(naive_local: dt.datetime) -> float:
    if _ZONE is not None:
        return naive_local.replace(tzinfo=_ZONE).timestamp()
    guess = naive_local.replace(tzinfo=dt.timezone.utc).timestamp()
    off = _eastern_offset(naive_local + dt.timedelta(hours=5))
    return guess - off.total_seconds()


def month_start(ts: float | None = None) -> float:
    """Unix time of the first moment of the business's current month."""
    n = local(ts)
    return _to_ts(dt.datetime(n.year, n.month, 1))


def week_start(ts: float) -> str:
    """The Monday of that week, as a date, in the business's time zone."""
    n = local(ts).date()
    return (n - dt.timedelta(days=n.weekday())).isoformat()
