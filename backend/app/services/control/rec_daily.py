"""The records' daily work, run by the downloads cron (``POST /cc/exports/run``) at most once a
day: recurring expenses made as drafts, renewal alerts, rights expiry alerts."""

from __future__ import annotations

import datetime as dt
import logging

from sqlalchemy import select

from app.core.db import session_scope
from app.models import CcSetting
from app.services.control.rec_common import today

log = logging.getLogger(__name__)
KEY = "records.last_daily_run"


async def run_daily(on: dt.date | None = None, *, force: bool = False) -> dict[str, int] | None:
    """Do the day's work once (``force`` runs it again on the same day). Each part runs on its
    own, so one failing never stops the others."""
    from app.services.control import rec_assets, rec_expenses, rec_rights

    on = on or today()
    async with session_scope() as session:
        row = (
            await session.execute(select(CcSetting).where(CcSetting.key == KEY).with_for_update())
        ).scalar_one_or_none()
        if row is None:
            row = CcSetting(key=KEY, value=None)
            session.add(row)
        if not force and row.value == on.isoformat():
            return None
        row.value = on.isoformat()
    out: dict[str, int] = {}
    for name, job in (
        ("recurring_expenses", rec_expenses.run_recurring),
        ("renewal_alerts", rec_assets.run_alerts),
        ("rights_alerts", rec_rights.run_alerts),
    ):
        try:
            async with session_scope() as session:
                out[name] = await job(session, on)
        except Exception:  # noqa: BLE001 — never in the way of the other parts or the cron
            log.exception("cc.records.%s_failed", name)
            out[name] = -1
    return out
