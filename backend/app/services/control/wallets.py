"""The wallets list and a wallet's statement (S-39 / S-40; REQ-076 … REQ-078, AC-17).

S-39: every wallet with what is available to spend (``balance``) and what is held for
withdrawals in flight (``pending_balance``), and two checks against the ledger:

* the balance against the sum of its wallet entries (``transactions``): the wallet service
  keeps them equal, so a difference is an error to look at;
* what is held against the withdrawals still in flight (the same rule as the daily
  reconciliation, ``reconciliation_service``);

and how many of its entries do not name the event that made them (DF-03): those show as
"unknown".

S-40: a wallet's movements over a period. The opening balance is the sum of every entry before
the period, read forward from the ledger; the closing is the opening plus the period's
entries; the entries after the period, added to the closing, give the balance today. AC-17
holds when that equals the wallet's balance (``ties_to_wallet``); each entry carries its source
(``source_type`` / ``source_id``) or is counted as unknown.

Amounts are USD (Q-06). Test accounts (DF-02) are left out unless asked for.
"""

from __future__ import annotations

import datetime as dt
import decimal
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import Transaction, Wallet
from app.models.identity import User
from app.models.withdrawals import Withdrawal
from app.services.control.access import PERSONAL, Staff
from app.services.control.dates import day_after
from app.services.control.export import check_size, csv_download
from app.services.control.investor_activity import _description
from app.services.control.investor_file import _iso, _money

AREA = "finance"
LIST_MAX = 500
STATEMENT_MAX = 2_000
PERIOD_MAX_DAYS = 3660
# withdrawals whose money is still held (reconciliation_service, check "pending_balance")
IN_FLIGHT = ("pending_review", "approved", "processing")
LISTS = ("balance", "held", "mismatch", "unknown_source")
_ZERO = decimal.Decimal("0")


@dataclass(frozen=True)
class Filters:
    has: str | None = None  # one of LISTS
    include_test: bool = False


def _ledger():
    return (
        select(
            Transaction.user_id.label("user_id"),
            func.sum(Transaction.amount).label("total"),
            func.count().filter(Transaction.source_type.is_(None)).label("unknown"),
            func.max(Transaction.created_at).label("last_at"),
        )
        .group_by(Transaction.user_id)
        .subquery()
    )


def _in_flight():
    return (
        select(
            Withdrawal.user_id.label("user_id"),
            func.sum(Withdrawal.amount).label("held"),
        )
        .where(Withdrawal.status.in_(IN_FLIGHT))
        .group_by(Withdrawal.user_id)
        .subquery()
    )


def _parts():
    led, fl = _ledger(), _in_flight()
    ledger_total = func.coalesce(led.c.total, 0)
    in_flight = func.coalesce(fl.c.held, 0)
    unknown = func.coalesce(led.c.unknown, 0)
    lists = {
        "balance": Wallet.balance > 0,
        "held": Wallet.pending_balance > 0,
        "mismatch": or_(Wallet.balance != ledger_total, Wallet.pending_balance != in_flight),
        "unknown_source": unknown > 0,
    }
    return led, fl, ledger_total, in_flight, unknown, lists


def _cond(f: Filters) -> list:
    if f.has and f.has not in LISTS:
        raise AppError("CC_BAD_FILTER", "Unknown wallet list.", status_code=422)
    return [] if f.include_test else [User.is_test.is_(False)]


def _joined(led, fl, *cols):
    return (
        select(*cols)
        .select_from(Wallet)
        .join(User, User.id == Wallet.user_id)
        .outerjoin(led, led.c.user_id == Wallet.user_id)
        .outerjoin(fl, fl.c.user_id == Wallet.user_id)
    )


async def _read(
    session: AsyncSession, staff: Staff, f: Filters, *, limit: int | None
) -> dict[str, Any]:
    led, fl, ledger_total, in_flight, unknown, lists = _parts()
    cond = _cond(f)
    counts_q = _joined(
        led,
        fl,
        func.count(),
        func.coalesce(func.sum(Wallet.balance), 0),
        func.coalesce(func.sum(Wallet.pending_balance), 0),
        *[func.count().filter(c) for c in lists.values()],
    ).where(*cond)
    n, available, held, *per = (await session.execute(counts_q)).one()
    if f.has:
        cond.append(lists[f.has])
    total = int(await session.scalar(_joined(led, fl, func.count()).where(*cond)) or 0)
    rows_q = (
        _joined(led, fl, Wallet, User, ledger_total, in_flight, unknown, led.c.last_at)
        .where(*cond)
        .order_by(Wallet.balance.desc(), Wallet.pending_balance.desc(), Wallet.user_id)
    )
    got = (await session.execute(rows_q.limit(limit) if limit else rows_q)).all()
    return {
        "has": f.has,
        "wallets": int(n),
        "available": _money(available),
        "held": _money(held),
        "lists": {k: int(v) for k, v in zip(lists, per, strict=True)},
        "total": total,
        "rows": [
            {
                "id": str(u.id),
                "name": staff.show(u.full_name, PERSONAL),
                "email": staff.show(u.email, PERSONAL, "email"),
                "available": _money(w.balance),
                "held": _money(w.pending_balance),
                "invested": _money(w.total_invested),
                "returns": _money(w.total_returns),
                "ledger": _money(lt),
                "difference": _money(w.balance - lt),
                "in_flight": _money(fl_),
                "held_difference": _money(w.pending_balance - fl_),
                "unknown_entries": int(unk),
                "last_entry_at": _iso(last),
                "test": bool(u.is_test),
            }
            for w, u, lt, fl_, unk, last in got
        ],
    }


async def wallets(session: AsyncSession, staff: Staff, f: Filters) -> dict[str, Any]:
    """S-39: the wallets, largest first, with the ledger checks."""
    staff.require(AREA)
    return await _read(session, staff, f, limit=LIST_MAX)


async def wallets_csv(
    session: AsyncSession, staff: Staff, f: Filters, *, ip: str | None = None
) -> tuple[bytes, str]:
    staff.require_export(AREA)
    check_size((await _read(session, staff, f, limit=1))["total"])
    data = await _read(session, staff, f, limit=None)
    filters = [f"list={f.has}"] if f.has else []
    filters.append("test data included" if f.include_test else "test data left out")
    return await csv_download(
        session,
        staff,
        list_key="wallets",
        title="Wallets",
        entity_type="wallet",
        filters_text=", ".join(filters),
        header=["Account id", "Name", "Email", "Available", "Held", "Invested", "Returns",
                "Ledger total", "Difference to the ledger", "Withdrawals in flight",
                "Difference to the withdrawals", "Entries without a source", "Last entry (UTC)"],
        rows=[[r["id"], r["name"] or "", r["email"] or "", r["available"], r["held"],
               r["invested"], r["returns"], r["ledger"], r["difference"], r["in_flight"],
               r["held_difference"], r["unknown_entries"], r["last_entry_at"] or ""]
              for r in data["rows"]],
        ip=ip,
    )  # fmt: skip


# --------------------------------------------------------------------------- S-40 statement
def _bounds(start: dt.date | None, end: dt.date | None):
    if start and end and start > end:
        raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422)
    if start and end and (end - start).days > PERIOD_MAX_DAYS:
        raise AppError("CC_BAD_FILTER", "The period is too long.", status_code=422)
    lo = dt.datetime.combine(start, dt.time.min, dt.UTC) if start else None
    hi = day_after(end) if end else None
    return lo, hi


async def statement(
    session: AsyncSession,
    staff: Staff,
    user_id: str,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
) -> dict[str, Any]:
    """S-40: one wallet over a period, with AC-17's check."""
    staff.require(AREA)
    try:
        uid = uuid.UUID(user_id)
    except ValueError as exc:
        raise AppError("CC_NOT_FOUND", "No such wallet.", status_code=404) from exc
    got = (
        await session.execute(
            select(Wallet, User).join(User, User.id == Wallet.user_id).where(Wallet.user_id == uid)
        )
    ).one_or_none()
    if got is None:
        raise AppError("CC_NOT_FOUND", "No such wallet.", status_code=404)
    w, u = got
    lo, hi = _bounds(start, end)
    mine = Transaction.user_id == uid

    async def _sum(*cond) -> decimal.Decimal:
        v = await session.scalar(select(func.sum(Transaction.amount)).where(mine, *cond))
        return decimal.Decimal(v or 0)

    opening = await _sum(Transaction.created_at < lo) if lo is not None else _ZERO
    period = [mine]
    if lo is not None:
        period.append(Transaction.created_at >= lo)
    if hi is not None:
        period.append(Transaction.created_at < hi)
    count = int(await session.scalar(select(func.count()).where(*period)) or 0)
    if count > STATEMENT_MAX:
        raise AppError(
            "CC_TOO_MANY",
            f"This period has more than {STATEMENT_MAX} entries. Choose a shorter period.",
            status_code=422,
            details={"entries": count, "max": STATEMENT_MAX},
        )
    entries = list(
        await session.scalars(
            select(Transaction)
            .where(*period)
            # rows booked together (a purchase and its fee) list the principal first
            # rows of one database transaction share their time: credits before debits, so
            # the running balance never dips below what was there
            .order_by(
                Transaction.created_at,
                Transaction.type == "fee",
                Transaction.amount.desc(),
                Transaction.id,
            )
        )
    )
    running = opening
    rows = []
    money_in = money_out = _ZERO
    for t in entries:
        amount = decimal.Decimal(t.amount)
        running += amount
        if amount >= 0:
            money_in += amount
        else:
            money_out += amount
        rows.append(
            {
                "id": str(t.id),
                "at": _iso(t.created_at),
                "type": str(getattr(t.type, "value", t.type)),
                "amount": _money(amount),
                "running": _money(running),
                "status": t.status,
                "description": _description(staff, t.description),
                "source_type": t.source_type,
                "source_id": str(t.source_id) if t.source_id else None,
            }
        )
    closing = running
    # the balance and the whole ledger read in one statement, so an entry booked while this
    # page is read cannot show as a difference
    balance_now, ledger_all = (
        await session.execute(
            select(
                Wallet.balance,
                select(func.coalesce(func.sum(Transaction.amount), 0))
                .where(mine)
                .scalar_subquery(),
            ).where(Wallet.user_id == uid)
        )
    ).one()
    ledger_all = decimal.Decimal(ledger_all)
    return {
        "party": {
            "id": str(u.id),
            "name": staff.show(u.full_name, PERSONAL),
            "email": staff.show(u.email, PERSONAL, "email"),
        },
        "start": start.isoformat() if start else None,
        "end": end.isoformat() if end else None,
        "opening": _money(opening),
        "money_in": _money(money_in),
        "money_out": _money(money_out),
        "closing": _money(closing),
        "after_period": _money(ledger_all - closing),
        "balance_now": _money(balance_now),
        "held_now": _money(w.pending_balance),
        # AC-17: the ledger read forward reaches the wallet's balance
        "ties_to_wallet": ledger_all == balance_now,
        "difference": _money(balance_now - ledger_all),
        "unknown_entries": sum(1 for r in rows if r["source_type"] is None),
        "entries": rows,
    }
