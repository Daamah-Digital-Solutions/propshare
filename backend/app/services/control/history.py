"""Reports as they were at the end of a month (Control Center S-52, DF-17; REQ-110, REQ-109).

Three figures are kept at every month end, by the cron right after the month ends:

* **holdings**: the units each member held in each property, at the unit price in force then;
* **balances**: each member's wallet balance;
* **arrears**: every installment that was due on or before the month's last day and not paid by
  its end.

A month that was kept is read from its snapshot. When the cron was down over a month end, the
next run keeps every month missed since the last one kept. A month with no snapshot (one
before the first) is rebuilt where the records allow it, and says so:

* holdings from the unit ledger (``ownership_ledger``: every movement up to the month end);
* balances from the wallet ledger, walked back from today's balance exactly as an investor's
  statement does (``statement_service``: balance now less every movement after the month end);
* arrears cannot be rebuilt (an installment's state at a past date is not recorded): "not
  available", never 0.

Holdings and balances are worked out the same way when a month is kept, so a snapshot taken late
(the cron was down, or the first run after the release keeps the month before it) still holds
the month-end figures. Arrears are read when the snapshot is taken: an installment paid after
the month end still counts (its ``paid_at`` says when), but a plan cancelled, split or handed
over between the month end and the snapshot reads as it is at the snapshot; the cron runs every
few minutes, so that window is short, and a snapshot taken more than a day late says so
(``LATE``).
"""

from __future__ import annotations

import datetime as dt
import decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import session_scope
from app.core.errors import AppError
from app.models import SnapshotRun
from app.services.control.access import PERSONAL, Staff
from app.services.control.export import check_size, csv_download
from app.services.control.investor_file import _money

KINDS = ("holdings", "wallets", "arrears")
AREA = {"holdings": "after_sales", "wallets": "finance", "arrears": "after_sales"}
LIST_MAX = 200  # rows shown on the page; the download has them all
OLDEST = dt.date(2000, 1, 1)

HEADER: dict[str, tuple[str, ...]] = {
    "holdings": (
        "Account id",
        "Member",
        "Member email",
        "Property",
        "Units",
        "Unit price at the month end (USD)",
        "Value (USD)",
    ),
    "wallets": ("Account id", "Member", "Member email", "Wallet balance (USD)"),
    "arrears": (
        "Account id",
        "Member",
        "Member email",
        "Property",
        "Plan",
        "Installment",
        "Due",
        "Amount (USD)",
        "Days late at the month end",
    ),
}
TITLE = {
    "holdings": "Holdings at the end of a month (R-29)",
    "wallets": "Wallet balances at the end of a month (R-29)",
    "arrears": "Installment arrears at the end of a month (R-29)",
}
SOURCE_WORDS = {
    "snapshot": "the month-end snapshot",
    "ledger": "rebuilt from the ledger (no snapshot was kept for this month)",
}
LATE = dt.timedelta(days=1)  # a snapshot taken later than this after the month end says so
BACKFILL_MAX = 24  # months a late cron keeps at once (the most recent ones)

# the unit price in force at :end: the last change before it, else the price the first change
# after it replaced, else the price today (it never changed)
_PRICE_AT = (
    "coalesce("
    "(SELECT pp.price FROM property_prices pp WHERE pp.property_id = p.id"
    " AND pp.effective_from < :end ORDER BY pp.effective_from DESC LIMIT 1),"
    "(SELECT pp.previous_price FROM property_prices pp WHERE pp.property_id = p.id"
    " AND pp.effective_from >= :end ORDER BY pp.effective_from LIMIT 1),"
    "p.unit_price)"
)
_HOLDINGS = (
    "SELECT l.user_id, l.property_id, SUM(l.units)::int AS units, "
    f"(SELECT {_PRICE_AT} FROM properties p WHERE p.id = l.property_id) AS unit_price "
    "FROM ownership_ledger l WHERE l.created_at < :end "
    "GROUP BY l.user_id, l.property_id HAVING SUM(l.units) > 0"
)
# balance at :end = balance now less every movement from :end on (the wallet invariant
# balance == SUM(transactions.amount) is checked nightly by reconciliation)
_BALANCES = (
    "SELECT w.user_id, (w.balance - coalesce(a.moved, 0)) AS balance FROM wallets w "
    "LEFT JOIN (SELECT t.user_id, SUM(t.amount) AS moved FROM transactions t"
    " WHERE t.created_at >= :end GROUP BY t.user_id) a ON a.user_id = w.user_id "
    "WHERE w.balance - coalesce(a.moved, 0) <> 0"
    " AND w.user_id IN (SELECT id FROM users WHERE created_at < :end)"
)
_ARREARS = (
    "SELECT ip.id AS payment_id, ip.plan_id, pl.investor_id AS user_id, pl.property_id,"
    " ip.seq, ip.due_date, ip.total_amount AS amount "
    "FROM installment_payments ip JOIN installment_plans pl ON pl.id = ip.plan_id "
    "WHERE ip.due_date <= :as_of AND (ip.status <> 'paid' OR ip.paid_at >= :end)"
    " AND ip.status <> 'cancelled' AND pl.created_at < :end"
    " AND pl.status NOT IN ('pending_payment', 'pending_review', 'cancelled')"
)

_REAL_USER = "u.is_test IS NOT TRUE"  # a member removed since counts as real
_REAL_PROPERTY = "(p.is_test OR p.content @> '{\"sample\": true}'::jsonb) IS NOT TRUE"


def last_month_end(today: dt.date) -> dt.date:
    """The last day of the month before ``today``'s."""
    return today.replace(day=1) - dt.timedelta(days=1)


def _end(as_of: dt.date) -> dt.datetime:
    """The moment the month ended: midnight UTC after its last day."""
    nxt = as_of + dt.timedelta(days=1)
    return dt.datetime(nxt.year, nxt.month, nxt.day, tzinfo=dt.UTC)


def month_end(month: str | None, today: dt.date | None = None) -> dt.date:
    """The last day of a month given as YYYY-MM; none = the month that ended last."""
    today = today or dt.datetime.now(dt.UTC).date()
    if not month:
        return last_month_end(today)
    try:
        year, mon = (int(x) for x in month.split("-"))
        first = dt.date(year, mon, 1)
    except ValueError as exc:
        raise AppError("CC_BAD_MONTH", "Choose a month as YYYY-MM.", status_code=422) from exc
    if first < OLDEST:
        raise AppError("CC_BAD_MONTH", "Choose a month from the year 2000 on.", status_code=422)
    nxt = (first + dt.timedelta(days=32)).replace(day=1)
    if nxt > today:
        raise AppError("CC_BAD_MONTH", "Choose a month that has ended.", status_code=422)
    return nxt - dt.timedelta(days=1)


def _kind(kind: str) -> str:
    if kind not in KINDS:
        raise AppError("CC_BAD_KIND", "There is no such list.", status_code=422)
    return kind


# ------------------------------------------------------------------------------------ keeping
def _months_after(kept: dt.date | None, last: dt.date) -> list[dt.date]:
    """The month ends after ``kept`` up to ``last`` (only ``last`` when nothing was kept yet:
    snapshots start with the release), the most recent BACKFILL_MAX of them."""
    if kept is None or kept >= last:
        return [] if kept == last else [last]
    out: list[dt.date] = []
    day = last
    while day > kept and len(out) < BACKFILL_MAX:
        out.append(day)
        day = day.replace(day=1) - dt.timedelta(days=1)
    return sorted(out)


async def capture(session: AsyncSession, now: dt.datetime | None = None) -> list[dt.date]:
    """Keep the month that ended last, and any month the cron missed since the last one kept;
    each once (a second run finds it kept). Returns the months this run kept."""
    now = now or dt.datetime.now(dt.UTC)
    kept = await session.scalar(select(func.max(SnapshotRun.as_of)))
    done = []
    for as_of in _months_after(kept, last_month_end(now.date())):
        if await _keep(session, as_of, now):
            done.append(as_of)
    return done


async def _keep(session: AsyncSession, as_of: dt.date, now: dt.datetime) -> bool:
    made = await session.scalar(
        insert(SnapshotRun)
        .values(as_of=as_of, taken_at=now)
        .on_conflict_do_nothing()
        .returning(SnapshotRun.as_of)
    )
    if made is None:
        return False
    p = {"as_of": as_of, "end": _end(as_of)}
    counts = {}
    for table, sql, cols in (
        ("snapshot_holdings", _HOLDINGS, "user_id, property_id, units, unit_price"),
        ("snapshot_wallet_balances", _BALANCES, "user_id, balance"),
        (
            "snapshot_installment_arrears",
            _ARREARS,
            "payment_id, plan_id, user_id, property_id, seq, due_date, amount",
        ),
    ):
        done = await session.execute(
            text(f"INSERT INTO {table} (as_of, {cols}) SELECT :as_of, {cols} FROM ({sql}) s"), p
        )
        counts[table] = done.rowcount  # type: ignore[attr-defined]
    run = await session.get(SnapshotRun, as_of)
    assert run is not None
    run.holdings = counts["snapshot_holdings"]
    run.balances = counts["snapshot_wallet_balances"]
    run.arrears = counts["snapshot_installment_arrears"]
    return True


async def run_monthly() -> list[dt.date]:
    """Cron (inside the downloads cron): keep the months that ended since the last kept."""
    async with session_scope() as session:
        return await capture(session)


# ------------------------------------------------------------------------------------ reading
async def _run(session: AsyncSession, as_of: dt.date) -> SnapshotRun | None:
    return await session.get(SnapshotRun, as_of)


async def _rows(
    session: AsyncSession, kind: str, as_of: dt.date, *, kept: bool, include_test: bool
) -> list[Any]:
    """The month's rows, from its snapshot when kept, else rebuilt (arrears never are)."""
    p: dict[str, Any] = {"as_of": as_of, "end": _end(as_of)}
    if kind == "holdings":
        src = "(SELECT * FROM snapshot_holdings WHERE as_of = :as_of)" if kept else f"({_HOLDINGS})"
        where = "TRUE" if include_test else f"{_REAL_USER} AND {_REAL_PROPERTY}"
        sql = (
            "SELECT s.user_id, u.full_name, u.email, s.property_id, p.title, s.units,"
            f" s.unit_price FROM {src} s LEFT JOIN users u ON u.id = s.user_id"
            f" LEFT JOIN properties p ON p.id = s.property_id WHERE {where}"
            " ORDER BY u.email, p.title"
        )
    elif kind == "wallets":
        src = (
            "(SELECT * FROM snapshot_wallet_balances WHERE as_of = :as_of)"
            if kept
            else f"({_BALANCES})"
        )
        where = "TRUE" if include_test else _REAL_USER
        sql = (
            "SELECT s.user_id, u.full_name, u.email, s.balance"
            f" FROM {src} s LEFT JOIN users u ON u.id = s.user_id WHERE {where}"
            " ORDER BY s.balance DESC, u.email"
        )
    else:
        where = "TRUE" if include_test else f"{_REAL_USER} AND {_REAL_PROPERTY}"
        sql = (
            "SELECT s.user_id, u.full_name, u.email, s.property_id, p.title, s.plan_id, s.seq,"
            " s.due_date, s.amount FROM snapshot_installment_arrears s"
            " LEFT JOIN users u ON u.id = s.user_id"
            " LEFT JOIN properties p ON p.id = s.property_id"
            f" WHERE s.as_of = :as_of AND {where} ORDER BY s.due_date, u.email, s.seq"
        )
    return list((await session.execute(text(sql), p)).all())


def _line(kind: str, row: Any, as_of: dt.date, staff: Staff) -> list[Any]:
    who = [str(row.user_id), staff.show(row.full_name, PERSONAL) or "",
           staff.show(row.email, PERSONAL) or ""]  # fmt: skip
    if kind == "holdings":
        price = row.unit_price
        value = price * row.units if price is not None else None
        return [*who, row.title or "", row.units, _money(price) if price is not None else "",
                _money(value) if value is not None else ""]  # fmt: skip
    if kind == "wallets":
        return [*who, _money(row.balance)]
    return [*who, row.title or "", str(row.plan_id),
            "Down payment" if row.seq == 0 else row.seq, row.due_date.isoformat(),
            _money(row.amount), (as_of - row.due_date).days]  # fmt: skip


def _totals(kind: str, rows: list[Any]) -> dict[str, Any]:
    members = len({r.user_id for r in rows})
    if kind == "holdings":
        value = sum(
            (r.unit_price * r.units for r in rows if r.unit_price is not None),
            start=decimal.Decimal(0),
        )
        return {"members": members, "units": sum(r.units for r in rows), "value": _money(value)}
    if kind == "wallets":
        total = sum((r.balance for r in rows), start=decimal.Decimal(0))
        return {"members": members, "amount": _money(total)}
    total = sum((r.amount for r in rows), start=decimal.Decimal(0))
    return {"members": members, "installments": len(rows), "amount": _money(total)}


async def _read(
    session: AsyncSession, kind: str, month: str | None, include_test: bool
) -> tuple[dt.date, SnapshotRun | None, list[Any] | None]:
    as_of = month_end(month)
    run = await _run(session, as_of)
    if run is None and kind == "arrears":
        return as_of, None, None  # not available: arrears are never rebuilt
    rows = await _rows(session, kind, as_of, kept=run is not None, include_test=include_test)
    return as_of, run, rows


def _iso(at: dt.datetime | None) -> str | None:
    return at.astimezone(dt.UTC).isoformat() if at else None


async def page(
    session: AsyncSession,
    staff: Staff,
    *,
    kind: str,
    month: str | None = None,
    include_test: bool = False,
) -> dict[str, Any]:
    """S-52: one list as it was at a month end, its totals and where it was read from."""
    staff.require(AREA[_kind(kind)])
    as_of, run, rows = await _read(session, kind, month, include_test)
    kept = (
        (await session.execute(select(SnapshotRun).order_by(SnapshotRun.as_of.desc()).limit(36)))
        .scalars()
        .all()
    )
    first = await session.scalar(select(SnapshotRun.as_of).order_by(SnapshotRun.as_of).limit(1))
    out: dict[str, Any] = {
        "kind": kind,
        "as_of": as_of.isoformat(),
        "source": None if rows is None else ("snapshot" if run else "ledger"),
        "taken_at": _iso(run.taken_at) if run else None,
        "taken_late": bool(run and run.taken_at - _end(as_of) > LATE),
        "first_snapshot": first.isoformat() if first else None,
        "header": list(HEADER[kind]),
        "total": None if rows is None else len(rows),
        "totals": None if rows is None else _totals(kind, rows),
        "rows": [] if rows is None else [_line(kind, r, as_of, staff) for r in rows[:LIST_MAX]],
        "opens_file": staff.can_view("parties"),
        "months": [
            {
                "as_of": r.as_of.isoformat(),
                "taken_at": _iso(r.taken_at),
                "holdings": r.holdings,
                "balances": r.balances,
                "arrears": r.arrears,
            }
            for r in kept
        ],
    }
    return out


async def export_csv(
    session: AsyncSession,
    staff: Staff,
    *,
    kind: str,
    month: str | None = None,
    include_test: bool = False,
    ip: str | None = None,
) -> tuple[bytes, str]:
    """R-29: one list as it was at a month end (all its rows)."""
    staff.require_export(AREA[_kind(kind)])
    as_of, run, rows = await _read(session, kind, month, include_test)
    if rows is None:
        raise AppError(
            "CC_NOT_AVAILABLE",
            "Not available: installment arrears are kept from the first month-end snapshot on, "
            "and this month has none.",
            status_code=422,
        )
    check_size(len(rows))
    source = SOURCE_WORDS["snapshot" if run else "ledger"]
    if run:
        source += f" taken {run.taken_at.astimezone(dt.UTC):%Y-%m-%d %H:%M} UTC"
        if run.taken_at - _end(as_of) > LATE and kind == "arrears":
            source += " (taken late: a plan changed since the month end reads as it was then)"
    return await csv_download(
        session,
        staff,
        list_key=f"history_{kind}",
        title=TITLE[kind],
        entity_type="cc_list",
        filters_text=f"as at {as_of.isoformat()} (end of day, UTC); source: {source}; "
        + ("test data included" if include_test else "test data left out"),
        header=HEADER[kind],
        rows=[_line(kind, r, as_of, staff) for r in rows],
        ip=ip,
        file_stem=f"{kind}-{as_of.isoformat()}",
    )
