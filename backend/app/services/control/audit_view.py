"""S-55: the audit log in the Control Center (REQ-114, AC-22).

Who did what, to which record, and when; each entry with its values before and after. Read
only: the log is append-only in the database (0064). Personal, bank and document values inside
before / after are hidden by their key unless the role sees that kind (``Staff.show``), and a
download is itself written to the log with its filters and row count.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
import uuid
from typing import Any

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.compliance import AuditLog
from app.models.identity import User
from app.services.control.access import BANK, DOCUMENTS, PERSONAL, Staff
from app.services.control.dates import day_after
from app.services.control.export import check_size, csv_download
from app.services.control.sql import among

AREA = "audit"
PAGE_MAX = 200
OFFSET_MAX = 10_000  # further back: narrow by date
FACETS_TTL = 600.0  # seconds the filter lists are kept

# The "Money" filter (AC-22): every wallet balance change (``wallet.*``, written by
# wallet_service with the balance before and after, the only code that changes a balance) and
# the staff actions that move money.
MONEY_ACTIONS = (
    "deposit.bank_claim.confirmed",
    "deposit.bank_claim.rejected",
    "withdrawal.marked_paid",
    "withdrawal.marked_processing",
    "withdrawal.marked_failed",
    "distribution.run",
    "estate.executed",
    "bank_statement.line.matched",
    "bank_statement.line.unmatched",
)

# Keys inside before / after whose values are hidden from a role that does not see the kind.
_BANK_KEYS = ("iban", "account_number", "account_no", "swift", "bic", "routing", "wallet_address")
_DOC_KEYS = ("passport", "national_id", "id_number", "document_number", "document_no")
_PERSONAL_KEYS = (
    "email",
    "phone",
    "full_name",
    "first_name",
    "last_name",
    "holder_name",
    "beneficiary_name",
    "claimant_name",
    "recipient",
    "account_holder",
    "address",
    "date_of_birth",
    "birth_date",
    "nationality",
    "query",  # what was typed into a search
    "search",
    "filters",
)
# keys that are personal only as a whole word ("name", not "bank_name"; "to", not "total")
_PERSONAL_EXACT = {"name", "to", "sender", "city", "q"}
# what a value looks like, whatever its key: an email, an IBAN, a long account number
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
# (an IBAN is written in capitals; a date such as 2026-11-05 or an amount is not a number to hide)
_IBAN = re.compile(r"[A-Z]{2}\d{2}(?: ?[A-Z0-9]){10,}")
_DIGITS = re.compile(r"\d(?: ?\d){9,}")


def kind_of_key(key: str) -> str | None:
    k = key.lower()
    if any(b in k for b in _BANK_KEYS):
        return BANK
    if any(d in k for d in _DOC_KEYS):
        return DOCUMENTS
    if k in _PERSONAL_EXACT or any(p in k for p in _PERSONAL_KEYS):
        return PERSONAL
    return None


def kind_of_value(value: str) -> str | None:
    if _EMAIL.search(value):
        return PERSONAL
    if _IBAN.fullmatch(value.strip()) or _DIGITS.fullmatch(value.strip()):
        return BANK
    return None


def masked(staff: Staff, value: Any, kind: str | None = None) -> Any:
    """``value`` (a before / after document) with every sensitive leaf hidden for ``staff``:
    by its key (and everything under it), and by what the value itself looks like. Numbers and
    true / false are never personal."""
    if isinstance(value, dict):
        return {k: masked(staff, v, kind or kind_of_key(str(k))) for k, v in value.items()}
    if isinstance(value, list):
        return [masked(staff, v, kind) for v in value]
    if value is None or isinstance(value, bool | int | float):
        return value
    text = str(value)
    found = kind or kind_of_value(text)
    if found is None:
        return value
    return staff.show(text, found, "email" if "@" in text else "text")


def _day(value: str | None, field: str) -> dt.date | None:
    if not value:
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise AppError(
            "CC_BAD_FILTER", f"{field} is not a date (YYYY-MM-DD).", status_code=422
        ) from exc


def _query(
    staff: Staff,
    *,
    actor: str | None,
    action: str | None,
    entity_type: str | None,
    entity_id: str | None,
    date_from: str | None,
    date_to: str | None,
    money: bool,
) -> Select:
    q = select(AuditLog)
    if actor:
        actor = actor.strip()
        try:
            q = q.where(AuditLog.actor_id == uuid.UUID(actor))
        except ValueError:
            # a role that sees emails hidden may look one up only whole, not by its letters
            who = (
                func.lower(User.email).contains(actor.lower(), autoescape=True)
                if PERSONAL in staff.sees
                else func.lower(User.email) == actor.lower()
            )
            q = q.where(AuditLog.actor_id.in_(select(User.id).where(who)))
    if action:
        a = action.strip()
        q = q.where(or_(AuditLog.action == a, AuditLog.action.startswith(a + ".", autoescape=True)))
    if money:
        q = q.where(or_(AuditLog.action.startswith("wallet."), AuditLog.action.in_(MONEY_ACTIONS)))
    if entity_type:
        q = q.where(AuditLog.entity_type == entity_type.strip())
    if entity_id:
        q = q.where(AuditLog.entity_id == entity_id.strip())
    start, end = _day(date_from, "From"), _day(date_to, "To")
    if start and end and start > end:
        raise AppError("CC_BAD_FILTER", "The start date is after the end date.", status_code=422)
    if start:
        q = q.where(AuditLog.created_at >= dt.datetime.combine(start, dt.time(), dt.UTC))
    if end:
        next_day = day_after(end)
        q = q.where(AuditLog.created_at < next_day)
    return q


def _row(staff: Staff, log: AuditLog, email: str | None) -> dict[str, Any]:
    return {
        "id": str(log.id),
        "created_at": log.created_at.isoformat(),
        "actor_id": str(log.actor_id) if log.actor_id else None,
        "actor_email": staff.show(email, PERSONAL, "email") if email else None,
        "action": log.action,
        "entity_type": log.entity_type,
        "entity_id": log.entity_id,
        "ip": staff.show(log.ip, PERSONAL) if log.ip else None,
        "has_changes": log.before is not None or log.after is not None,
    }


async def entries(
    session: AsyncSession,
    staff: Staff,
    *,
    limit: int = 50,
    offset: int = 0,
    **filters: Any,
) -> dict[str, Any]:
    staff.require(AREA)
    limit = max(1, min(limit, PAGE_MAX))
    offset = max(0, min(offset, OFFSET_MAX))
    q = _query(staff, **filters)
    total = await session.scalar(q.with_only_columns(func.count(AuditLog.id)).order_by(None))
    logs = list(
        await session.scalars(
            q.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit).offset(offset)
        )
    )
    emails = await _emails(session, {log.actor_id for log in logs if log.actor_id})
    return {
        "total": int(total or 0),
        "rows": [_row(staff, log, emails.get(log.actor_id)) for log in logs],
        "limit": limit,
        "offset": offset,
    }


async def _emails(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    return dict(
        (await session.execute(select(User.id, User.email).where(among(User.id, ids)))).all()
    )


async def entry(session: AsyncSession, staff: Staff, entry_id: str) -> dict[str, Any]:
    staff.require(AREA)
    try:
        key = uuid.UUID(entry_id)
    except ValueError as exc:
        raise AppError("CC_NOT_FOUND", "No audit entry with this id.", status_code=404) from exc
    found = (
        await session.execute(
            select(AuditLog, User.email)
            .outerjoin(User, User.id == AuditLog.actor_id)
            .where(AuditLog.id == key)
        )
    ).first()
    if found is None:
        raise AppError("CC_NOT_FOUND", "No audit entry with this id.", status_code=404)
    log, email = found
    return {
        **_row(staff, log, email),
        "before": masked(staff, log.before),
        "after": masked(staff, log.after),
    }


_facets: tuple[float, dict[str, list[str]]] | None = None


async def facets(session: AsyncSession, staff: Staff) -> dict[str, list[str]]:
    """The actions and record types in the log, for the filter lists (kept a few minutes: they
    are suggestions, and reading them is a pass over the whole log)."""
    global _facets
    staff.require(AREA)
    if _facets is not None and time.monotonic() - _facets[0] < FACETS_TTL:
        return _facets[1]
    actions = await session.scalars(select(AuditLog.action).distinct().order_by(AuditLog.action))
    types = await session.scalars(
        select(AuditLog.entity_type).distinct().order_by(AuditLog.entity_type)
    )
    found = {"actions": list(actions), "entity_types": list(types)}
    _facets = (time.monotonic(), found)
    return found


def _filters_text(filters: dict[str, Any]) -> str:
    parts = [f"{k} = {v}" for k, v in sorted(filters.items()) if v not in (None, "", False)]
    return "; ".join(parts) or "none"


async def export_csv(
    session: AsyncSession, staff: Staff, *, ip: str | None = None, **filters: Any
) -> tuple[bytes, str]:
    """The filtered log as CSV, headed by its context, and the download written to the log."""
    staff.require_export(AREA)
    q = _query(staff, **filters)
    check_size(int(await session.scalar(q.with_only_columns(func.count(AuditLog.id))) or 0))
    logs = list(await session.scalars(q.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())))
    emails = await _emails(session, {log.actor_id for log in logs if log.actor_id})

    def line(log: AuditLog) -> list[Any]:
        r = _row(staff, log, emails.get(log.actor_id))
        return [
            log.created_at.astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M:%S"),
            r["actor_email"] or r["actor_id"] or "system",
            log.action,
            log.entity_type,
            log.entity_id or "",
            r["ip"] or "",
            "" if log.before is None else json.dumps(masked(staff, log.before), default=str),
            "" if log.after is None else json.dumps(masked(staff, log.after), default=str),
        ]

    return await csv_download(
        session,
        staff,
        list_key="audit",
        title="Audit log",
        entity_type="audit_log",
        filters_text=_filters_text(filters),
        header=["When (UTC)", "Actor", "Action", "Record", "Record id", "IP", "Before", "After"],
        rows=(line(log) for log in logs),
        ip=ip,
        file_stem="audit-log",
    )
