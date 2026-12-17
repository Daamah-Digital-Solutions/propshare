"""Day boundaries for the Control Center's period filters (UTC)."""

from __future__ import annotations

import datetime as dt

from app.core.errors import AppError


def day_start(day: dt.date) -> dt.datetime:
    return dt.datetime.combine(day, dt.time.min, dt.UTC)


def day_after(day: dt.date) -> dt.datetime:
    """The start of the day after ``day``: the exclusive end of a period that ends on it. The
    last date there is has no day after; it is refused, not a server error."""
    if day >= dt.date.max:
        raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422)
    return day_start(day + dt.timedelta(days=1))
