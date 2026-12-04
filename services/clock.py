"""Current time in Boston. Times are stored as local ISO strings ("2026-12-05T14:00").

Tests replace `now` to control holds, reminders and availability.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/New_York")
FMT = "%Y-%m-%dT%H:%M"


def _real_now():
    return datetime.now(TZ).replace(tzinfo=None, second=0, microsecond=0)


_override = None


def now():
    return _override if _override is not None else _real_now()


def set_now(value):
    """Freeze the clock (tests). Pass None to go back to real time."""
    global _override
    _override = value


def iso(dt):
    return dt.strftime(FMT)


def parse(text):
    return datetime.strptime(text[:16], FMT)
