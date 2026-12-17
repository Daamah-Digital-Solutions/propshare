"""S-54: staff roles and rights (P2-6, DF-18).

Anyone with the ``staff`` area sees the roles, what each opens and who holds them. Giving or
taking a role, or changing what a role opens, is the platform admin's alone: ``act`` on this
area cannot be given to any other role, so no role can widen its own rights or hand itself
another. Every change is written to the audit log with its values before and after, and takes
effect on the person's next request (rights are read on each one).

The platform admin role is ``locked``: its rights are fixed in code (``access.rights_for``) and
it is held by the ``admin`` app role, given in the admin panel, never here.
"""

from __future__ import annotations

import decimal
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.errors import AppError
from app.models import ApprovalLimit, StaffMember, StaffRole, StaffRoleArea, UserRole
from app.models.base import AppRole
from app.models.identity import User
from app.services.control.access import (
    ACCESS,
    AREAS,
    BANK,
    DOCUMENTS,
    KINDS,
    PERSONAL,
    PLATFORM_ADMIN,
    Staff,
)

AREA = "staff"
_ADMIN_ONLY = "Only the platform admin gives roles and changes what they open."


def _require_admin(staff: Staff) -> None:
    staff.require(AREA, act=True)
    if PLATFORM_ADMIN not in staff.roles:  # act here is never given to another role; belt
        raise AppError("CC_FORBIDDEN", _ADMIN_ONLY, status_code=403, details={"area": AREA})


_SEES_COLUMN = {PERSONAL: "sees_personal", BANK: "sees_bank", DOCUMENTS: "sees_documents"}


async def _role(session: AsyncSession, key: str, *, lock: bool = False) -> StaffRole:
    q = select(StaffRole).where(StaffRole.key == key)
    role = (await session.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if role is None:
        raise AppError("CC_NOT_FOUND", "No role with this key.", status_code=404)
    return role


def _sees(role: StaffRole) -> list[str]:
    return sorted(k for k, col in _SEES_COLUMN.items() if getattr(role, col))


_NONE = {"access": "none", "export": False, "approve": False, "preview": False}


def _fill(found: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {a: found.get(a, dict(_NONE)) for a in AREAS}


def _right(r: StaffRoleArea) -> dict[str, Any]:
    return {
        "access": r.access,
        "export": r.can_export,
        "approve": r.can_approve,
        "preview": r.can_preview,
    }


async def _areas(session: AsyncSession, key: str) -> dict[str, dict[str, Any]]:
    rows = await session.scalars(select(StaffRoleArea).where(StaffRoleArea.role_key == key))
    return _fill({r.area: _right(r) for r in rows})


async def _limits(session: AsyncSession, key: str | None = None) -> dict[str, dict[str, Any]]:
    """role -> area -> approval ceiling in USD as text (None: no ceiling)."""
    q = select(ApprovalLimit)
    if key is not None:
        q = q.where(ApprovalLimit.role_key == key)
    out: dict[str, dict[str, Any]] = {}
    for row in await session.scalars(q):
        out.setdefault(row.role_key, {})[row.area] = (
            None if row.max_usd is None else str(row.max_usd)
        )
    return out


async def roles(session: AsyncSession, staff: Staff) -> list[dict[str, Any]]:
    staff.require(AREA)
    counts = dict(
        (
            await session.execute(
                select(StaffMember.role_key, func.count()).group_by(StaffMember.role_key)
            )
        ).all()
    )
    admins = await session.scalar(
        select(func.count()).select_from(UserRole).where(UserRole.role == AppRole.admin)
    )
    by_role: dict[str, dict[str, dict[str, Any]]] = {}
    for r in await session.scalars(select(StaffRoleArea)):
        by_role.setdefault(r.role_key, {})[r.area] = _right(r)
    limits = await _limits(session)
    out = []
    for role in await session.scalars(select(StaffRole).order_by(StaffRole.sort, StaffRole.key)):
        out.append(
            {
                "key": role.key,
                "name": role.name,
                "name_ar": role.name_ar,
                "locked": role.locked,
                "sees": _sees(role),
                "areas": _fill(by_role.get(role.key, {})),
                # the approval ceiling per area it approves in (USD); an area missing: none
                "limits": limits.get(role.key, {}),
                "members": int(admins or 0)
                if role.key == PLATFORM_ADMIN
                else counts.get(role.key, 0),
            }
        )
    return out


async def members(session: AsyncSession, staff: Staff) -> list[dict[str, Any]]:
    """Everyone with a role: the platform admins (from the admin panel) and the grants here."""
    staff.require(AREA)
    out: list[dict[str, Any]] = []
    admins = await session.execute(
        select(User.id, User.email, User.full_name, User.closed_at)
        .join(UserRole, UserRole.user_id == User.id)
        .where(UserRole.role == AppRole.admin)
        .order_by(User.email)
    )
    for uid, email, name, closed in admins.all():
        out.append(
            {
                "grant_id": None,
                "user_id": str(uid),
                "email": staff.show(email, PERSONAL, "email"),
                "name": staff.show(name, PERSONAL),
                "role_key": PLATFORM_ADMIN,
                "closed": closed is not None,
                "granted_at": None,
                "from_admin_panel": True,
            }
        )
    grants = await session.execute(
        select(StaffMember, User.email, User.full_name, User.closed_at)
        .join(User, User.id == StaffMember.user_id)
        .order_by(User.email, StaffMember.role_key)
    )
    for m, email, name, closed in grants.all():
        out.append(
            {
                "grant_id": str(m.id),
                "user_id": str(m.user_id),
                "email": staff.show(email, PERSONAL, "email"),
                "name": staff.show(name, PERSONAL),
                "role_key": m.role_key,
                "closed": closed is not None,
                "granted_at": m.created_at.isoformat(),
                "from_admin_panel": False,
            }
        )
    return out


async def grant(
    session: AsyncSession, staff: Staff, *, email: str, role_key: str, ip: str | None = None
) -> dict[str, Any]:
    _require_admin(staff)
    role = await _role(session, role_key)
    if role.locked:
        raise AppError(
            "CC_ROLE_LOCKED",
            "The platform admin role is given in the admin panel (the admin role), not here.",
            status_code=409,
        )
    user = (
        await session.execute(select(User).where(func.lower(User.email) == email.strip().lower()))
    ).scalar_one_or_none()
    if user is None:
        raise AppError("CC_NOT_FOUND", "No account with this email.", status_code=404)
    if user.closed_at is not None:
        raise AppError("CC_ACCOUNT_CLOSED", "This account is closed.", status_code=409)
    member = StaffMember(user_id=user.id, role_key=role.key, granted_by=staff.user_id)
    try:
        async with session.begin_nested():
            session.add(member)
            await session.flush()
    except IntegrityError as exc:
        if "staff_members_once" not in str(exc.orig):
            raise  # not a second grant (the account or the role went meanwhile)
        raise AppError(
            "CC_ALREADY_GRANTED", "This person already has this role.", status_code=409
        ) from exc
    await write_audit(
        session,
        action="staff.role_granted",
        entity_type="staff_member",
        entity_id=str(member.id),
        actor_id=staff.user_id,
        after={"user_id": str(user.id), "email": user.email, "role": role.key},
        ip=ip,
    )
    return {"grant_id": str(member.id), "user_id": str(user.id), "role_key": role.key}


async def revoke(
    session: AsyncSession, staff: Staff, *, grant_id: str, ip: str | None = None
) -> None:
    _require_admin(staff)
    try:
        key = uuid.UUID(grant_id)
    except ValueError as exc:
        raise AppError("CC_NOT_FOUND", "No such role grant.", status_code=404) from exc
    member = (
        await session.execute(select(StaffMember).where(StaffMember.id == key).with_for_update())
    ).scalar_one_or_none()
    if member is None:
        raise AppError("CC_NOT_FOUND", "No such role grant.", status_code=404)
    email = await session.scalar(select(User.email).where(User.id == member.user_id))
    before = {"user_id": str(member.user_id), "email": email, "role": member.role_key}
    await session.delete(member)
    await write_audit(
        session,
        action="staff.role_revoked",
        entity_type="staff_member",
        entity_id=str(member.id),
        actor_id=staff.user_id,
        before=before,
        ip=ip,
    )


async def update_role(
    session: AsyncSession,
    staff: Staff,
    key: str,
    *,
    areas: dict[str, dict[str, Any]] | None = None,
    sees: list[str] | None = None,
    limits: dict[str, str | None] | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    """Change what a role opens (any areas given), what it sees in full (if given) and up to
    what total it approves per area (if given: an empty value is no ceiling). Approve and
    preview not sent for an area keep their current values."""
    _require_admin(staff)
    role = await _role(session, key, lock=True)
    if role.locked:
        raise AppError(
            "CC_ROLE_LOCKED", "This role's rights are fixed and cannot be changed.", status_code=409
        )
    current = await _areas(session, key)
    wanted: dict[str, dict[str, Any]] = {}
    for area, right in (areas or {}).items():
        if area not in AREAS:
            raise AppError("CC_BAD_RIGHTS", f"Unknown area: {area}.", status_code=422)
        access, export = right.get("access"), bool(right.get("export", False))
        approve = bool(right.get("approve", current[area]["approve"]))
        preview = bool(right.get("preview", current[area]["preview"]))
        if access == "none":
            approve = preview = False
        if access not in ACCESS:
            raise AppError("CC_BAD_RIGHTS", f"Unknown access: {access}.", status_code=422)
        if area == AREA and access == "act":
            raise AppError("CC_BAD_RIGHTS", _ADMIN_ONLY, status_code=422)
        if access == "none" and export:
            raise AppError(
                "CC_BAD_RIGHTS",
                "A role cannot download from an area it does not open.",
                status_code=422,
            )
        new = {"access": access, "export": export, "approve": approve, "preview": preview}
        if current[area] != new:
            wanted[area] = new
    new_sees = None
    if sees is not None:
        unknown = set(sees) - set(KINDS)
        if unknown:
            raise AppError("CC_BAD_RIGHTS", f"Unknown kind: {sorted(unknown)[0]}.", status_code=422)
        if sorted(set(sees)) != _sees(role):
            new_sees = sorted(set(sees))
    new_limits: dict[str, decimal.Decimal | None] = {}
    held = (await _limits(session, key)).get(key, {})
    for area, value in (limits or {}).items():
        if area not in AREAS:
            raise AppError("CC_BAD_RIGHTS", f"Unknown area: {area}.", status_code=422)
        text = "" if value is None else str(value).strip().replace(",", "")
        try:
            ceiling = None if text == "" else decimal.Decimal(text)
        except decimal.InvalidOperation:
            raise AppError(
                "CC_BAD_RIGHTS", "An approval limit is an amount in USD.", status_code=422
            ) from None
        if ceiling is not None and (not ceiling.is_finite() or ceiling < 0):
            raise AppError(
                "CC_BAD_RIGHTS", "An approval limit is an amount in USD.", status_code=422
            )
        ceiling = None if ceiling is None else ceiling.quantize(decimal.Decimal("0.01"))
        before_text = held.get(area, "missing")
        after_text = None if ceiling is None else str(ceiling)
        if area not in held or before_text != after_text:
            new_limits[area] = ceiling
    if not wanted and new_sees is None and not new_limits:
        return {"changed": False}

    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    for area, right in wanted.items():
        row = await session.get(StaffRoleArea, (key, area))
        if row is None:
            row = StaffRoleArea(role_key=key, area=area)
            session.add(row)
        row.access, row.can_export = right["access"], right["export"]
        row.can_approve, row.can_preview = right["approve"], right["preview"]
        before[area], after[area] = current[area], right
    for area, ceiling in new_limits.items():
        limit = await session.get(ApprovalLimit, (key, area))
        if limit is None:
            limit = ApprovalLimit(role_key=key, area=area)
            session.add(limit)
        limit.max_usd = ceiling
        limit.updated_at = func.now()
        before[f"limit:{area}"] = held.get(area)
        after[f"limit:{area}"] = None if ceiling is None else str(ceiling)
    if new_sees is not None:
        before["sees"], after["sees"] = _sees(role), new_sees
        for kind, col in _SEES_COLUMN.items():
            setattr(role, col, kind in new_sees)
    role.updated_at = func.now()
    await write_audit(
        session,
        action="staff.role_rights_changed",
        entity_type="staff_role",
        entity_id=key,
        actor_id=staff.user_id,
        before=before,
        after=after,
        ip=ip,
    )
    return {"changed": True}
