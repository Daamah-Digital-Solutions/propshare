"""Requests and support, and the exceptions watchlist (S-43 / S-44, R-22 / R-23;
REQ-092 … REQ-094).

Both read ``support_tickets``: a customer's request is ``kind = 'support'``; an exception is an
operational case the platform opened by itself (``kind = 'ops_case'``, see
``app/services/ops_case_service.py``). A request is replied to in the admin desk, which each row
links to. An exception is also handled here (REQ-094): a role that sees every case and acts on
support or finance gives it to a person who acts on cases; that person (or the one who gave it)
records the action taken and its outcome and closes it. Each step is audited
(``ticket_service``).

* A request shows who asked, when, its state, who has it, how long it took (or how long it has
  been open) and the record it is about.
* An exception's type is the trigger that opened it (the prefix of ``context.case_key``): a
  confirmed payment not applied to a purchase, an overdue installment, a withdrawal not paid,
  a payout that failed, a bank transfer nobody confirmed, a payment stuck at the provider, a
  ledger difference. Each shows who has it, the action taken and its outcome (DF-16), and its
  age.

Who sees which exceptions: a role that opens finance sees all of them (they are money cases);
a role that opens support only (customer service) sees the ones assigned to it (03-plan,
roles matrix: "the exceptions assigned to it").

Test data (DF-02) is left out unless asked for: a request from a test account. Exceptions
have no requester; they are all shown.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import and_, case, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import StaffMember, StaffRoleArea, SupportTicket, UserMfa, UserRole
from app.models.compliance import AuditLog
from app.models.identity import User
from app.models.support import SupportTicketMessage
from app.services import ticket_service
from app.services.control.access import PERSONAL, Staff
from app.services.control.dates import day_after
from app.services.control.export import check_size, csv_download
from app.services.control.investor_file import _iso
from app.services.control.sql import among

AREA = "support"
LIST_MAX = 500
PERIOD_MAX_DAYS = 3660
OPEN = ("open", "in_progress", "waiting_user")
STATES = ("open", "in_progress", "waiting_user", "resolved", "closed")
# the trigger that opened an exception, from the prefix of its case key (ops_case_service)
TYPES: dict[str, str] = {
    "payment_unlinked": "Confirmed payment not applied to a purchase",
    "installment": "Overdue installment",
    "withdrawal": "Withdrawal not paid",
    "payout_failed": "Payout failed",
    "bank_claim": "Bank transfer not confirmed",
    "provider_payment": "Payment stuck at the provider",
    "reconciliation": "Ledger difference",
}
OTHER_TYPE = "other"


def _cc_link(ticket_id: uuid.UUID) -> str:
    """The ticket's file in the Control Center (the old admin panel's page was English only)."""
    return f"/control-center/support/tickets/{ticket_id}"


@dataclass(frozen=True)
class Filters:
    state: str | None = None  # a status, or "open_any" (any open status)
    start: dt.date | None = None
    end: dt.date | None = None
    assignee: str | None = None  # a user id, "me" or "none"
    type: str | None = None  # exceptions only
    include_test: bool = False  # requests only


def _period(f: Filters) -> tuple[dt.datetime | None, dt.datetime | None]:
    if f.start and f.end and (f.start > f.end or (f.end - f.start).days > PERIOD_MAX_DAYS):
        raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422)
    lo = dt.datetime.combine(f.start, dt.time.min, dt.UTC) if f.start else None
    hi = day_after(f.end) if f.end else None
    return lo, hi


def _assignee(staff: Staff, f: Filters) -> list:
    if not f.assignee:
        return []
    if f.assignee == "none":
        return [SupportTicket.assigned_to.is_(None)]
    if f.assignee == "me":
        return [SupportTicket.assigned_to == staff.user_id]
    try:
        return [SupportTicket.assigned_to == uuid.UUID(f.assignee)]
    except ValueError as exc:
        raise AppError("CC_BAD_FILTER", "No such assignee.", status_code=422) from exc


def _state(f: Filters) -> list:
    if not f.state:
        return []
    if f.state == "open_any":
        return [SupportTicket.status.in_(OPEN)]
    if f.state not in STATES:
        raise AppError("CC_BAD_FILTER", "Unknown state.", status_code=422)
    return [SupportTicket.status == f.state]


# no case key (a case made by hand) reads as "other", in the counts and the filter alike
_type_col = func.coalesce(func.split_part(SupportTicket.context["case_key"].astext, ":", 1), "")


def _type_of():
    """The exception's type, ``other`` for a key this screen does not know."""
    return case(*((_type_col == k, literal(k)) for k in TYPES), else_=literal(OTHER_TYPE)).label(
        "type"
    )


def _base(kind: str, staff: Staff, f: Filters) -> list:
    """Every condition but the state and the type (the counts read the rest)."""
    cond: list = [SupportTicket.kind == kind]
    lo, hi = _period(f)
    if lo is not None:
        cond.append(SupportTicket.created_at >= lo)
    if hi is not None:
        cond.append(SupportTicket.created_at < hi)
    cond += _assignee(staff, f)
    if kind == "support" and not f.include_test:
        tests = select(User.id).where(User.is_test.is_(True))
        cond.append(or_(SupportTicket.user_id.is_(None), SupportTicket.user_id.not_in(tests)))
    if kind == "ops_case" and not staff.can_view("finance"):
        # customer service: the exceptions assigned to them only
        cond.append(SupportTicket.assigned_to == staff.user_id)
    return cond


def _person(staff: Staff, u: User | None, email: str | None = None) -> dict | None:
    if u is None:
        return (
            {"id": None, "name": None, "email": staff.show(email, PERSONAL, "email")}
            if email
            else None
        )
    return {
        "id": str(u.id),
        "name": staff.show(u.full_name, PERSONAL),
        "email": staff.show(u.email, PERSONAL, "email"),
    }


def _took(t: SupportTicket, now: dt.datetime) -> float | None:
    """Open: how long so far. Handled: until it was resolved (a reopened one runs again)."""
    return _hours(t.created_at, now if t.status in OPEN else t.resolved_at)


def _hours(a: dt.datetime | None, b: dt.datetime | None) -> float | None:
    if a is None or b is None:
        return None
    return round((b - a).total_seconds() / 3600, 1)


async def _people(session: AsyncSession, ids: set) -> dict[uuid.UUID, User]:
    ids.discard(None)
    if not ids:
        return {}
    return {u.id: u for u in await session.scalars(select(User).where(among(User.id, ids)))}


# a customer's ticket keeps the records it is about in ``context.refs`` (ticket_service.REF_KEYS)
_REF_TYPES = (
    ("payment_id", "payment"),
    ("investment_id", "investment"),
    ("listing_id", "secondary_listing"),
    ("plan_id", "installment_plan"),
    ("withdrawal_id", "withdrawal"),
)


def _link(t: SupportTicket) -> dict | None:
    if t.linked_type or t.linked_ref:
        return {
            "type": t.linked_type,
            "id": str(t.linked_id) if t.linked_id else None,
            "ref": t.linked_ref,
        }
    refs = (t.context or {}).get("refs") or {}
    if isinstance(refs, dict):
        for key, kind in _REF_TYPES:
            if refs.get(key):
                return {"type": kind, "id": str(refs[key]), "ref": None}
    return None


async def _assignees(session: AsyncSession, staff: Staff, kind: str) -> list[dict]:
    """Everyone who holds a ticket of this kind, whatever the filters (the picker's options)."""
    q = select(SupportTicket.assigned_to).where(
        SupportTicket.kind == kind, SupportTicket.assigned_to.is_not(None)
    )
    if kind == "ops_case" and not staff.can_view("finance"):
        q = q.where(SupportTicket.assigned_to == staff.user_id)
    people = await _people(session, set(await session.scalars(q.distinct())))
    return sorted(
        (p for p in (_person(staff, u) for u in people.values()) if p),
        key=lambda p: p["name"] or p["email"] or "",
    )


async def _counts(session: AsyncSession, col, cond: list) -> dict[str, int]:
    return {
        str(k): int(n)
        for k, n in await session.execute(select(col, func.count()).where(*cond).group_by(col))
    }


# ---- S-43 requests and support -------------------------------------------------------


async def requests(
    session: AsyncSession,
    staff: Staff,
    f: Filters,
    *,
    limit: int | None = LIST_MAX,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """S-43: customers' requests, counted by state, with who has them and how long they took."""
    staff.require(AREA)
    now = now or dt.datetime.now(dt.UTC)
    cond = _base("support", staff, f)
    counts = await _counts(session, SupportTicket.status, cond)
    unassigned = int(
        await session.scalar(
            select(func.count())
            .select_from(SupportTicket)
            .where(*cond, SupportTicket.status.in_(OPEN), SupportTicket.assigned_to.is_(None))
        )
        or 0
    )
    done = and_(
        SupportTicket.resolved_at.is_not(None), SupportTicket.status.in_(("resolved", "closed"))
    )
    took = func.extract("epoch", SupportTicket.resolved_at - SupportTicket.created_at) / 3600
    avg_h, n_done = (
        await session.execute(select(func.avg(took), func.count()).where(*cond, done))
    ).one()
    cond += _state(f)
    q = (
        select(SupportTicket)
        .where(*cond)
        .order_by(SupportTicket.created_at.desc(), SupportTicket.id)
    )
    rows = list(await session.scalars(q.limit(limit) if limit else q))
    people = await _people(session, {t.user_id for t in rows} | {t.assigned_to for t in rows})
    total = int(
        await session.scalar(select(func.count()).select_from(SupportTicket).where(*cond)) or 0
    )
    return {
        "state": f.state,
        "counts": counts,
        "open_now": sum(counts.get(s, 0) for s in OPEN),
        "open_unassigned": unassigned,
        "resolved": int(n_done or 0),
        "avg_hours_to_resolve": round(float(avg_h), 1) if avg_h is not None else None,
        "total": total,
        "assignees": await _assignees(session, staff, "support"),
        "rows": [
            {
                "id": str(t.id),
                "ticket_no": t.ticket_no,
                "requester": _person(staff, people.get(t.user_id), t.contact_email),
                "created_at": _iso(t.created_at),
                "state": t.status,
                "priority": t.priority,
                "category": t.category,
                # written by the customer or the platform: it can carry personal data
                "subject": staff.show(t.subject, PERSONAL),
                "assignee": _person(staff, people.get(t.assigned_to)),
                "assigned_at": _iso(t.assigned_at),
                "resolved_at": _iso(t.resolved_at),
                # the handling time: until resolved, or open so far
                "hours": _took(t, now),
                "open": t.status in OPEN,
                "linked": _link(t),
                "file_url": _cc_link(t.id),
            }
            for t in rows
        ],
    }


# ---- S-44 exceptions -----------------------------------------------------------------


async def exceptions(
    session: AsyncSession,
    staff: Staff,
    f: Filters,
    *,
    limit: int | None = LIST_MAX,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """S-44: the cases that need a person, by type and state, with the action and outcome."""
    if not (staff.can_view(AREA) or staff.can_view("finance")):
        staff.require(AREA)
    now = now or dt.datetime.now(dt.UTC)
    cond = _base("ops_case", staff, f)
    if f.type and f.type not in TYPES and f.type != OTHER_TYPE:
        raise AppError("CC_BAD_FILTER", "Unknown exception type.", status_code=422)
    tcol = _type_of()
    by_type_open = await _counts(session, tcol, [*cond, SupportTicket.status.in_(OPEN)])
    by_type_all = await _counts(session, tcol, cond)
    if f.type:
        cond.append(_type_col == f.type if f.type != OTHER_TYPE else _type_col.not_in(list(TYPES)))
    counts = await _counts(session, SupportTicket.status, cond)
    unassigned = int(
        await session.scalar(
            select(func.count())
            .select_from(SupportTicket)
            .where(*cond, SupportTicket.status.in_(OPEN), SupportTicket.assigned_to.is_(None))
        )
        or 0
    )
    cond += _state(f)
    q = (
        select(SupportTicket, tcol)
        .where(*cond)
        .order_by(SupportTicket.created_at.desc(), SupportTicket.id)
    )
    got = (await session.execute(q.limit(limit) if limit else q)).all()
    rows = [t for t, _ in got]
    people = await _people(session, {t.assigned_to for t in rows})
    total = int(
        await session.scalar(select(func.count()).select_from(SupportTicket).where(*cond)) or 0
    )
    return {
        "state": f.state,
        "type": f.type,
        "types": {
            k: {"open": by_type_open.get(k, 0), "all": by_type_all.get(k, 0)}
            for k in (*TYPES, OTHER_TYPE)
        },
        "counts": counts,
        "open_now": sum(counts.get(s, 0) for s in OPEN),
        "open_unassigned": unassigned,
        "scope": "all" if staff.can_view("finance") else "assigned to me",
        "total": total,
        "assignees": await _assignees(session, staff, "ops_case"),
        "can_assign": _can_assign(staff),
        "handlers": await handlers(session, staff),
        "outcomes": list(OUTCOMES),
        "rows": [
            {
                "id": str(t.id),
                "ticket_no": t.ticket_no,
                "type": ty,
                "can_handle": _can_handle(staff, t),
                # written by the customer or the platform: it can carry personal data
                "subject": staff.show(t.subject, PERSONAL),
                "priority": t.priority,
                "state": t.status,
                "created_at": _iso(t.created_at),
                "resolved_at": _iso(t.resolved_at),
                # the age: open so far, or how long it took to close
                "hours": _took(t, now),
                "open": t.status in OPEN,
                "assignee": _person(staff, people.get(t.assigned_to)),
                "assigned_at": _iso(t.assigned_at),
                # written by staff: it can name the customer
                "action_taken": staff.show(t.action_taken, PERSONAL),
                "outcome": t.outcome,
                "linked": _link(t),
                "file_url": _cc_link(t.id),
            }
            for t, ty in got
        ],
    }


# ---- handling an exception (REQ-094) ----------------------------------------------------
# the areas whose "act" right handles a case: support (customer service), finance (money cases)
HANDLING = ("support", "finance")
OUTCOMES = ticket_service.OUTCOMES


def _can_assign(staff: Staff) -> bool:
    """Gives cases out: sees every case (finance) and acts on cases."""
    return staff.can_view("finance") and any(staff.can_act(a) for a in HANDLING)


def _can_handle(staff: Staff, t: SupportTicket) -> bool:
    return _can_assign(staff) or (
        t.assigned_to == staff.user_id and any(staff.can_act(a) for a in HANDLING)
    )


async def _handlers(session: AsyncSession) -> dict[uuid.UUID, User]:
    """Who can hold a case: a full admin, or a staff member whose role acts on cases; in
    both cases with two-factor sign-in on, without which the Control Center does not open."""
    admins = select(UserRole.user_id).where(UserRole.role == "admin")
    members = (
        select(StaffMember.user_id)
        .join(StaffRoleArea, StaffRoleArea.role_key == StaffMember.role_key)
        .where(StaffRoleArea.area.in_(HANDLING), StaffRoleArea.access == "act")
    )
    with_mfa = select(UserMfa.user_id).where(
        UserMfa.secret_enc.is_not(None), UserMfa.enabled_at.is_not(None)
    )
    ids = set(await session.scalars(admins.union(members))) & set(await session.scalars(with_mfa))
    return {k: u for k, u in (await _people(session, ids)).items() if u.closed_at is None}


async def handlers(session: AsyncSession, staff: Staff) -> list[dict]:
    """The people a case can be given to, for the one who gives cases out."""
    if not _can_assign(staff):
        return []
    people = await _handlers(session)
    return sorted(
        (p for p in (_person(staff, u) for u in people.values()) if p),
        key=lambda p: (p["name"] or p["email"] or "").lower(),
    )


async def _case(session: AsyncSession, case_id: str) -> SupportTicket:
    try:
        cid = uuid.UUID(case_id)
    except ValueError as exc:
        raise AppError("CC_NOT_FOUND", "No such exception.", status_code=404) from exc
    # locked: two people giving out or closing the same case wait for each other
    t = await session.scalar(select(SupportTicket).where(SupportTicket.id == cid).with_for_update())
    if t is None or t.kind != "ops_case":
        raise AppError("CC_NOT_FOUND", "No such exception.", status_code=404)
    if t.status not in OPEN:
        raise AppError("CC_CASE_CLOSED", "This case is closed.", status_code=409)
    return t


def _refused() -> AppError:
    return AppError(
        "CC_FORBIDDEN",
        "Your role does not handle this exception.",
        status_code=403,
        details={"area": AREA, "needs": "act"},
    )


async def _handled(session: AsyncSession, staff: Staff, t: SupportTicket) -> dict[str, Any]:
    people = await _people(session, {t.assigned_to})
    return {
        "id": str(t.id),
        "state": t.status,
        "open": t.status in OPEN,
        "assignee": _person(staff, people.get(t.assigned_to)),
        "assigned_at": _iso(t.assigned_at),
        "action_taken": staff.show(t.action_taken, PERSONAL),
        "outcome": t.outcome,
        "resolved_at": _iso(t.resolved_at),
    }


async def assign(
    session: AsyncSession, staff: Staff, case_id: str, assignee_id: str | None
) -> dict[str, Any]:
    """Give an exception to a person who acts on cases, or take it back (None)."""
    if not _can_assign(staff):
        raise _refused()
    t = await _case(session, case_id)
    who = None
    if assignee_id:
        try:
            who = uuid.UUID(assignee_id)
        except ValueError as exc:
            raise AppError("CC_BAD_FILTER", "No such staff member.", status_code=422) from exc
        if who not in await _handlers(session):
            raise AppError(
                "CC_BAD_FILTER",
                "A case can only go to a staff member whose role handles cases.",
                status_code=422,
            )
    await ticket_service.assign(session, actor_id=staff.user_id, ticket_id=t.id, assignee_id=who)
    if who is not None and t.status == "open":
        await ticket_service.set_status(
            session, actor_id=staff.user_id, ticket_id=t.id, status="in_progress"
        )
    return await _handled(session, staff, t)


async def handle(
    session: AsyncSession,
    staff: Staff,
    case_id: str,
    *,
    action_taken: str | None,
    outcome: str | None,
    close: bool,
) -> dict[str, Any]:
    """Record what was done and how it ended; closing needs both."""
    if not any(staff.can_act(a) for a in HANDLING):
        raise _refused()
    t = await _case(session, case_id)
    if not _can_handle(staff, t):
        raise _refused()
    action = (action_taken or "").strip() or None
    if outcome is not None and outcome not in OUTCOMES:
        raise AppError("CC_BAD_FILTER", "Unknown outcome.", status_code=422)
    if close and (not (action or t.action_taken) or not (outcome or t.outcome)):
        raise AppError(
            "CC_CASE_INCOMPLETE",
            "To close a case, write the action taken and choose its outcome.",
            status_code=422,
        )
    await ticket_service.record_handling(
        session, actor_id=staff.user_id, ticket_id=t.id, action_taken=action, outcome=outcome
    )
    if close and t.status in OPEN:
        await ticket_service.set_status(
            session, actor_id=staff.user_id, ticket_id=t.id, status="resolved"
        )
    return await _handled(session, staff, t)


# ---- downloads -----------------------------------------------------------------------


def _who(p: dict | None) -> str:
    return " · ".join(x for x in ((p or {}).get("name"), (p or {}).get("email")) if x)


def _linked_text(link: dict | None) -> str:
    if not link:
        return ""
    return " ".join(x for x in (link.get("type"), link.get("id") or link.get("ref")) if x)


def _filters_text(f: Filters, *, exceptions_: bool) -> str:
    text = []
    if f.type:
        text.append(f"type={f.type}")
    if f.state:
        text.append(f"state={f.state}")
    if f.start or f.end:
        text.append(f"opened={f.start or '…'}..{f.end or '…'}")
    if f.assignee:
        text.append(f"assignee={f.assignee}")
    if not exceptions_:
        text.append("test data included" if f.include_test else "test data left out")
    return ", ".join(text) or "none"


async def requests_csv(
    session: AsyncSession, staff: Staff, f: Filters, *, ip: str | None = None
) -> tuple[bytes, str]:
    """R-22: the requests with the filters on the screen."""
    staff.require_export(AREA)
    check_size((await requests(session, staff, f, limit=1))["total"])
    data = await requests(session, staff, f, limit=None)
    return await csv_download(
        session,
        staff,
        list_key="support_requests",
        title="Requests and support",
        entity_type="support_ticket",
        filters_text=_filters_text(f, exceptions_=False),
        header=["Ticket", "Requester", "Opened (UTC)", "State", "Priority", "Category",
                "Subject", "Assigned to", "Assigned (UTC)", "Resolved (UTC)", "Handling hours",
                "Linked record"],
        rows=[[r["ticket_no"], _who(r["requester"]), r["created_at"] or "", r["state"],
               r["priority"], r["category"] or "", r["subject"] or "",
               _who(r["assignee"]), r["assigned_at"] or "",
               r["resolved_at"] or "", r["hours"] if r["hours"] is not None else "",
               _linked_text(r["linked"])]
              for r in data["rows"]],
        ip=ip,
    )  # fmt: skip


async def exceptions_csv(
    session: AsyncSession, staff: Staff, f: Filters, *, ip: str | None = None
) -> tuple[bytes, str]:
    """R-23: the exceptions with the filters on the screen."""
    staff.require_export_any(AREA, "finance")
    check_size((await exceptions(session, staff, f, limit=1))["total"])
    data = await exceptions(session, staff, f, limit=None)
    return await csv_download(
        session,
        staff,
        list_key="exceptions",
        title="Exceptions",
        entity_type="ops_case",
        filters_text=_filters_text(f, exceptions_=True) + f", scope={data['scope']}",
        header=["Case", "Type", "Subject", "State", "Opened (UTC)", "Closed (UTC)", "Age hours",
                "Assigned to", "Action taken", "Outcome", "Linked record"],
        rows=[[r["ticket_no"], TYPES.get(r["type"], "Other"), r["subject"] or "", r["state"],
               r["created_at"] or "", r["resolved_at"] or "",
               r["hours"] if r["hours"] is not None else "", _who(r["assignee"]),
               r["action_taken"] or "", r["outcome"] or "", _linked_text(r["linked"])]
              for r in data["rows"]],
        ip=ip,
    )  # fmt: skip


# ---- a ticket's file (R6: replaces the old admin panel's ticket page) ------------------
TICKET_STATUSES = ticket_service.STATUSES


async def _ticket(session: AsyncSession, staff: Staff, ticket_id: str) -> SupportTicket:
    """The ticket, if this person may open it: a customer's request needs the support area; an
    exception needs support or finance, and customer service opens only the ones it holds."""
    try:
        tid = uuid.UUID(ticket_id)
    except ValueError as exc:
        raise AppError("CC_NOT_FOUND", "Ticket not found.", status_code=404) from exc
    t = await session.get(SupportTicket, tid)
    if t is None:
        raise AppError("CC_NOT_FOUND", "Ticket not found.", status_code=404)
    if t.kind == "ops_case":
        if not (staff.can_view(AREA) or staff.can_view("finance")):
            staff.require(AREA)
        if not staff.can_view("finance") and t.assigned_to != staff.user_id:
            raise AppError("CC_NOT_FOUND", "Ticket not found.", status_code=404)
    else:
        staff.require(AREA)
    return t


def _acts_on(staff: Staff, t: SupportTicket) -> None:
    """Replying, changing the status and taking a customer's request: a role that acts on
    support. An exception is handled from the exceptions list (assign, action, outcome)."""
    if t.kind != "support" or not staff.can_act(AREA):
        raise AppError(
            "CC_FORBIDDEN",
            "Your role does not open this part of the Control Center.",
            status_code=403,
            details={"area": AREA, "needs": "act"},
        )


async def ticket_file(session: AsyncSession, staff: Staff, ticket_id: str) -> dict[str, Any]:
    """A ticket: who asked, about what, the conversation (internal notes included), who holds
    it, what was done and how it ended, and its history."""
    t = await _ticket(session, staff, ticket_id)
    msgs = list(
        await session.scalars(
            select(SupportTicketMessage)
            .where(SupportTicketMessage.ticket_id == t.id)
            .order_by(SupportTicketMessage.created_at, SupportTicketMessage.id)
        )
    )
    logs = list(
        await session.scalars(
            select(AuditLog)
            .where(AuditLog.entity_type == "support_ticket", AuditLog.entity_id == str(t.id))
            .order_by(AuditLog.created_at, AuditLog.id)
        )
    )
    people = await _people(
        session,
        {t.user_id, t.assigned_to} | {m.author_id for m in msgs} | {r.actor_id for r in logs},
    )
    acts = t.kind == "support" and staff.can_act(AREA)
    return {
        "id": str(t.id),
        "ticket_no": t.ticket_no,
        "kind": t.kind,
        "requester": _person(staff, people.get(t.user_id), t.contact_email),
        "created_at": _iso(t.created_at),
        "updated_at": _iso(t.updated_at),
        "state": t.status,
        "open": t.status in OPEN,
        "priority": t.priority,
        "category": t.category,
        "source": t.source,
        "subject": staff.show(t.subject, PERSONAL),
        # the structured handoff the assistant writes, never the chat itself
        "summary": staff.show(t.summary, PERSONAL) if t.summary else None,
        "assignee": _person(staff, people.get(t.assigned_to)),
        "assigned_at": _iso(t.assigned_at),
        "mine": t.assigned_to == staff.user_id,
        "resolved_at": _iso(t.resolved_at),
        "csat": t.csat,
        "linked": _link(t),
        "action_taken": staff.show(t.action_taken, PERSONAL) if t.action_taken else None,
        "outcome": t.outcome,
        "messages": [
            {
                "at": _iso(m.created_at),
                "author_type": m.author_type,
                "author": _person(staff, people.get(m.author_id)),
                "internal": m.internal,
                "body": staff.show(m.body, PERSONAL),
            }
            for m in msgs
        ],
        "history": [
            {
                "at": _iso(r.created_at),
                "action": r.action,
                "by": (_person(staff, people.get(r.actor_id)) or {}).get("email"),
                "status": (r.after or {}).get("status") if isinstance(r.after, dict) else None,
            }
            for r in logs
        ],
        "can": {
            "reply": acts,
            "status": acts,
            "take": acts and t.assigned_to != staff.user_id,
            "release": acts and t.assigned_to == staff.user_id,
        },  # fmt: skip
        "statuses": list(TICKET_STATUSES),
        "outcomes": list(OUTCOMES),
    }


async def ticket_reply(
    session: AsyncSession,
    staff: Staff,
    ticket_id: str,
    *,
    body: str,
    internal: bool = False,
    status: str | None = None,
    action_taken: str | None = None,
    outcome: str | None = None,
) -> dict[str, Any]:
    """Answer the customer (told by notice and email) or leave an internal note, and set the
    status, the action taken and the outcome on the way."""
    t = await _ticket(session, staff, ticket_id)
    _acts_on(staff, t)
    await ticket_service.staff_reply(
        session,
        actor_id=staff.user_id,
        ticket_id=t.id,
        body=body,
        internal=internal,
        new_status=status or None,
        action_taken=action_taken,
        outcome=outcome or None,
    )
    return await ticket_file(session, staff, ticket_id)


async def ticket_status(
    session: AsyncSession, staff: Staff, ticket_id: str, status: str
) -> dict[str, Any]:
    t = await _ticket(session, staff, ticket_id)
    _acts_on(staff, t)
    if status not in TICKET_STATUSES:
        raise AppError("CC_BAD_FILTER", "Unknown status.", status_code=422)
    await ticket_service.set_status(session, actor_id=staff.user_id, ticket_id=t.id, status=status)
    return await ticket_file(session, staff, ticket_id)


async def ticket_take(
    session: AsyncSession, staff: Staff, ticket_id: str, *, take: bool
) -> dict[str, Any]:
    """Take the request (it is then with this person) or give it back to the queue."""
    t = await _ticket(session, staff, ticket_id)
    _acts_on(staff, t)
    if not take and t.assigned_to != staff.user_id:
        raise AppError("CC_BAD_FILTER", "This request is not with you.", status_code=409)
    await ticket_service.assign(
        session, actor_id=staff.user_id, ticket_id=t.id, assignee_id=staff.user_id if take else None
    )
    return await ticket_file(session, staff, ticket_id)
