"""Ownership, rights and their documents (client letter 2026-12-15, R4: RGT-1 … RGT-10).

* A right (RGT-) covers a platform, site, app, source code, smart contract, database, design,
  content, trademark, domain, account, software, AI service, certificate, licence or subscription
  (RGT-1, RGT-2). It records the kind of right, the legal holder, the contracting party and the
  delegate (RGT-3); the asset, provider, document and its term (RGT-4); what a code handover
  covers (RGT-6); what the contract allows and its limits, checked by the authorised reviewer
  (RGT-7).
* Its documents are ``cc_files`` of the section ``right``: every version kept with its approval
  date; separate rights to view, preview, download, edit and approve; each look audited (RGT-5,
  RGT-9).
* A file is complete when every document its subject needs has a current, approved, unexpired
  version; what is missing, expired or waiting is listed with who completes it, and alerts go out
  before the right or a document expires (RGT-8).
* The statement lists platforms, assets, holders and documents; a package of chosen documents is
  made as one ZIP for an inspection or a handover, by the downloader's rights (RGT-10).
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import uuid
import zipfile
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.errors import AppError
from app.models import CcFile, Provider, RightsRecord, RightsRequiredDoc, TechAsset
from app.services.control import rec_expenses, rec_files
from app.services.control.access import PLATFORM_ADMIN, Staff
from app.services.control.rec_common import (
    alert_days,
    as_uuid,
    choice,
    day,
    iso,
    like,
    list_id,
    names,
    required,
    staff_user,
    text,
    today,
    users,
)
from app.services.integrations import storage

AREA = "rights"
SUBJECTS = (
    "platform",
    "website",
    "app",
    "source_code",
    "smart_contract",
    "database",
    "design",
    "content",
    "trademark",
    "domain",
    "hosting",
    "email",
    "cloud",
    "software",
    "ai_service",
    "certificate",
    "licence",
    "subscription",
)
RIGHT_TYPES = ("ownership", "licence", "subscription", "account_admin")
STATUSES = ("draft", "active", "expired", "ended")
YES_NO = ("yes", "no", "limited", "unknown")
REVIEW = ("not_sent", "pending", "verified", "issues")
PACKAGE_MAX_FILES = 200
PACKAGE_MAX_BYTES = 200 * 1024 * 1024

_TEXT = {
    "title": 300,
    "description": 4000,
    "holder": 300,
    "contracting_party": 300,
    "delegate": 300,
    "document_no": 200,
    "document_version": 100,
    "scope": 4000,
    "term": 500,
    "repository": 500,
    "code_version": 200,
    "backup_location": 500,
    "backup_custodian": 300,
    "handover_ref": 200,
    "restrictions": 4000,
    "obligations": 4000,
    "third_party": 4000,
    "notes": 4000,
}
_DATES = {
    "document_date": "Document date",
    "starts_on": "Starts on",
    "expires_on": "Expires on",
    "renews_on": "Renews on",
}
_SNAP = (
    *_TEXT,
    "subject_type",
    "right_type",
    "asset_id",
    "provider_id",
    "platform_id",
    *_DATES,
    "status",
    "may_modify",
    "may_operate",
    "may_transfer",
    "review_status",
    "reviewer_id",
    "review_note",
    "responsible_id",
)


def _snapshot(r: RightsRecord) -> dict[str, Any]:
    return {k: iso(getattr(r, k)) for k in _SNAP}


async def _apply(session: AsyncSession, r: RightsRecord, body: dict[str, Any]) -> None:
    for k, n in _TEXT.items():
        if k in body:
            setattr(r, k, text(body.get(k), n))
    if "title" in body:
        r.title = required(body.get("title"), "Title", 300)
    if "subject_type" in body:
        r.subject_type = choice(body.get("subject_type"), SUBJECTS, "What it covers")
    if "right_type" in body:
        r.right_type = choice(body.get("right_type"), RIGHT_TYPES, "Kind of right")
    if "status" in body:
        r.status = choice(body.get("status"), STATUSES, "Status", "active")
    for k in ("may_modify", "may_operate", "may_transfer"):
        if k in body:
            setattr(r, k, choice(body.get(k), YES_NO, "Allowed", "unknown"))
    for k, what in _DATES.items():
        if k in body:
            setattr(r, k, day(body.get(k), what))
    if "asset_id" in body:
        aid = as_uuid(body.get("asset_id"), "Asset")
        if aid is not None and await session.get(TechAsset, aid) is None:
            raise AppError("CC_NOT_FOUND", "Asset not found.", status_code=404)
        r.asset_id = aid
    if "provider_id" in body:
        pid = as_uuid(body.get("provider_id"), "Provider")
        if pid is not None and await session.get(Provider, pid) is None:
            raise AppError("CC_NOT_FOUND", "Provider not found.", status_code=404)
        r.provider_id = pid
    if "platform_id" in body:
        r.platform_id = await list_id(
            session, "platform", body.get("platform_id"), "Platform", keep=r.platform_id
        )
    if "responsible_id" in body:
        r.responsible_id = await staff_user(session, body.get("responsible_id"), "Responsible")
    if r.starts_on and r.expires_on and r.expires_on < r.starts_on:
        raise AppError("CC_BAD_DATE", "The right expires before it starts.", status_code=422)


async def create(
    session: AsyncSession, staff: Staff, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    staff.require(AREA, act=True)
    r = RightsRecord(
        status="active",
        may_modify="unknown",
        may_operate="unknown",
        may_transfer="unknown",
        review_status="not_sent",
        created_by=staff.user_id,
        alerts_sent=[],
    )
    for k in ("title", "subject_type", "right_type"):
        body.setdefault(k, None)
    await _apply(session, r, body)
    session.add(r)
    await session.flush()
    await write_audit(
        session,
        action="cc.right_created",
        entity_type="cc_right",
        entity_id=str(r.id),
        actor_id=staff.user_id,
        after={**_snapshot(r), "ref": r.ref},
        ip=ip,
    )
    return await right(session, staff, r.id)


async def _lock(session: AsyncSession, right_id: Any) -> RightsRecord:
    rid = as_uuid(right_id, "Right")
    r = (
        await session.execute(select(RightsRecord).where(RightsRecord.id == rid).with_for_update())
    ).scalar_one_or_none()
    if r is None:
        raise AppError("CC_NOT_FOUND", "Right not found.", status_code=404)
    return r


async def update(
    session: AsyncSession, staff: Staff, right_id: Any, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    """Change the record. What the contract allows is the reviewer's to confirm: changing it
    after a check sends the record back for review."""
    staff.require(AREA, act=True)
    r = await _lock(session, right_id)
    body = {
        k: v for k, v in body.items() if k not in ("review_status", "reviewer_id", "review_note")
    }
    before = _snapshot(r)
    if "expires_on" in body:
        r.alerts_sent = [
            x for x in (r.alerts_sent or []) if str(x.get("mark", "")).startswith("doc:")
        ]
    await _apply(session, r, body)
    after = _snapshot(r)
    changed = {k for k in after if after[k] != before[k]}
    checked = {
        "right_type",
        "holder",
        "scope",
        "term",
        "expires_on",
        "may_modify",
        "may_operate",
        "may_transfer",
        "restrictions",
        "obligations",
        "third_party",
    }
    if changed & checked and r.review_status in ("verified", "issues"):
        r.review_status = "pending"
        changed.add("review_status")
        after["review_status"] = "pending"
    if changed:
        r.updated_at = dt.datetime.now(dt.UTC)
        await session.flush()
        await write_audit(
            session,
            action="cc.right_changed",
            entity_type="cc_right",
            entity_id=str(r.id),
            actor_id=staff.user_id,
            before={k: before[k] for k in changed},
            after={k: after[k] for k in changed},
            ip=ip,
        )
    return await right(session, staff, r.id)


async def send_for_review(
    session: AsyncSession, staff: Staff, right_id: Any, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    """Ask the authorised reviewer to check what the right covers (RGT-7)."""
    from app.services import notification_service
    from app.services.control.access import staff_for_job

    staff.require(AREA, act=True)
    r = await _lock(session, right_id)
    reviewer = await staff_user(session, body.get("reviewer_id"), "Reviewer")
    if reviewer is None:
        raise AppError("CC_MISSING", "Pick the reviewer.", status_code=422)
    who = await staff_for_job(session, reviewer)
    if not who.can_approve(AREA):
        raise AppError(
            "CC_BAD_CHOICE",
            "The reviewer needs the right to approve rights documents.",
            status_code=422,
        )
    before = {"review_status": r.review_status, "reviewer_id": iso(r.reviewer_id)}
    r.review_status, r.reviewer_id, r.review_note, r.reviewed_at = "pending", reviewer, None, None
    r.updated_at = dt.datetime.now(dt.UTC)
    await session.flush()
    await write_audit(
        session,
        action="cc.right_review_requested",
        entity_type="cc_right",
        entity_id=str(r.id),
        actor_id=staff.user_id,
        before=before,
        after={
            "review_status": "pending",
            "reviewer_id": str(reviewer),
            "note": text(body.get("note"), 1000),
        },
        ip=ip,
    )
    await notification_service.notify(
        session,
        user_id=reviewer,
        type="cc_right_review",
        title=f"A right to check: {r.ref}",
        message=f"{r.ref} {r.title}: check what the right covers and its documents.",
    )
    return await right(session, staff, r.id)


async def record_review(
    session: AsyncSession, staff: Staff, right_id: Any, body: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    """The reviewer's finding: verified, or issues with a note."""
    staff.require_approve(AREA)
    r = await _lock(session, right_id)
    if r.review_status != "pending":
        raise AppError("CC_NOT_PENDING", "This right is not waiting for review.", status_code=409)
    if r.reviewer_id and r.reviewer_id != staff.user_id and PLATFORM_ADMIN not in staff.roles:
        raise AppError(
            "CC_FORBIDDEN", "Another reviewer was asked to check this right.", status_code=403
        )
    decision = choice(body.get("decision"), ("verified", "issues"), "Finding")
    note = text(body.get("note"), 4000)
    if decision == "issues" and not note:
        raise AppError("CC_MISSING", "Say what the issues are.", status_code=422)
    r.review_status, r.review_note, r.reviewed_at, r.reviewer_id = (
        decision,
        note,
        dt.datetime.now(dt.UTC),
        staff.user_id,
    )
    await session.flush()
    await write_audit(
        session,
        action="cc.right_reviewed",
        entity_type="cc_right",
        entity_id=str(r.id),
        actor_id=staff.user_id,
        before={"review_status": "pending"},
        after={"review_status": decision, "note": note},
        ip=ip,
    )
    return await right(session, staff, r.id)


# --- completeness (RGT-8) -------------------------------------------------------------------- #
async def _required(session: AsyncSession) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for s, d in (
        await session.execute(select(RightsRequiredDoc.subject_type, RightsRequiredDoc.doc_type))
    ).all():
        out.setdefault(s, []).append(d)
    return out


async def _docs(session: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[CcFile]]:
    out: dict[uuid.UUID, list[CcFile]] = {}
    if not ids:
        return out
    for f in await session.scalars(
        select(CcFile)
        .where(CcFile.section == "right", CcFile.record_id.in_(ids), CcFile.is_current)
        .order_by(CcFile.uploaded_at)
    ):
        out.setdefault(f.record_id, []).append(f)
    return out


def completeness(
    r: RightsRecord, needed: list[str], docs: list[CcFile], on: dt.date
) -> dict[str, Any]:
    """Each needed document's state: approved | pending | rejected | expired | missing; the file
    is complete when every one is approved and the right itself has not expired."""
    items = []
    for kind in needed:
        mine = [f for f in docs if f.doc_type == kind]
        state = "missing"
        if any(
            f.review_status == "approved" and (f.expires_on is None or f.expires_on >= on)
            for f in mine
        ):
            state = "approved"
        elif any(f.review_status == "approved" for f in mine):
            state = "expired"
        elif any(f.review_status == "pending" for f in mine):
            state = "pending"
        elif any(f.review_status == "rejected" for f in mine):
            state = "rejected"
        items.append({"doc_type": kind, "state": state})
    expired_docs = [
        {"file": f.ref, "doc_type": f.doc_type, "expires_on": iso(f.expires_on)}
        for f in docs
        if f.expires_on and f.expires_on < on
    ]
    right_expired = bool(r.expires_on and r.expires_on < on)
    done = sum(1 for i in items if i["state"] == "approved")
    return {
        "needed": items,
        "done": done,
        "of": len(items),
        "complete": done == len(items) and not right_expired and not expired_docs,
        "right_expired": right_expired,
        "expired_documents": expired_docs,
        "waiting_review": sum(1 for f in docs if f.review_status == "pending"),
    }


def shown_status(r: RightsRecord, on: dt.date) -> str:
    if r.status == "active" and r.expires_on and r.expires_on < on:
        return "expired"
    return r.status


# --- reading --------------------------------------------------------------------------------- #
def _filters(q: Select, f: dict[str, Any]) -> Select:
    for key, col, allowed in (
        ("subject", RightsRecord.subject_type, SUBJECTS),
        ("right_type", RightsRecord.right_type, RIGHT_TYPES),
        ("status", RightsRecord.status, STATUSES),
        ("review", RightsRecord.review_status, REVIEW),
    ):
        if f.get(key) in allowed:
            q = q.where(col == f[key])
    for key, col in (
        ("asset", RightsRecord.asset_id),
        ("provider", RightsRecord.provider_id),
        ("platform", RightsRecord.platform_id),
        ("responsible", RightsRecord.responsible_id),
    ):
        if f.get(key):
            q = q.where(col == as_uuid(f[key], key.title()))
    exp = day(f.get("expires_before"), "Expires before")
    if exp:
        q = q.where(RightsRecord.expires_on <= exp)
    cond = like(
        [
            RightsRecord.ref,
            RightsRecord.title,
            RightsRecord.holder,
            RightsRecord.contracting_party,
            RightsRecord.document_no,
            RightsRecord.repository,
        ],
        f.get("q"),
    )
    if cond is not None:
        q = q.where(cond)
    return q


async def _shape(
    session: AsyncSession, staff: Staff, rows_: list[RightsRecord]
) -> list[dict[str, Any]]:
    on = today()
    ids = [r.id for r in rows_]
    needed = await _required(session)
    docs = await _docs(session, ids)
    lists = await names(session, {r.platform_id for r in rows_})
    assets = {
        a.id: a
        for a in await session.scalars(
            select(TechAsset).where(
                TechAsset.id.in_({r.asset_id for r in rows_ if r.asset_id} or {uuid.uuid4()})
            )
        )
    }
    provs = dict(
        (
            await session.execute(
                select(Provider.id, Provider.name).where(
                    Provider.id.in_(
                        {r.provider_id for r in rows_ if r.provider_id} or {uuid.uuid4()}
                    )
                )
            )
        ).all()
    )
    people = await users(
        session, {r.responsible_id for r in rows_} | {r.reviewer_id for r in rows_}
    )
    out = []
    for r in rows_:
        a = assets.get(r.asset_id)
        out.append(
            {
                "id": str(r.id),
                "ref": r.ref,
                **{k: getattr(r, k) for k in _TEXT},
                "subject_type": r.subject_type,
                "right_type": r.right_type,
                "asset": {"id": str(a.id), "ref": a.ref, "name": a.name} if a else None,
                "provider": {"id": str(r.provider_id), "name": provs.get(r.provider_id)}
                if r.provider_id
                else None,
                "platform": lists.get(r.platform_id),
                **{k: iso(getattr(r, k)) for k in _DATES},
                "status": r.status,
                "shown_status": shown_status(r, on),
                "may_modify": r.may_modify,
                "may_operate": r.may_operate,
                "may_transfer": r.may_transfer,
                "review_status": r.review_status,
                "reviewer": people.get(r.reviewer_id),
                "review_note": r.review_note,
                "reviewed_at": iso(r.reviewed_at),
                "responsible": people.get(r.responsible_id),
                "completeness": completeness(
                    r, needed.get(r.subject_type, []), docs.get(r.id, []), on
                ),
                "files": len(docs.get(r.id, [])),
            }
        )
    return out


async def listing(
    session: AsyncSession, staff: Staff, f: dict[str, Any], limit: int = 200, offset: int = 0
) -> dict[str, Any]:
    staff.require(AREA)
    total = int(
        await session.scalar(
            select(func.count()).select_from(_filters(select(RightsRecord.id), f).subquery())
        )
        or 0
    )
    q = _filters(select(RightsRecord), f).order_by(RightsRecord.subject_type, RightsRecord.title)
    if limit:
        q = q.limit(min(max(limit, 1), 1000)).offset(max(offset, 0))
    rows_ = await _shape(session, staff, list(await session.scalars(q)))
    if f.get("complete") in ("yes", "no"):
        rows_ = [r for r in rows_ if r["completeness"]["complete"] is (f["complete"] == "yes")]
    return {"total": total, "rows": rows_}


async def right(session: AsyncSession, staff: Staff, right_id: Any) -> dict[str, Any]:
    staff.require(AREA)
    r = await session.get(RightsRecord, as_uuid(right_id, "Right"))
    if r is None:
        raise AppError("CC_NOT_FOUND", "Right not found.", status_code=404)
    await session.refresh(r)
    d = (await _shape(session, staff, [r]))[0]
    d["files"] = await rec_files.files_of(session, staff, "right", r.id)
    d["asset_files"] = (
        await rec_files.files_of(session, staff, "asset", r.asset_id)
        if r.asset_id and staff.can_view("tech")
        else []
    )
    d["history"] = await rec_expenses.history(session, "cc_right", r.id)
    d["may"] = {
        "edit": staff.can_act(AREA),
        "review": staff.can_approve(AREA) and r.review_status == "pending",
        "package": staff.can_export(AREA),
    }
    return d


async def overview(session: AsyncSession, staff: Staff) -> dict[str, Any]:
    """Files by state: complete, missing documents, documents waiting for review, expired or
    expiring within the longest alert window, and rights waiting for the reviewer."""
    staff.require(AREA)
    data = await listing(session, staff, {}, limit=0)
    rows_ = data["rows"]
    window = max(await alert_days(session) or [30])
    on = today()
    soon = on + dt.timedelta(days=window)
    return {
        "rights": len(rows_),
        "complete": sum(1 for r in rows_ if r["completeness"]["complete"]),
        "missing_documents": sum(
            1
            for r in rows_
            if any(i["state"] in ("missing", "rejected") for i in r["completeness"]["needed"])
        ),
        "waiting_document_review": sum(r["completeness"]["waiting_review"] for r in rows_),
        "waiting_rights_review": sum(1 for r in rows_ if r["review_status"] == "pending"),
        "expired": sum(
            1
            for r in rows_
            if r["shown_status"] == "expired" or r["completeness"]["expired_documents"]
        ),
        "expiring_soon": sum(
            1
            for r in rows_
            if r["expires_on"] and on <= dt.date.fromisoformat(r["expires_on"]) <= soon
        ),
        "window_days": window,
    }


# --- alerts ---------------------------------------------------------------------------------- #
async def _rights_people(session: AsyncSession) -> list[uuid.UUID]:
    from app.models import StaffMember, StaffRoleArea, UserRole
    from app.models.base import AppRole
    from app.models.identity import User

    roles = select(StaffRoleArea.role_key).where(
        StaffRoleArea.area == AREA, StaffRoleArea.access == "act"
    )
    ids = set(
        (
            await session.scalars(
                select(StaffMember.user_id).where(StaffMember.role_key.in_(roles))
            )
        ).all()
    )
    if not ids:
        ids = set(
            (
                await session.scalars(
                    select(UserRole.user_id).where(UserRole.role == AppRole.admin)
                )
            ).all()
        )
    return list(
        (
            await session.scalars(
                select(User.id).where(User.id.in_(ids or {uuid.uuid4()}), User.closed_at.is_(None))
            )
        ).all()
    )


async def run_alerts(session: AsyncSession, on: dt.date) -> int:
    """Before a right or one of its current documents expires (at the alert days) and once when it
    has expired: tell who completes the file (else whoever acts on rights)."""
    from app.core.config import get_settings
    from app.services import notification_service

    days = sorted(await alert_days(session))
    window = max(days or [30])
    link = get_settings().app_base_url.rstrip("/") + "/control-center/records/rights"
    horizon = on + dt.timedelta(days=window)
    rights = list(
        await session.scalars(
            select(RightsRecord)
            .where(RightsRecord.status.in_(("active", "draft")))
            .with_for_update()
        )
    )
    docs = await _docs(session, [r.id for r in rights])
    everyone: list[uuid.UUID] | None = None
    sent = 0
    for r in rights:
        marks = {str(x.get("mark")) for x in (r.alerts_sent or [])}
        due: list[tuple[str, dt.date, str]] = []
        if r.expires_on and r.expires_on <= horizon:
            due.append(("", r.expires_on, f"{r.ref} {r.title}"))
        for f in docs.get(r.id, []):
            if f.expires_on and f.expires_on <= horizon:
                due.append(
                    (
                        f"doc:{f.id}:",
                        f.expires_on,
                        f"{f.ref} {f.title or f.filename} of {r.ref} {r.title}",
                    )
                )
        new_marks: list[str] = []
        lines: list[str] = []
        for prefix, exp, what in due:
            left = (exp - on).days
            fresh = (
                ([f"{prefix}overdue"] if f"{prefix}overdue" not in marks else [])
                if left < 0
                else [f"{prefix}{d}" for d in days if left <= d and f"{prefix}{d}" not in marks]
            )
            if fresh:
                new_marks += fresh
                lines.append(
                    f"{what}: expired on {exp.isoformat()}."
                    if left < 0
                    else f"{what}: expires on {exp.isoformat()} ({left} days)."
                )
        if not new_marks:
            continue
        if r.responsible_id:
            who = [r.responsible_id]
        else:
            if everyone is None:
                everyone = await _rights_people(session)
            who = everyone
        title = f"Rights file to renew: {r.ref}"
        message = " ".join(lines)
        for uid in who:
            await notification_service.notify(
                session,
                user_id=uid,
                type="cc_right_expiry",
                title=title,
                message=message[:1000],
                email_category="cc_records",
                email_subject=title,
                email_body=f"{message}\n\n{link}",
            )
        r.alerts_sent = [
            *(r.alerts_sent or []),
            *({"mark": m, "on": on.isoformat()} for m in new_marks),
        ]
        sent += 1
    await session.flush()
    return sent


# --- statement and package (RGT-10) ---------------------------------------------------------- #
HEADER = [
    "Reference",
    "Covers",
    "Title",
    "Kind of right",
    "Holder",
    "Contracting party",
    "Delegate",
    "Platform",
    "Asset",
    "Provider",
    "Document no.",
    "Document date",
    "Version",
    "Status",
    "Starts on",
    "Expires on",
    "Renews on",
    "Repository",
    "Code version",
    "Backup location",
    "Backup custodian",
    "Handover minutes",
    "May modify",
    "May operate",
    "May transfer",
    "Review",
    "Reviewer",
    "File complete",
    "Documents approved",
    "Missing or waiting",
    "Responsible",
]


def csv_rows(found: list[dict[str, Any]]) -> list[list[Any]]:
    out = []
    for r in found:
        c = r["completeness"]
        out.append(
            [
                r["ref"],
                r["subject_type"],
                r["title"],
                r["right_type"],
                r["holder"],
                r["contracting_party"],
                r["delegate"],
                (r["platform"] or {}).get("name"),
                (r["asset"] or {}).get("ref"),
                (r["provider"] or {}).get("name"),
                r["document_no"],
                r["document_date"],
                r["document_version"],
                r["shown_status"],
                r["starts_on"],
                r["expires_on"],
                r["renews_on"],
                r["repository"],
                r["code_version"],
                r["backup_location"],
                r["backup_custodian"],
                r["handover_ref"],
                r["may_modify"],
                r["may_operate"],
                r["may_transfer"],
                r["review_status"],
                (r["reviewer"] or {}).get("email"),
                "yes" if c["complete"] else "no",
                f"{c['done']} of {c['of']}",
                " ".join(
                    f"{i['doc_type']}:{i['state']}" for i in c["needed"] if i["state"] != "approved"
                ),
                (r["responsible"] or {}).get("email"),
            ]
        )
    return out


async def export_statement(
    session: AsyncSession, staff: Staff, f: dict[str, Any], ip: str | None
) -> tuple[bytes, str]:
    from app.services.control.export import check_size, csv_download

    staff.require(AREA)
    staff.require_export(AREA)
    data = await listing(session, staff, f, limit=0)
    check_size(len(data["rows"]))
    return await csv_download(
        session,
        staff,
        list_key="records_rights",
        title="Platforms, assets, rights holders and documents",
        entity_type="cc_right",
        filters_text=rec_expenses.filters_text(f),
        header=HEADER,
        rows=csv_rows(data["rows"]),
        ip=ip,
    )


async def package(
    session: AsyncSession, staff: Staff, body: dict[str, Any], ip: str | None
) -> tuple[bytes, str]:
    """One ZIP of the chosen documents (rights documents, and the linked assets' documents for
    who may download technology's): each file under its record's reference, with a list of what
    is inside. Only current versions unless a past one is picked by its id; each file is checked
    against the downloader's rights; the package is audited file by file."""
    staff.require(AREA)
    staff.require_export(AREA)
    ids = [as_uuid(i, "Document") for i in (body.get("file_ids") or [])]
    ids = [i for i in dict.fromkeys(ids) if i]
    if not ids:
        raise AppError("CC_MISSING", "Pick the documents to put in the package.", status_code=422)
    if len(ids) > PACKAGE_MAX_FILES:
        raise AppError(
            "CC_TOO_MANY", f"At most {PACKAGE_MAX_FILES} documents a package.", status_code=422
        )
    files = list(await session.scalars(select(CcFile).where(CcFile.id.in_(ids))))
    if len(files) != len(ids):
        raise AppError("CC_NOT_FOUND", "Document not found.", status_code=404)
    for f in files:
        area = rec_files.SECTION_AREA[f.section]
        if f.section not in ("right", "asset", "renewal"):
            raise AppError(
                "CC_BAD_CHOICE",
                "A package holds rights and technical documents only.",
                status_code=422,
            )
        staff.require(area)
        staff.require_export(area)
    if sum(f.size for f in files) > PACKAGE_MAX_BYTES:
        raise AppError(
            "FILE_TOO_LARGE",
            "The package would be larger than 200 MB: pick fewer documents.",
            status_code=413,
        )
    refs: dict[uuid.UUID, str] = {}
    for model in (RightsRecord, TechAsset):
        wanted = {f.record_id for f in files}
        refs.update(
            dict(
                (
                    await session.execute(select(model.id, model.ref).where(model.id.in_(wanted)))
                ).all()
            )
        )
    from app.models import TechRenewal

    refs.update(
        dict(
            (
                await session.execute(
                    select(TechRenewal.id, TechRenewal.ref).where(
                        TechRenewal.id.in_({f.record_id for f in files})
                    )
                )
            ).all()
        )
    )
    buf = io.BytesIO()
    manifest = io.StringIO()
    w = csv.writer(manifest)
    w.writerow(
        [
            "Path in the package",
            "Document",
            "Record",
            "Section",
            "Type",
            "Title",
            "Version",
            "Current",
            "Review",
            "Approved on",
            "Expires on",
            "SHA-256",
            "Uploaded",
        ]
    )
    used: set[str] = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(files, key=lambda x: (refs.get(x.record_id, ""), x.doc_type, x.version)):
            try:
                data = storage.load(f.storage_key)
            except storage.StorageNotFound:
                raise AppError(
                    "CC_FILE_MISSING", f"{f.ref} is missing from storage.", status_code=410
                ) from None
            safe = (
                "".join(c if c.isalnum() or c in "._- " else "_" for c in f.filename)[:120]
                or "document"
            )
            path = f"{refs.get(f.record_id, 'record')}/{f.ref}-v{f.version}-{safe}"
            while path in used:
                path = "_" + path
            used.add(path)
            z.writestr(path, data)
            w.writerow(
                [
                    path,
                    f.ref,
                    refs.get(f.record_id),
                    f.section,
                    f.doc_type,
                    f.title,
                    f.version,
                    "yes" if f.is_current else "no",
                    f.review_status,
                    iso(f.reviewed_at),
                    iso(f.expires_on),
                    f.sha256,
                    iso(f.uploaded_at),
                ]
            )
        z.writestr("contents.csv", "﻿" + manifest.getvalue())
    purpose = text(body.get("purpose"), 300)
    await write_audit(
        session,
        action="cc.package_downloaded",
        entity_type="cc_right",
        actor_id=staff.user_id,
        after={"files": sorted(f.ref for f in files), "purpose": purpose, "bytes": buf.tell()},
        ip=ip,
    )
    name = f"rights-package-{today().isoformat()}.zip"
    return buf.getvalue(), name
