"""The verification register (S-13 / S-15 / S-17; REQ-034, REQ-035, REQ-041, REQ-042, REQ-114).

Identity documents stay with Sumsub (client answer Q-02: no archive here). The register shows,
for every account that takes part in the platform (investor, owner, broker, liquidity
provider), where its Sumsub file stands: the state, the applicant reference, when it was
submitted and decided, why it was rejected, whether a person must look at it.

The states are the platform's own: ``pending`` = the row made at sign-up, Sumsub never opened;
``submitted`` = the person was given a Sumsub session (``kyc_service.start_verification``),
which happens before any document is sent. When the documents actually reached Sumsub is the
``applicantPending`` webhook it sends (``kyc_webhook_events``): shown as "documents sent".

* S-15 "needs attention": no verification started, rejected, waiting for a manual review, or
  documents sent to Sumsub more than ``STUCK_DAYS`` ago and still undecided (one who opened
  Sumsub and never sent anything waits on the person, not on a decision: not on this list).
* S-17: staff open an applicant's page in the Sumsub dashboard from here; each opening is
  written to the audit log (``cc.sumsub_opened``) before the address is given out. Only a role
  that sees identity documents gets it, and only for an account the register lists. The
  applicant reference and the rejection reason (free text from Sumsub or a reviewer) are
  identity-file data: a role that does not see documents gets them masked.
* Developers are not accounts on the platform (saved developer profiles): they have no Sumsub
  file and are not listed.

Test accounts (DF-02) are left out unless asked for. Staff accounts (the platform admin, a
listing editor, anyone holding a Control Center role) are not participants and are not listed.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Text, and_, case, cast, exists, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.config import get_settings
from app.core.errors import AppError
from app.models import KycVerification, StaffMember, UserRole
from app.models.base import AppRole
from app.models.compliance import KycWebhookEvent
from app.models.identity import User
from app.services.control.access import DOCUMENTS, PERSONAL, Staff
from app.services.control.export import check_size, csv_download
from app.services.control.investor_file import _iso
from app.services.control.sql import among

AREA = "compliance"
LIST_MAX = 500
STUCK_DAYS = 7
ROLES = (
    AppRole.investor.value,
    AppRole.owner.value,
    AppRole.broker.value,
    AppRole.liquidity_provider.value,
)
STATES = ("none", "pending", "submitted", "verified", "rejected")
# S-15: what needs a person
ATTENTION = ("none", "rejected", "manual_review", "stuck")


@dataclass(frozen=True)
class Filters:
    role: str | None = None
    state: str | None = None
    attention: str | None = None  # one of ATTENTION, or "any" (any of them)
    include_test: bool = False


def _stuck_since(now: dt.datetime) -> dt.datetime:
    return now - dt.timedelta(days=STUCK_DAYS)


def _sent():
    """When the documents last reached Sumsub (its ``applicantPending`` webhook)."""
    return (
        select(func.max(KycWebhookEvent.created_at))
        .where(
            KycWebhookEvent.applicant_id == KycVerification.provider_applicant_id,
            KycWebhookEvent.type == "applicantPending",
        )
        .scalar_subquery()
    )


def _base(f: Filters, now: dt.datetime) -> list:
    """Every condition but the state (the counts by state read the rest)."""
    if f.role and f.role not in ROLES:
        raise AppError("CC_BAD_FILTER", "Unknown role.", status_code=422)
    if f.attention and f.attention not in (*ATTENTION, "any"):
        raise AppError("CC_BAD_FILTER", "Unknown attention list.", status_code=422)
    roles = (f.role,) if f.role else ROLES
    cond: list = [
        exists(select(UserRole.id).where(UserRole.user_id == User.id, among(UserRole.role, roles)))
    ]
    # staff accounts (the platform admin, Control Center roles) are not participants
    cond.append(
        ~exists(
            select(UserRole.id).where(
                UserRole.user_id == User.id,
                UserRole.role.in_((AppRole.admin.value, AppRole.content_editor.value)),
            )
        )
    )
    cond.append(~exists(select(StaffMember.id).where(StaffMember.user_id == User.id)))
    if not f.include_test:
        cond.append(User.is_test.is_(False))
    if f.attention:
        cond.append(_attention(f.attention, now))
    return cond


def _attention(which: str, now: dt.datetime):
    k = KycVerification
    parts = {
        "none": k.id.is_(None),
        "rejected": k.status == "rejected",
        "manual_review": and_(k.manual_review_required.is_(True), k.status != "verified"),
        # documents sent for this attempt (a retry after a rejection starts a new one: an
        # older sending does not count)
        "stuck": and_(
            k.status == "submitted",
            _sent() >= func.coalesce(k.submitted_at, k.created_at),
            _sent() < _stuck_since(now),
        ),
    }
    return or_(*parts.values()) if which == "any" else parts[which]


def _why(v: KycVerification | None, sent: dt.datetime | None, now: dt.datetime) -> list[str]:
    """The S-15 lists this account is on."""
    if v is None:
        return ["none"]
    out = []
    if v.status == "rejected":
        out.append("rejected")
    if v.manual_review_required and v.status != "verified":
        out.append("manual_review")
    if (
        v.status == "submitted"
        and sent is not None
        and sent >= (v.submitted_at or v.created_at or sent)
        and sent < _stuck_since(now)
    ):
        out.append("stuck")
    return out


async def _read(
    session: AsyncSession, staff: Staff, f: Filters, *, limit: int | None, now: dt.datetime
) -> dict[str, Any]:
    if f.state and f.state not in STATES:
        raise AppError("CC_BAD_FILTER", "Unknown verification state.", status_code=422)
    state = case(
        (KycVerification.id.is_(None), literal("none")),
        else_=cast(KycVerification.status, Text),
    )
    base = select(User).outerjoin(KycVerification, KycVerification.user_id == User.id)
    cond = _base(f, now)
    counts = {
        str(s): int(n)
        for s, n in await session.execute(
            select(state, func.count(User.id))
            .select_from(User)
            .outerjoin(KycVerification, KycVerification.user_id == User.id)
            .where(*cond)
            .group_by(state)
        )
    }
    # each list counted within the role and state picked, so a count matches its list
    in_state = [state == f.state] if f.state else []
    attention = {
        a: int(
            await session.scalar(
                select(func.count(User.id))
                .select_from(User)
                .outerjoin(KycVerification, KycVerification.user_id == User.id)
                .where(*_base(Filters(role=f.role, include_test=f.include_test), now))
                .where(*in_state, _attention(a, now))
            )
            or 0
        )
        for a in ATTENTION
    }
    cond.extend(in_state)
    q = (
        base.add_columns(KycVerification, _sent().label("sent"))
        .where(*cond)
        .order_by(
            func.coalesce(KycVerification.submitted_at, KycVerification.created_at, User.created_at)
            .desc()
            .nulls_last(),
            User.id,
        )
    )
    got = (await session.execute(q.limit(limit) if limit else q)).all()
    ids = [u.id for u, _, _ in got]
    roles: dict[uuid.UUID, list[str]] = {}
    if ids:
        for uid, role in await session.execute(
            select(UserRole.user_id, UserRole.role)
            .where(among(UserRole.user_id, ids), UserRole.role.in_(ROLES))
            .order_by(UserRole.role)
        ):
            roles.setdefault(uid, []).append(str(role.value if hasattr(role, "value") else role))
    total = int(
        await session.scalar(
            select(func.count(User.id))
            .select_from(User)
            .outerjoin(KycVerification, KycVerification.user_id == User.id)
            .where(*cond)
        )
        or 0
    )
    opens = staff.can_view(AREA) and DOCUMENTS in staff.sees
    return {
        "role": f.role,
        "state": f.state,
        "attention": f.attention,
        "stuck_days": STUCK_DAYS,
        "counts": counts,
        "needs_attention": attention,
        "total": total,
        "opens_sumsub": opens,
        "include_test": f.include_test,
        "rows": [
            {
                "id": str(u.id),
                "name": staff.show(u.full_name, PERSONAL),
                "email": staff.show(u.email, PERSONAL, "email"),
                "roles": roles.get(u.id, []),
                "state": str(v.status.value if hasattr(v.status, "value") else v.status)
                if v
                else "none",
                "provider": v.provider if v else None,
                "applicant_id": staff.show(v.provider_applicant_id, DOCUMENTS) if v else None,
                "started_at": _iso(v.created_at) if v else None,
                "submitted_at": _iso(v.submitted_at) if v else None,
                "documents_sent_at": _iso(sent),
                "verified_at": _iso(v.verified_at) if v else None,
                "rejection_reason": staff.show(v.rejection_reason, DOCUMENTS) if v else None,
                "review_answer": v.last_review_answer if v else None,
                "manual_review": bool(v.manual_review_required) if v else False,
                "why": _why(v, sent, now),
                "joined_at": _iso(u.created_at),
                "test": bool(u.is_test),
            }
            for u, v, sent in got
        ],
    }


async def register(
    session: AsyncSession, staff: Staff, f: Filters, *, now: dt.datetime | None = None
) -> dict[str, Any]:
    """S-13 / S-15: every participant's verification, counted by state and by what needs a
    person."""
    staff.require(AREA)
    return await _read(session, staff, f, limit=LIST_MAX, now=now or dt.datetime.now(dt.UTC))


async def open_in_sumsub(
    session: AsyncSession, staff: Staff, user_id: str, *, ip: str | None = None
) -> dict[str, str]:
    """S-17: the applicant's page in the Sumsub dashboard, logged before it is given out."""
    staff.require(AREA)
    if DOCUMENTS not in staff.sees:
        raise AppError(
            "CC_FORBIDDEN",
            "Your role sees identity documents hidden.",
            status_code=403,
            details={"needs": DOCUMENTS},
        )
    try:
        uid = uuid.UUID(user_id)
    except ValueError as exc:
        raise AppError("CC_NOT_FOUND", "No such account.", status_code=404) from exc
    # only an account the register lists (not a staff account's file)
    listed = await session.scalar(
        select(User.id).where(
            User.id == uid, *_base(Filters(include_test=True), dt.datetime.now(dt.UTC))
        )
    )
    v = (
        await session.scalar(select(KycVerification).where(KycVerification.user_id == uid))
        if listed
        else None
    )
    if v is None or not v.provider_applicant_id:
        raise AppError("CC_NOT_FOUND", "This account has no Sumsub file to open.", status_code=404)
    await write_audit(
        session,
        action="cc.sumsub_opened",
        entity_type="user",
        entity_id=str(uid),
        actor_id=staff.user_id,
        after={"applicant_id": v.provider_applicant_id},
        ip=ip,
    )
    url = get_settings().sumsub_applicant_page.format(id=v.provider_applicant_id)
    return {"url": url}


def _filters_text(f: Filters) -> str:
    text = []
    if f.role:
        text.append(f"role={f.role}")
    if f.state:
        text.append(f"state={f.state}")
    if f.attention:
        text.append(f"needs attention={f.attention}")
    text.append("test data included" if f.include_test else "test data left out")
    return ", ".join(text)


WHY_LABEL = {
    "none": "no verification started",
    "rejected": "rejected",
    "manual_review": "waiting for a manual review",
    "stuck": f"documents sent more than {STUCK_DAYS} days ago, undecided",
}


async def register_csv(
    session: AsyncSession, staff: Staff, f: Filters, *, ip: str | None = None
) -> tuple[bytes, str]:
    """The S-15 statement (and the register) with the filters on the screen."""
    staff.require_export(AREA)
    now = dt.datetime.now(dt.UTC)
    check_size((await _read(session, staff, f, limit=1, now=now))["total"])
    data = await _read(session, staff, f, limit=None, now=now)
    return await csv_download(
        session,
        staff,
        list_key="verification",
        title="Verification register",
        entity_type="kyc_verification",
        filters_text=_filters_text(f),
        header=["Account id", "Name", "Email", "Roles", "State", "Sumsub applicant",
                "Started (UTC)", "Opened at Sumsub (UTC)", "Documents sent (UTC)",
                "Verified (UTC)", "Rejection reason",
                "Review answer", "Manual review", "Needs attention"],
        rows=[[r["id"], r["name"] or "", r["email"] or "", " ".join(r["roles"]), r["state"],
               r["applicant_id"] or "", r["started_at"] or "", r["submitted_at"] or "",
               r["documents_sent_at"] or "", r["verified_at"] or "",
               r["rejection_reason"] or "", r["review_answer"] or "",
               "yes" if r["manual_review"] else "", "; ".join(WHY_LABEL[w] for w in r["why"])]
              for r in data["rows"]],
        ip=ip,
    )  # fmt: skip
