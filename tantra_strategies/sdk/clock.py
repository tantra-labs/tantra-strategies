"""India Standard Time & calendar cadence helpers (gaps 0011, 0021)."""

from __future__ import annotations

import calendar
import datetime as dt
import re
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
_PERIOD_RE = re.compile(r"^\s*(\d+)\s*([dwmy])\s*$", re.IGNORECASE)


def to_ist(ts: datetime) -> datetime:
    """``ts`` in IST; naive timestamps are taken to already be IST wall-clock time."""
    if ts.tzinfo is None:
        return ts.replace(tzinfo=IST)
    return ts.astimezone(IST)


def parse_period_spec(spec: str) -> tuple[int, str]:
    """Parse a period string like ``1w``, ``2w``, ``3w``, ``1m``, ``2m``, ``3m``, ``2y``."""
    match = _PERIOD_RE.match(spec)
    if not match:
        raise ValueError(
            f"Invalid period {spec!r}; expected e.g. '1w', '2w', '1m', '3m', '2y', '15d'"
        )
    count = int(match.group(1))
    unit = match.group(2).lower()
    if count <= 0:
        raise ValueError(f"Invalid period {spec!r}: multiplier must be positive")
    return count, unit


def _shift_months(day: dt.date, months: int) -> dt.date:
    total_months = day.year * 12 + (day.month - 1) + months
    year, month0 = divmod(total_months, 12)
    month = month0 + 1
    last_day = calendar.monthrange(year, month)[1]
    return dt.date(year, month, min(day.day, last_day))


def add_period(day: dt.date, spec: str) -> dt.date:
    """Shift ``day`` forward by ``spec`` (e.g. ``1m``, ``2w``, ``2y``, ``15d``)."""
    count, unit = parse_period_spec(spec)
    if unit == "d":
        return day + dt.timedelta(days=count)
    if unit == "w":
        return day + dt.timedelta(days=count * 7)
    if unit == "m":
        return _shift_months(day, count)
    return _shift_months(day, count * 12)


def subtract_period(day: dt.date, spec: str) -> dt.date:
    """Shift ``day`` backward by ``spec`` (e.g. ``2y``, ``6m``, ``15d``)."""
    count, unit = parse_period_spec(spec)
    if unit == "d":
        return day - dt.timedelta(days=count)
    if unit == "w":
        return day - dt.timedelta(days=count * 7)
    if unit == "m":
        return _shift_months(day, -count)
    return _shift_months(day, -count * 12)


def periodic_sessions(
    trading_calendar: Sequence[dt.date],
    start: dt.date,
    end: dt.date,
    period: str,
    *,
    max_sessions: int | None = None,
) -> list[dt.date]:
    """Map target period dates in ``[start, end]`` to the first trading session >= target."""
    if not trading_calendar:
        return []
    count, unit = parse_period_spec(period)
    cal = sorted(d for d in trading_calendar if start <= d <= end)
    if not cal:
        return []

    targets: list[dt.date] = []
    step = 0
    while True:
        if max_sessions is not None and len(targets) >= max_sessions:
            break
        if unit == "d":
            target = start + dt.timedelta(days=step * count)
        elif unit == "w":
            target = start + dt.timedelta(days=step * count * 7)
        elif unit == "m":
            target = _shift_months(start, step * count)
        else:
            target = _shift_months(start, step * count * 12)
        if target > cal[-1]:
            break
        targets.append(target)
        step += 1

    sessions: list[dt.date] = []
    used: set[dt.date] = set()
    idx = 0
    for target in targets:
        while idx < len(cal) and cal[idx] < target:
            idx += 1
        if idx < len(cal) and cal[idx] not in used:
            sessions.append(cal[idx])
            used.add(cal[idx])
    return sessions
