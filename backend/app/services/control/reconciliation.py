"""Bank reconciliation and the money differences (S-35 / S-36; REQ-071, DF-07, AC-16).

S-35: a platform bank account's statements, imported as CSV or Excel, every line as the bank
wrote it with its result (matched to a deposit claim or a withdrawal, open, duplicate,
reversed, excluded); staff import a statement, match a line by hand to one of the records that
fit it, undo a match (with a reason), exclude a line that is no customer movement (with a
note), pair a line with the one that reversed it, or reopen a line. The work itself is done by
``bank_reconciliation_service`` (it locks the account, never moves money, writes the audit
record); this module reads for the screens and checks the role.

S-36: what does not agree: the open lines (money the bank shows that no record explains), the
duplicates and the reversed pairs, and the other way round, the platform's records the bank
does not show: a bank-transfer deposit confirmed, or a manual bank withdrawal paid, inside the
period of a statement of its account but matched to no line.

A line's description and reference are bank data, its counterparty a person's name: a role
that does not see them gets them masked. Test accounts (DF-02) are left out of the records
unless asked for.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Text, cast, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import Payment, PlatformBankAccount
from app.models.reconciliation import BankStatementImport, BankStatementLine, ReconciliationMatch
from app.models.withdrawals import Withdrawal
from app.services import bank_reconciliation_service as engine
from app.services.control.access import BANK, PERSONAL, Staff
from app.services.control.bank_desk import _not_test, _person, _users, _uuid
from app.services.control.export import check_size, csv_download
from app.services.control.investor_file import _iso, _money
from app.services.control.sql import among

AREA = "finance"
LIST_MAX = 500
PERIOD_MAX_DAYS = 3660
STATES = ("unmatched", "matched", "duplicate", "reversed", "excluded")
DIRECTIONS = ("in", "out")
DATE_ORDERS = ("dmy", "mdy")


def _account_label(staff: Staff, a: PlatformBankAccount | None) -> str | None:
    if a is None:
        return None
    number = staff.show(a.iban or a.account_number, BANK)
    return " · ".join(x for x in (a.bank_name, number, a.currency) if x)


async def _accounts(session: AsyncSession) -> dict[uuid.UUID, PlatformBankAccount]:
    return {
        a.id: a
        for a in await session.scalars(
            select(PlatformBankAccount).order_by(
                PlatformBankAccount.is_active.desc(), PlatformBankAccount.sort_order
            )
        )
    }


# ----------------------------------------------------------------------------- statements


async def statements(
    session: AsyncSession, staff: Staff, *, account: str | None = None
) -> dict[str, Any]:
    """The platform's accounts, and the statements imported, newest first, each with its
    lines by result."""
    staff.require(AREA)
    acct_id = _uuid(account, "account")
    accts = await _accounts(session)
    q = select(BankStatementImport).order_by(BankStatementImport.imported_at.desc())
    if acct_id:
        q = q.where(BankStatementImport.bank_account_id == acct_id)
    total = await session.scalar(select(func.count()).select_from(q.subquery()))
    imps = list(await session.scalars(q.limit(LIST_MAX)))
    by_state: dict[uuid.UUID, dict[str, int]] = {}
    if imps:
        for iid, state, n in await session.execute(
            select(BankStatementLine.import_id, BankStatementLine.status, func.count())
            .where(among(BankStatementLine.import_id, [i.id for i in imps]))
            .group_by(BankStatementLine.import_id, BankStatementLine.status)
        ):
            by_state.setdefault(iid, {})[state] = int(n)
    who = await _users(session, {i.imported_by for i in imps})
    return {
        "accounts": [
            {
                "id": str(a.id),
                "label": _account_label(staff, a),
                "currency": a.currency,
                "active": a.is_active,
                # automatic matching works for a USD account (claims are in USD)
                "auto_match": (a.currency or "").upper() == engine.MATCH_CURRENCY,
            }
            for a in accts.values()
        ],
        "total": int(total or 0),
        "rows": [
            {
                "id": str(i.id),
                "account": _account_label(staff, accts.get(i.bank_account_id)),
                "account_id": str(i.bank_account_id),
                "file_name": i.file_name,
                "file_format": i.file_format,
                "period_from": i.period_from.isoformat() if i.period_from else None,
                "period_to": i.period_to.isoformat() if i.period_to else None,
                "lines": i.line_count,
                "by_state": {s: by_state.get(i.id, {}).get(s, 0) for s in STATES},
                "skipped_rows": len(i.skipped_rows or []),
                "imported_by": who[i.imported_by].email if i.imported_by in who else None,
                "imported_at": _iso(i.imported_at),
            }
            for i in imps
        ],
    }


async def import_statement(
    session: AsyncSession,
    staff: Staff,
    *,
    account: str,
    file_name: str,
    data: bytes,
    date_order: str | None = None,
) -> dict[str, Any]:
    staff.require(AREA, act=True)
    acct_id = _uuid(account, "account")
    if acct_id is None or await session.get(PlatformBankAccount, acct_id) is None:
        raise AppError("NOT_FOUND", "Bank account not found.", status_code=404)
    if date_order is not None and date_order not in DATE_ORDERS:
        raise AppError("CC_BAD_FILTER", "Pick how the dates are written.", status_code=422)
    imp = await engine.import_statement(
        session,
        bank_account_id=acct_id,
        file_name=file_name or "statement",
        data=data,
        actor_id=staff.user_id,
        date_order=date_order,
    )
    summary = await engine.import_summary(session, imp.id)
    return {
        "id": str(imp.id),
        "lines": summary["lines"],
        "by_state": {s: summary["by_status"].get(s, {}).get("lines", 0) for s in STATES},
        "skipped_rows": len(imp.skipped_rows or []),
    }


async def auto_match(session: AsyncSession, staff: Staff, account: str) -> dict[str, int]:
    """Run automatic matching again (e.g. after new deposit claims came in)."""
    staff.require(AREA, act=True)
    acct_id = _uuid(account, "account")
    if acct_id is None or await session.get(PlatformBankAccount, acct_id) is None:
        raise AppError("NOT_FOUND", "Bank account not found.", status_code=404)
    return {"matched": await engine.auto_match(session, bank_account_id=acct_id)}


# ----------------------------------------------------------------------------- lines


@dataclass(frozen=True)
class Filters:
    account: str | None = None
    statement: str | None = None
    state: str | None = None
    direction: str | None = None
    start: dt.date | None = None
    end: dt.date | None = None


def _conds(f: Filters) -> list:
    if f.state and f.state not in STATES:
        raise AppError("CC_BAD_FILTER", "Unknown state.", status_code=422)
    if f.direction and f.direction not in DIRECTIONS:
        raise AppError("CC_BAD_FILTER", "Unknown direction.", status_code=422)
    if f.start and f.end and (f.start > f.end or (f.end - f.start).days > PERIOD_MAX_DAYS):
        raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422)
    L = BankStatementLine
    c: list = []
    if acct := _uuid(f.account, "account"):
        c.append(L.bank_account_id == acct)
    if imp := _uuid(f.statement, "statement"):
        c.append(L.import_id == imp)
    if f.direction == "in":
        c.append(L.amount > 0)
    elif f.direction == "out":
        c.append(L.amount < 0)
    if f.start:
        c.append(L.booked_on >= f.start)
    if f.end:
        c.append(L.booked_on <= f.end)
    return c


async def _targets(
    session: AsyncSession, staff: Staff, kinds: dict[str, set[uuid.UUID]]
) -> dict[tuple[str, uuid.UUID], dict]:
    """What a match points at, to show beside the line: the record's number and party."""
    out: dict[tuple[str, uuid.UUID], dict] = {}
    pays = list(
        await session.scalars(select(Payment).where(among(Payment.id, kinds.get("payment", set()))))
    )
    wds = list(
        await session.scalars(
            select(Withdrawal).where(among(Withdrawal.id, kinds.get("withdrawal", set())))
        )
    )
    people = await _users(session, {p.user_id for p in pays} | {w.user_id for w in wds})
    for p in pays:
        raw = p.raw_payload if isinstance(p.raw_payload, dict) else {}
        out[("payment", p.id)] = {
            "type": "payment",
            "id": str(p.id),
            "label": "Bank transfer deposit",
            "reference": staff.show(raw.get("reference"), BANK),
            "sender": staff.show(raw.get("sender_name"), PERSONAL),
            "amount": _money(p.amount),
            "state": p.status,
            "date": _iso(p.created_at),
            "party": _person(staff, people.get(p.user_id)),
        }
    for w in wds:
        dest = w.destination if isinstance(w.destination, dict) else {}
        out[("withdrawal", w.id)] = {
            "type": "withdrawal",
            "id": str(w.id),
            "label": w.reference or "Withdrawal",
            "reference": staff.show(w.transfer_reference, BANK),
            "sender": staff.show(dest.get("account_holder"), PERSONAL),
            "amount": _money(w.amount - w.fee),
            "state": w.status,
            "date": _iso(w.completed_at or w.created_at),
            "party": _person(staff, people.get(w.user_id)),
        }
    return out


def _line(staff: Staff, line: BankStatementLine, accts: dict, imps: dict) -> dict:
    return {
        "id": str(line.id),
        "account": _account_label(staff, accts.get(line.bank_account_id)),
        "account_id": str(line.bank_account_id),
        "statement": imps.get(line.import_id),
        "statement_id": str(line.import_id),
        "row_no": line.row_no,
        "booked_on": line.booked_on.isoformat(),
        "amount": _money(line.amount),
        "currency": (getattr(accts.get(line.bank_account_id), "currency", None) or "USD").upper(),
        "description": staff.show(line.description, BANK),
        "reference": staff.show(line.reference, BANK),
        "counterparty": staff.show(line.counterparty, PERSONAL),
        "balance_after": _money(line.balance_after) if line.balance_after is not None else None,
        "state": line.status,
        "note": line.note,
        "duplicate_of": str(line.duplicate_of) if line.duplicate_of else None,
        "reversal_of": str(line.reversal_of) if line.reversal_of else None,
        "reviewed_at": _iso(line.reviewed_at),
    }


async def _read(
    session: AsyncSession, staff: Staff, f: Filters, *, limit: int | None, offset: int = 0
) -> dict[str, Any]:
    L = BankStatementLine
    base = _conds(f)
    counts = {s: 0 for s in STATES}
    for state, n in await session.execute(
        select(L.status, func.count()).where(*base).group_by(L.status)
    ):
        counts[state] = int(n)
    where = [*base, *([L.status == f.state] if f.state else [])]
    total = await session.scalar(select(func.count()).select_from(L).where(*where))
    q = select(L).where(*where).order_by(L.booked_on.desc(), L.import_id, L.row_no).offset(offset)
    if limit is not None:
        q = q.limit(limit)
    lines = list(await session.scalars(q))
    accts = await _accounts(session)
    imps = {
        i: name
        for i, name in await session.execute(
            select(BankStatementImport.id, BankStatementImport.file_name).where(
                among(BankStatementImport.id, {x.import_id for x in lines})
            )
        )
    }
    matches = {
        m.line_id: m
        for m in await session.scalars(
            select(ReconciliationMatch).where(
                among(ReconciliationMatch.line_id, [x.id for x in lines]),
                ReconciliationMatch.undone_at.is_(None),
            )
        )
    }
    kinds: dict[str, set[uuid.UUID]] = {}
    for m in matches.values():
        kinds.setdefault(m.target_type, set()).add(m.target_id)
    targets = await _targets(session, staff, kinds)
    who = await _users(
        session,
        {m.matched_by for m in matches.values()} | {x.reviewed_by for x in lines},
    )
    rows = []
    for x in lines:
        row = _line(staff, x, accts, imps)
        row["reviewed_by"] = who[x.reviewed_by].email if x.reviewed_by in who else None
        m = matches.get(x.id)
        row["match"] = (
            {
                "method": m.method,  # reference | amount_date | manual
                "matched_by": who[m.matched_by].email if m.matched_by in who else None,
                "matched_at": _iso(m.matched_at),
                "record": targets.get((m.target_type, m.target_id)),
            }
            if m
            else None
        )
        rows.append(row)
    return {"counts": counts, "total": int(total or 0), "rows": rows}


async def lines(
    session: AsyncSession, staff: Staff, f: Filters, *, limit: int = 50, offset: int = 0
) -> dict[str, Any]:
    staff.require(AREA)
    return await _read(session, staff, f, limit=min(max(limit, 1), LIST_MAX), offset=offset)


async def lines_csv(
    session: AsyncSession, staff: Staff, f: Filters, *, ip: str | None = None
) -> tuple[bytes, str]:
    staff.require_export(AREA)
    check_size((await _read(session, staff, f, limit=1))["total"])
    data = await _read(session, staff, f, limit=None)

    def record(r: dict) -> str:
        rec = (r["match"] or {}).get("record") or {}
        return " · ".join(str(x) for x in (rec.get("label"), rec.get("amount")) if x)

    return await csv_download(
        session,
        staff,
        list_key="bank_lines",
        title="Bank statement lines",
        entity_type="bank_statement_line",
        filters_text=_filters_text(f),
        header=["Line id", "Account", "Statement", "Row", "Booked on", "Amount", "Description",
                "Reference", "Counterparty", "Balance after", "Result", "Matched to",
                "Matched how", "Note", "Reviewed by", "Reviewed (UTC)"],
        rows=[[r["id"], r["account"] or "", r["statement"] or "", r["row_no"], r["booked_on"],
               r["amount"], r["description"] or "", r["reference"] or "",
               r["counterparty"] or "", r["balance_after"] or "", r["state"], record(r),
               (r["match"] or {}).get("method") or "", r["note"] or "", r["reviewed_by"] or "",
               r["reviewed_at"] or ""]
              for r in data["rows"]],
        ip=ip,
    )  # fmt: skip


def _filters_text(f: Filters) -> str:
    parts = [
        f"{k}: {v}"
        for k, v in (
            ("account", f.account),
            ("statement", f.statement),
            ("result", f.state),
            ("direction", f.direction),
            ("from", f.start),
            ("to", f.end),
        )
        if v
    ]
    return "; ".join(parts) or "none"


async def candidates(session: AsyncSession, staff: Staff, line_id: str) -> dict[str, Any]:
    """For an open line: the records it can be matched to by hand (a deposit claim or a bank
    withdrawal of the same amount, still unmatched, nearest date first), and the open lines of
    the opposite amount on the account that could have reversed it."""
    staff.require(AREA)
    lid = _uuid(line_id, "line")
    line = await session.get(BankStatementLine, lid) if lid else None
    if line is None:
        raise AppError("NOT_FOUND", "Statement line not found.", status_code=404)
    found = await engine._open_targets(session, line.bank_account_id, {line.amount})
    found = [t for t in found if t.amount == line.amount]
    found.sort(key=lambda t: abs((t.anchor - line.booked_on).days))
    kinds: dict[str, set[uuid.UUID]] = {}
    for t in found[:LIST_MAX]:
        kinds.setdefault(t.kind, set()).add(t.id)
    shown = await _targets(session, staff, kinds)
    records = [
        {**shown[(t.kind, t.id)], "in_window": t.fits(line.booked_on)}
        for t in found[:LIST_MAX]
        if (t.kind, t.id) in shown
    ]
    L = BankStatementLine
    accts = await _accounts(session)
    opposite = list(
        await session.scalars(
            select(L)
            .where(
                L.bank_account_id == line.bank_account_id,
                L.status == "unmatched",
                L.amount == -line.amount,
                L.id != line.id,
            )
            .order_by(func.abs(L.booked_on - line.booked_on), L.row_no)
            .limit(LIST_MAX)
        )
    )
    currency = (getattr(accts.get(line.bank_account_id), "currency", None) or "").upper()
    return {
        "line": _line(staff, line, accts, {}),
        # the records are in USD; on an account in another currency staff match by hand, knowing
        "other_currency": currency != engine.MATCH_CURRENCY,
        "records": records,
        "reversals": [_line(staff, x, accts, {}) for x in opposite],
    }


# ----------------------------------------------------------------------------- staff actions


async def act(
    session: AsyncSession,
    staff: Staff,
    line_id: str,
    action: str,
    *,
    target_type: str | None = None,
    target_id: str | None = None,
    other_line_id: str | None = None,
    text: str | None = None,
) -> dict[str, str]:
    staff.require(AREA, act=True)
    lid = _uuid(line_id, "line")
    if lid is None:
        raise AppError("NOT_FOUND", "Statement line not found.", status_code=404)
    me = staff.user_id
    if action == "match":
        tid = _uuid(target_id, "record")
        if tid is None or target_type is None:
            raise AppError("INVALID_TARGET", "Pick the record to match.", status_code=422)
        await engine.match_line(
            session, line_id=lid, target_type=target_type, target_id=tid, actor_id=me
        )
    elif action == "unmatch":
        await engine.unmatch_line(session, line_id=lid, actor_id=me, reason=text or "")
    elif action == "exclude":
        await engine.exclude_line(session, line_id=lid, actor_id=me, note=text or "")
    elif action == "reverse":
        other = _uuid(other_line_id, "line")
        if other is None:
            raise AppError("INVALID_PAIR", "Pick the line that reversed this one.", status_code=422)
        await engine.mark_reversed(
            session, line_id=lid, other_line_id=other, actor_id=me, note=text
        )
    elif action == "reopen":
        await engine.reopen_line(session, line_id=lid, actor_id=me, note=text)
    else:
        raise AppError("CC_BAD_FILTER", "Unknown action.", status_code=422)
    line = await session.get(BankStatementLine, lid)
    return {"id": str(lid), "state": line.status if line else "unknown"}


# ----------------------------------------------------------------------------- differences


async def differences(
    session: AsyncSession, staff: Staff, *, account: str | None = None, include_test: bool = False
) -> dict[str, Any]:
    """S-36: the lines that do not agree, and the records the bank does not show."""
    staff.require(AREA)
    acct_id = _uuid(account, "account")
    L = BankStatementLine
    base = [L.bank_account_id == acct_id] if acct_id else []
    lines_by: dict[str, dict] = {
        s: {"count": 0, "oldest": None, "by_currency": []}
        for s in ("unmatched", "duplicate", "reversed", "excluded")
    }
    # an account's lines are in its own currency: never added across currencies
    for state, cur, n, money_in, money_out, oldest in await session.execute(
        select(
            L.status,
            func.upper(PlatformBankAccount.currency),
            func.count(),
            func.coalesce(func.sum(L.amount).filter(L.amount > 0), 0),
            func.coalesce(func.sum(L.amount).filter(L.amount < 0), 0),
            func.min(L.booked_on),
        )
        .join(PlatformBankAccount, PlatformBankAccount.id == L.bank_account_id)
        .where(*base, among(L.status, list(lines_by)))
        .group_by(L.status, func.upper(PlatformBankAccount.currency))
        .order_by(func.upper(PlatformBankAccount.currency))
    ):
        part = lines_by[state]
        part["count"] += int(n)
        if oldest and (part["oldest"] is None or oldest.isoformat() < part["oldest"]):
            part["oldest"] = oldest.isoformat()
        part["by_currency"].append(
            {"currency": cur, "money_in": _money(money_in), "money_out": _money(money_out)}
        )

    # the records the bank does not show: a statement of their account covers the whole window
    # the bank may book them in (the engine's own windows), so a record near the end of a
    # statement is not called missing before the next one arrives
    before, after = engine._DEPOSIT_WINDOW  # the claim: up to 10 days before / 5 after the line
    paid_within = engine._WITHDRAWAL_PAID_WITHIN.days
    Imp = BankStatementImport
    live = select(ReconciliationMatch.target_id).where(ReconciliationMatch.undone_at.is_(None))
    named = Payment.raw_payload["platform_account_id"].astext
    claim_day = func.date(func.timezone("UTC", Payment.created_at))
    covered_claim = exists().where(
        Imp.period_from <= claim_day - after.days,
        Imp.period_to >= claim_day + before.days,
        or_(cast(Imp.bank_account_id, Text) == named, named.is_(None)),
        *([Imp.bank_account_id == acct_id] if acct_id else []),
    )
    paid_day = func.date(func.timezone("UTC", Withdrawal.completed_at))
    usd = select(PlatformBankAccount.id).where(
        func.upper(PlatformBankAccount.currency) == engine.MATCH_CURRENCY
    )
    covered_paid = exists().where(
        Imp.period_from <= paid_day - paid_within,
        Imp.period_to >= paid_day + paid_within,
        among(Imp.bank_account_id, usd),
        *([Imp.bank_account_id == acct_id] if acct_id else []),
    )
    pq = select(Payment).where(
        Payment.provider == "manual_bank",
        Payment.purpose == "deposit",
        Payment.status == "succeeded",
        Payment.id.not_in(live),
        covered_claim,
    )
    wq = select(Withdrawal).where(
        Withdrawal.method == "bank",
        Withdrawal.provider == "manual",
        Withdrawal.status == "completed",
        Withdrawal.id.not_in(live),
        covered_paid,
    )
    if not include_test:
        pq = pq.where(_not_test(Payment.user_id))
        wq = wq.where(_not_test(Withdrawal.user_id))
    n_p = await session.scalar(select(func.count()).select_from(pq.subquery()))
    n_w = await session.scalar(select(func.count()).select_from(wq.subquery()))
    sum_p = await session.scalar(select(func.coalesce(func.sum(pq.subquery().c.amount), 0)))
    wsub = wq.subquery()
    sum_w = await session.scalar(select(func.coalesce(func.sum(wsub.c.amount - wsub.c.fee), 0)))
    pays = list(await session.scalars(pq.order_by(Payment.created_at).limit(LIST_MAX)))
    wds = list(await session.scalars(wq.order_by(Withdrawal.completed_at).limit(LIST_MAX)))
    shown = await _targets(
        session, staff, {"payment": {p.id for p in pays}, "withdrawal": {w.id for w in wds}}
    )
    return {
        "lines": lines_by,
        "deposits_not_on_statement": {
            "count": int(n_p or 0),
            "amount": _money(sum_p or 0),
            "rows": [shown[("payment", p.id)] for p in pays],
        },
        "withdrawals_not_on_statement": {
            "count": int(n_w or 0),
            "amount": _money(sum_w or 0),
            "rows": [shown[("withdrawal", w.id)] for w in wds],
        },
    }


__all__ = [
    "Filters",
    "act",
    "auto_match",
    "candidates",
    "differences",
    "import_statement",
    "lines",
    "lines_csv",
    "statements",
]
