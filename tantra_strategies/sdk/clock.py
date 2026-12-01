"""India Standard Time helpers shared by session-aware strategies (gap 0011)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def to_ist(ts: datetime) -> datetime:
    """``ts`` in IST; naive timestamps are taken to already be IST wall-clock time."""
    if ts.tzinfo is None:
        return ts.replace(tzinfo=IST)
    return ts.astimezone(IST)
