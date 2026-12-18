"""Who may open the Control Center, and what each person may see and do in it (DF-18).

Checked against the database on every request, never the token alone:
* the person holds a staff role now (a ``staff_members`` row, or the platform ``admin`` role,
  which is the platform admin);
* their account is open;
* only when ``CC_REQUIRE_MFA`` is on: two-factor sign-in is on AND this session passed it since
  it was last turned on: a session opened before it was turned on does not count, nor one from
  before a reset (the access token's ``mfa_at``, kept across refreshes). Off by default (owner
  2026-12-19: staff sign in with their password and land in the center); an account that has
  two-factor on is still asked for its code at sign-in.

Rights come from ``staff_role_areas``: per area ``none`` / ``view`` / ``act`` and a download
right, the highest any of the person's roles gives. The platform admin's rights are fixed here
in code, whatever its rows say: it manages the others, so no edit can lock every admin out.
Personal, bank and document data are shown unmasked only to a role that ``sees`` that kind;
everything leaving the server goes through ``Staff.show``, on screen, in search and in
downloads alike (AC-08).
"""

from __future__ import annotations

import decimal
import uuid
from dataclasses import dataclass, field
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import SessionDep, current_principal
from app.core.config import get_settings
from app.core.errors import AppError
from app.models import ApprovalLimit, StaffMember, StaffRole, StaffRoleArea, UserMfa, UserRole
from app.models.base import AppRole
from app.models.identity import User
from app.services import account_service

AREAS: tuple[str, ...] = (
    "overview",
    "reports",
    "parties",
    "properties",
    "finance",
    "after_sales",
    "compliance",
    "support",
    "audit",
    "staff",
    # the records sections (client letter 2026-12-15)
    "costs",  # expenses and service providers' fees
    "tech",  # technical assets, subscriptions and renewals
    "rights",  # ownership, rights and their documents
)
ACCESS = ("none", "view", "act")
PLATFORM_ADMIN = "platform_admin"

# kinds of data a value can be; a role that does not see a kind gets it masked
PERSONAL = "personal"  # name, email, phone, address, date of birth
BANK = "bank"  # IBAN, account number, card, wallet address
DOCUMENTS = "documents"  # identity documents and their numbers
KINDS = (PERSONAL, BANK, DOCUMENTS)


@dataclass(frozen=True)
class Staff:
    user_id: uuid.UUID
    email: str
    roles: tuple[str, ...]
    areas: dict[str, str] = field(default_factory=dict)
    exports: frozenset[str] = frozenset()
    sees: frozenset[str] = frozenset()
    # areas whose records this person approves, and up to what total in USD (None: no ceiling)
    approves: dict[str, decimal.Decimal | None] = field(default_factory=dict)
    # areas whose attached files this person may open on screen
    previews: frozenset[str] = frozenset()
    # what a download was allowed by in this request: the areas it was downloaded from, and
    # "view:<area>" for each area it had to open (a file made in the background is handed over
    # only while all of these still hold)
    downloaded_from: list[str] = field(default_factory=list, compare=False)

    def access(self, area: str) -> str:
        return self.areas.get(area, "none")

    def can_view(self, area: str) -> bool:
        return self.access(area) != "none"

    def can_act(self, area: str) -> bool:
        return self.access(area) == "act"

    def can_export(self, area: str) -> bool:
        return area in self.exports and self.can_view(area)

    def can_approve(self, area: str, amount_usd: decimal.Decimal | None = None) -> bool:
        if area not in self.approves or not self.can_view(area):
            return False
        ceiling = self.approves[area]
        return ceiling is None or amount_usd is None or amount_usd <= ceiling

    def can_preview(self, area: str) -> bool:
        return area in self.previews and self.can_view(area)

    def require_approve(self, area: str, amount_usd: decimal.Decimal | None = None) -> None:
        if not self.can_approve(area):
            raise AppError(
                "CC_FORBIDDEN",
                "Your role does not approve in this part of the Control Center.",
                status_code=403,
                details={"area": area, "needs": "approve"},
            )
        if not self.can_approve(area, amount_usd):
            raise AppError(
                "CC_APPROVAL_LIMIT",
                f"This total is above what your role approves (up to {self.approves[area]:,} USD).",
                status_code=403,
                details={"area": area, "limit": str(self.approves[area])},
            )

    def require_preview(self, area: str) -> None:
        if not self.can_preview(area):
            raise AppError(
                "CC_FORBIDDEN",
                "Your role does not open the files of this part of the Control Center.",
                status_code=403,
                details={"area": area, "needs": "preview"},
            )

    def require(self, area: str, *, act: bool = False) -> None:
        if not (self.can_act(area) if act else self.can_view(area)):
            raise AppError(
                "CC_FORBIDDEN",
                "Your role does not open this part of the Control Center.",
                status_code=403,
                details={"area": area, "needs": "act" if act else "view"},
            )
        self.downloaded_from.append(f"view:{area}")

    def require_export(self, area: str) -> None:
        """A refused download is logged too (AC: every download attempt leaves a trace)."""
        if not self.can_export(area):
            err = AppError(
                "CC_FORBIDDEN",
                "Your role does not download from this part of the Control Center.",
                status_code=403,
                details={"area": area, "needs": "export"},
            )
            err.audit = {
                "action": "cc.export_refused",
                "entity_type": "cc_area",
                "entity_id": area,
                "actor_id": self.user_id,
                "after": {"area": area, "roles": list(self.roles)},
            }
            raise err
        self.downloaded_from.append(area)

    def require_export_any(self, *areas: str) -> None:
        """A download that is the report of several areas (roles matrix): the download right on
        any of them; refused (and logged) as the first one's otherwise. A file made in the
        background is then handed over while the person still downloads from any of them."""
        if any(self.can_export(a) for a in areas):
            self.downloaded_from.append("|".join(areas))
            return
        self.require_export(areas[0])

    def show(self, value: Any, kind: str | None, form: str = "text") -> Any:
        """The value as this person may see it: as is, or masked when their roles do not see
        its kind."""
        if kind is None or kind in self.sees:
            return value
        return mask(value, kind, form)


async def staff_roles_of(session: AsyncSession, user_id: uuid.UUID) -> tuple[str, ...]:
    """The person's staff roles, platform admin first."""
    granted = (
        await session.scalars(select(StaffMember.role_key).where(StaffMember.user_id == user_id))
    ).all()
    is_admin = await session.scalar(
        select(UserRole.id).where(UserRole.user_id == user_id, UserRole.role == AppRole.admin)
    )
    return ((PLATFORM_ADMIN,) if is_admin else ()) + tuple(sorted(set(granted)))


async def rights_for(
    session: AsyncSession, roles: tuple[str, ...]
) -> tuple[dict[str, str], frozenset[str], frozenset[str]]:
    """(area -> access, areas with download, kinds seen unmasked): the most any role gives."""
    if PLATFORM_ADMIN in roles:
        return {a: "act" for a in AREAS}, frozenset(AREAS), frozenset(KINDS)
    areas = {a: "none" for a in AREAS}
    exports: set[str] = set()
    sees: set[str] = set()
    if not roles:
        return areas, frozenset(), frozenset()
    for area, access, can_export in (
        await session.execute(
            select(StaffRoleArea.area, StaffRoleArea.access, StaffRoleArea.can_export).where(
                StaffRoleArea.role_key.in_(roles)
            )
        )
    ).all():
        if area not in areas:
            continue
        if ACCESS.index(access) > ACCESS.index(areas[area]):
            areas[area] = access
        if can_export and access != "none":
            exports.add(area)
    for personal, bank, docs in (
        await session.execute(
            select(StaffRole.sees_personal, StaffRole.sees_bank, StaffRole.sees_documents).where(
                StaffRole.key.in_(roles)
            )
        )
    ).all():
        sees.update(k for k, on in zip(KINDS, (personal, bank, docs), strict=True) if on)
    return areas, frozenset(exports), frozenset(sees)


async def extra_rights(
    session: AsyncSession, roles: tuple[str, ...], areas: dict[str, str]
) -> tuple[dict[str, decimal.Decimal | None], frozenset[str]]:
    """(area -> approval ceiling in USD, areas whose files open on screen): the most any role
    gives. A role approves in an area it views; its ceiling is its ``approval_limits`` row (no
    row or an empty limit: none). The platform admin approves and opens everything."""
    if PLATFORM_ADMIN in roles:
        return {a: None for a in AREAS}, frozenset(AREAS)
    if not roles:
        return {}, frozenset()
    approves: dict[str, decimal.Decimal | None] = {}
    previews: set[str] = set()
    rows = (
        await session.execute(
            select(
                StaffRoleArea.role_key,
                StaffRoleArea.area,
                StaffRoleArea.access,
                StaffRoleArea.can_approve,
                StaffRoleArea.can_preview,
            ).where(StaffRoleArea.role_key.in_(roles))
        )
    ).all()
    limits = {
        (r.role_key, r.area): r.max_usd
        for r in await session.scalars(
            select(ApprovalLimit).where(ApprovalLimit.role_key.in_(roles))
        )
    }
    for role, area, access, can_approve, can_preview in rows:
        if area not in areas or access == "none":
            continue
        if can_preview:
            previews.add(area)
        if can_approve:
            ceiling = limits.get((role, area))
            if area in approves:
                held = approves[area]
                approves[area] = None if held is None or ceiling is None else max(held, ceiling)
            else:
                approves[area] = ceiling
    return approves, frozenset(previews)


async def _require_mfa(session: AsyncSession, user_id: uuid.UUID, mfa_at: int | None) -> None:
    """Two-factor on, and this session passed it since it was last turned on."""
    enabled_at = await session.scalar(
        select(UserMfa.enabled_at).where(
            UserMfa.user_id == user_id, UserMfa.secret_enc.is_not(None)
        )
    )
    if enabled_at is None:
        raise AppError(
            "CC_MFA_REQUIRED",
            "Turn on two-factor sign-in in your account settings to open the Control Center.",
            status_code=403,
        )
    if mfa_at is None or mfa_at < int(enabled_at.timestamp() * 1000):
        raise AppError(
            "CC_MFA_SESSION",
            "Sign out and sign in again with your two-factor code to open the Control Center.",
            status_code=403,
        )


async def load_staff(session: AsyncSession, user_id: uuid.UUID, *, mfa_at: int | None) -> Staff:
    roles = await staff_roles_of(session, user_id)
    if not roles:
        raise AppError(
            "CC_FORBIDDEN", "The Control Center is open to platform staff only.", status_code=403
        )
    await account_service.ensure_open_id(session, user_id)
    if get_settings().cc_require_mfa:
        await _require_mfa(session, user_id, mfa_at)
    email = await session.scalar(select(User.email).where(User.id == user_id)) or ""
    areas, exports, sees = await rights_for(session, roles)
    approves, previews = await extra_rights(session, roles, areas)
    return Staff(
        user_id=user_id,
        email=email,
        roles=roles,
        areas=areas,
        exports=exports,
        sees=sees,
        approves=approves,
        previews=previews,
    )


# The ASGI scope key a background download (``export_jobs``) runs a list's download route
# under: the job's ``Staff``, built from the asker's rights when the job runs. A scope is made
# by the server, never by a request, so no caller can set it.
JOB_STAFF = "capimax.cc_job_staff"


async def staff_for_job(session: AsyncSession, user_id: uuid.UUID) -> Staff:
    """The asker's rights now (they may have changed since asking); the two-factor check was
    made when the job was asked for."""
    roles = await staff_roles_of(session, user_id)
    if not roles:
        raise AppError(
            "CC_FORBIDDEN", "The Control Center is open to platform staff only.", status_code=403
        )
    await account_service.ensure_open_id(session, user_id)
    email = await session.scalar(select(User.email).where(User.id == user_id)) or ""
    areas, exports, sees = await rights_for(session, roles)
    approves, previews = await extra_rights(session, roles, areas)
    return Staff(
        user_id=user_id,
        email=email,
        roles=roles,
        areas=areas,
        exports=exports,
        sees=sees,
        approves=approves,
        previews=previews,
    )


async def control_staff(request: Request, session: SessionDep) -> Staff:
    job = request.scope.get(JOB_STAFF)
    if isinstance(job, Staff):
        return job
    principal = await current_principal(request)
    return await load_staff(session, principal.user_id, mfa_at=principal.mfa_at)


StaffDep = Annotated[Staff, Depends(control_staff)]


def mask(value: Any, kind: str | None, form: str = "text") -> Any:
    """Hide a personal, bank or document value, keeping just enough to recognise it."""
    if value is None or kind is None:
        return value
    text = str(value).strip()
    if not text:
        return text
    if kind in (BANK, DOCUMENTS):
        # at most 4 characters, and never more than half of a short value
        bare = "".join(text.split())
        keep = min(4, len(bare) // 2)
        return "••••" + (bare[-keep:] if keep else "")
    if "@" in text:
        name, _, domain = text.partition("@")
        return f"{name[:1]}•••@{domain}"
    if form == "phone":
        return "•••" + text[-3:] if len(text) > 3 else "•••"
    parts = [p for p in text.split() if p]
    return " ".join(p[:1] + "•••" for p in parts) or "•••"
