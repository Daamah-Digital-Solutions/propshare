"""Authentication & identity service (Phase 1).

Owns: registration + provisioning, password & OAuth login, refresh-token
rotation, role switching (Scenario B), role-grant requests, and email
verify/reset. Routes call these; all DB writes happen here.

Cross-cutting rules honoured:
- Passwords never stored in plaintext (Argon2 via core.security).
- Refresh/email tokens stored only as SHA-256 hashes; raw values leave the
  server once (refresh in an httpOnly cookie; email token in a link).
- Active role must always be within the user's authorized role set.
"""

from __future__ import annotations

import datetime as dt
import logging
import secrets
import string
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import APPROVAL_ROLES, SELF_SERVE_ROLES, get_settings
from app.core.countries import country_code
from app.core.errors import AppError
from app.core.security import (
    create_access_token,
    hash_password,
    hash_token,
    new_opaque_token,
    verify_password,
)
from app.models import KycVerification, Profile, UserRole, Wallet
from app.models.base import AppRole
from app.models.identity import EmailToken, OAuthIdentity, RefreshToken, RoleGrantRequest, User
from app.services import account_service, broker_service
from app.services.integrations import email as email_provider
from app.services.integrations import storage

logger = logging.getLogger("capimax.auth")

_ROLE_LABELS = {
    "broker": "Broker",
    "liquidity_provider": "Liquidity Provider",
    "owner": "Property Owner",
    "investor": "Investor",
}
_ROLE_DASHBOARD = {
    "broker": "/broker-dashboard",
    "liquidity_provider": "/liquidity-dashboard",
    "owner": "/owner-dashboard",
}


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


# --------------------------------------------------------------------------- #
# Lookups
# --------------------------------------------------------------------------- #
async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    res = await session.execute(select(User).where(func.lower(User.email) == email.lower()))
    return res.scalar_one_or_none()


async def get_user(session: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await session.get(User, user_id)


async def get_roles(session: AsyncSession, user_id: uuid.UUID) -> list[str]:
    res = await session.execute(select(UserRole.role).where(UserRole.user_id == user_id))
    return sorted(str(r) for r in res.scalars().all())


async def has_role(session: AsyncSession, user_id: uuid.UUID, role: str) -> bool:
    res = await session.execute(
        select(UserRole.id).where(UserRole.user_id == user_id, UserRole.role == AppRole(role))
    )
    return res.first() is not None


# --------------------------------------------------------------------------- #
# Registration & provisioning
# --------------------------------------------------------------------------- #
async def register(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    full_name: str | None,
    phone: str | None,
    referral_code: str | None = None,
    country_of_residence: str | None = None,
) -> User:
    if await get_user_by_email(session, email):
        raise AppError(
            "EMAIL_EXISTS", "An account with this email already exists.", status_code=409
        )

    # validated before anything is written: a bad code fails the sign-up cleanly
    residence = country_code(country_of_residence) if country_of_residence else None

    user = User(
        email=email,
        password_hash=hash_password(password),
        full_name=full_name,
        phone=phone,
        active_role=AppRole.investor,  # default role for a new account
        signup_source="email",
        country_of_residence=residence,
        residence_asked_at=_utcnow() if residence else None,
    )
    session.add(user)
    await session.flush()  # assign user.id

    # Referral attribution (signup-only). A broker code creates the first-class,
    # commission-bearing broker_referrals link (Phase 11) AND sets referred_by to the
    # broker; anything else falls back to raw user→user attribution that earns no
    # commission. A client who signs up without a broker code can never be linked later.
    await _attribute_signup(session, user, referral_code)

    await _provision_new_user(session, user)
    session.add(UserRole(user_id=user.id, role=AppRole.investor))

    await issue_email_token(session, user, kind="verify")
    return user


async def _attribute_signup(session: AsyncSession, user: User, referral_code: str | None) -> None:
    """Referral attribution for a NEW account — register and OAuth sign-up alike. A broker
    code creates the first-class, commission-bearing broker_referrals link (Phase 11) AND sets
    referred_by to the broker, and the broker's pending invitation for this address (if any)
    becomes 'joined'; anything else falls back to raw user→user attribution that earns no
    commission. A client who signs up without a broker code can never be linked later."""
    broker_id = await broker_service.resolve_signup_referral(
        session, new_user_id=user.id, referral_code=referral_code
    )
    user.referred_by = (
        broker_id if broker_id is not None else await _resolve_referral(session, referral_code)
    )
    if broker_id is not None:
        from app.services import broker_lead_service  # lazy: it imports broker_service

        await broker_lead_service.mark_joined(session, broker_id=broker_id, client=user)


async def _provision_new_user(session: AsyncSession, user: User) -> None:
    """Create the profile/wallet/kyc rows (replaces the old handle_new_user trigger)."""
    session.add(Profile(id=user.id, email=user.email, full_name=user.full_name, phone=user.phone))
    session.add(Wallet(user_id=user.id))
    session.add(KycVerification(user_id=user.id, status="pending"))


def residence_prompt(user: User) -> bool:
    """True while an account has no country of residence and was never asked for one: the
    site then asks once, after sign-in."""
    return user.country_of_residence is None and user.residence_asked_at is None


async def set_residence(session: AsyncSession, *, user: User, country: str | None) -> None:
    """The holder's answer to the country question. A country is stored as its ISO code; no
    country means the question was put aside. Either way it is not asked again, and the
    holder can still give or change it from the profile page."""
    from app.core.audit import write_audit

    code = country_code(country) if country else None
    before = user.country_of_residence
    if code is not None:
        user.country_of_residence = code
    if user.residence_asked_at is None:
        user.residence_asked_at = _utcnow()
    if code is not None and code != before:
        await write_audit(
            session,
            action="user.residence_set",
            entity_type="user",
            entity_id=str(user.id),
            actor_id=user.id,
            before={"country_of_residence": before},
            after={"country_of_residence": code},
        )


async def _resolve_referral(session: AsyncSession, referral_code: str | None) -> uuid.UUID | None:
    """Phase 1 captures attribution only; broker validation + commissions are Phase 11."""
    if not referral_code:
        return None
    try:
        ref_id = uuid.UUID(referral_code)
    except ValueError:
        return None
    referrer = await session.get(User, ref_id)
    return referrer.id if referrer else None


# --------------------------------------------------------------------------- #
# Password login
# --------------------------------------------------------------------------- #
async def authenticate(session: AsyncSession, *, email: str, password: str) -> User:
    user = await get_user_by_email(session, email)
    if user is None or not user.password_hash or not verify_password(password, user.password_hash):
        raise AppError("INVALID_CREDENTIALS", "Incorrect email or password.", status_code=401)
    # said only to someone who knows the password: a closed account does not open
    account_service.ensure_open(user)
    return user


# --------------------------------------------------------------------------- #
# Tokens (access + refresh rotation)
# --------------------------------------------------------------------------- #
async def issue_tokens(
    session: AsyncSession,
    user: User,
    *,
    user_agent: str | None = None,
    ip: str | None = None,
    mfa_at: dt.datetime | None = None,
) -> tuple[str, str, dt.datetime]:
    """Return (access_token, raw_refresh_token, refresh_expires_at). Never for a closed
    account, whichever way the sign-in came (password, refresh, provider, second factor).
    ``mfa_at``: when this session passed the second step; the refresh token keeps it, so a
    refreshed session still counts as passed and an older one never does."""
    account_service.ensure_open(user)
    settings = get_settings()
    roles = await get_roles(session, user.id)
    active = str(user.active_role) if user.active_role is not None else None

    access = create_access_token(
        user_id=str(user.id), roles=roles, active_role=active, mfa_at=mfa_at
    )

    raw_refresh = new_opaque_token()
    expires_at = _utcnow() + dt.timedelta(seconds=settings.refresh_token_ttl_seconds)
    session.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_token(raw_refresh),
            expires_at=expires_at,
            user_agent=user_agent,
            ip=ip,
            mfa_at=mfa_at,
        )
    )
    return access, raw_refresh, expires_at


async def rotate_refresh(
    session: AsyncSession,
    *,
    raw_refresh: str,
    user_agent: str | None = None,
    ip: str | None = None,
) -> tuple[User, str, str, dt.datetime]:
    """Validate a refresh token, revoke it, and issue a fresh pair (rotation).

    Returns (user, access_token, new_raw_refresh, refresh_expires_at).
    """
    row = await _load_active_refresh(session, raw_refresh)
    row.revoked_at = _utcnow()  # one-time use — rotate
    user = await session.get(User, row.user_id)
    if user is None:
        raise AppError("TOKEN_INVALID", "Invalid refresh token", status_code=401)
    access, new_refresh, exp = await issue_tokens(
        session, user, user_agent=user_agent, ip=ip, mfa_at=row.mfa_at
    )
    return user, access, new_refresh, exp


async def revoke_refresh(session: AsyncSession, *, raw_refresh: str) -> None:
    res = await session.execute(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw_refresh))
    )
    row = res.scalar_one_or_none()
    if row and row.revoked_at is None:
        row.revoked_at = _utcnow()


async def revoke_all_refresh(session: AsyncSession, *, user_id: uuid.UUID) -> None:
    """Revoke every active session for a user (used on role revoke / password reset)."""
    res = await session.execute(
        select(RefreshToken).where(
            RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)
        )
    )
    for row in res.scalars().all():
        row.revoked_at = _utcnow()


async def _load_active_refresh(session: AsyncSession, raw_refresh: str) -> RefreshToken:
    res = await session.execute(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw_refresh))
    )
    row = res.scalar_one_or_none()
    if row is None or row.revoked_at is not None or row.expires_at <= _utcnow():
        raise AppError("TOKEN_INVALID", "Invalid or expired refresh token", status_code=401)
    return row


# --------------------------------------------------------------------------- #
# Roles (Scenario B): switch active role + request new role
# --------------------------------------------------------------------------- #
async def switch_active_role(session: AsyncSession, *, user: User, role: str) -> None:
    """Set the user's active role. Rejects any role not in the authorized set —
    server-enforced, regardless of what the client claims."""
    if not await has_role(session, user.id, role):
        raise AppError(
            "ROLE_NOT_AUTHORIZED",
            "You are not authorized for that role.",
            status_code=403,
        )
    user.active_role = AppRole(role)


async def request_role(session: AsyncSession, *, user: User, role: str) -> dict[str, str]:
    """Acquire a NEW role (D12):
    - self-serve (investor/owner) -> granted immediately.
    - approval (broker/liquidity_provider/admin) -> queued for an admin.
    `admin` is never self-serve and is granted only by an existing admin
    (admin requests are queued here but the seed admin is the first one).
    """
    if role not in SELF_SERVE_ROLES and role not in APPROVAL_ROLES:
        raise AppError("INVALID_ROLE", f"Unknown role {role!r}", status_code=422)

    if await has_role(session, user.id, role):
        return {"status": "granted", "role": role}

    if role in SELF_SERVE_ROLES:
        session.add(UserRole(user_id=user.id, role=AppRole(role)))
        if user.active_role is None:
            user.active_role = AppRole(role)
        return {"status": "granted", "role": role}

    # approval path — create a pending request (dedupe an existing pending one)
    existing = await session.execute(
        select(RoleGrantRequest).where(
            RoleGrantRequest.user_id == user.id,
            RoleGrantRequest.role == AppRole(role),
            RoleGrantRequest.status == "pending",
        )
    )
    if existing.scalar_one_or_none() is None:
        req = RoleGrantRequest(user_id=user.id, role=AppRole(role))
        session.add(req)
        await session.flush()  # the request's id goes in the admin link
        await _notify_staff_of_application(session, user=user, req=req, resubmission=False)
    return {"status": "pending_approval", "role": role}


# Roles that go through a join-form application (fields + documents) before admin approval.
APPLICATION_ROLES = {"broker", "liquidity_provider"}


async def pending_role_names(session: AsyncSession, user_id: uuid.UUID) -> list[str]:
    """Roles the user has a still-pending approval request for (drives 'preview' access)."""
    res = await session.execute(
        select(RoleGrantRequest.role).where(
            RoleGrantRequest.user_id == user_id, RoleGrantRequest.status == "pending"
        )
    )
    return sorted(str(r) for r in res.scalars().all())


async def submit_role_application(
    session: AsyncSession,
    *,
    user: User,
    role: str,
    fields: dict,
    files: list[tuple[str, bytes, str | None]],
) -> RoleGrantRequest:
    """Submit (or resubmit) a Broker / Liquidity-Provider join application — the applicant's
    form fields + uploaded documents — attaching them to a pending approval request the admin
    reviews. Documents are saved to object storage; only their refs live on the request."""
    from app.services.document_service import _safe_filename, content_type_for  # lazy: no cycle

    if role not in APPLICATION_ROLES:
        raise AppError(
            "INVALID_ROLE", "This role does not require an application.", status_code=422
        )
    if await has_role(session, user.id, role):
        raise AppError("ALREADY_HAS_ROLE", "You already hold this role.", status_code=409)

    req = (
        await session.execute(
            select(RoleGrantRequest).where(
                RoleGrantRequest.user_id == user.id,
                RoleGrantRequest.role == AppRole(role),
                RoleGrantRequest.status == "pending",
            )
        )
    ).scalar_one_or_none()
    if req is None:
        req = RoleGrantRequest(user_id=user.id, role=AppRole(role))
        session.add(req)
        await session.flush()  # need req.id to key the document storage paths

    # Carry previously-uploaded documents forward on a resubmit; a new upload sharing the same
    # label (the "<Label> - filename" prefix the SPA sends) replaces that slot. So editing just the
    # text fields and resubmitting keeps the documents — the user needn't re-upload everything.
    prev = req.application if isinstance(req.application, dict) else {}
    existing = prev.get("documents", []) or []
    by_label: dict[str, dict] = {_doc_label_key(str(d.get("label", ""))): d for d in existing}
    for filename, data, content_type in files:
        safe = _safe_filename(filename)
        ct = content_type or content_type_for(safe)
        key = f"role-requests/{req.id}/{uuid.uuid4().hex}-{safe}"
        storage.save(key, data, ct)
        by_label[_doc_label_key(filename)] = {
            "label": filename,
            "key": key,
            "filename": safe,
            "content_type": ct,
        }

    resubmission = bool(prev.get("submitted"))
    req.application = {"fields": fields, "documents": list(by_label.values()), "submitted": True}
    await _notify_staff_of_application(session, user=user, req=req, resubmission=resubmission)
    return req


async def _notify_staff_of_application(
    session: AsyncSession, *, user: User, req: RoleGrantRequest, resubmission: bool
) -> None:
    """Tell the team a role request is waiting (client, 2026-10-20): every admin gets an
    in-app notice and an email, and the support inbox an email, each with the link to the
    request in the admin panel. Before this an application sat in Role Applications until
    someone happened to open the page. Best-effort: a mail hiccup never loses the request."""
    from app.models import EmailOutbox
    from app.services import notification_service

    role = req.role.value if isinstance(req.role, AppRole) else str(req.role)
    label = _ROLE_LABELS.get(role, role.replace("_", " ").title())
    what = "resubmitted" if resubmission else "submitted"
    who = (user.full_name or "").strip() or user.email
    docs = len((req.application or {}).get("documents") or [])
    link = get_settings().admin_url(f"/admin/role-grant-request/details/{req.id}")
    subject = f"[Role application] {label} — {what} by {who}"
    body = (
        f"{who} <{user.email}> {what} an application for the {label} role"
        + (f", with {docs} document(s)" if docs else "")
        + ".\n\nReview it and approve or reject it in the admin panel (Role Applications):\n"
        + link
    )
    try:
        admins = (
            (
                await session.execute(
                    select(User.id, User.email)
                    .join(UserRole, UserRole.user_id == User.id)
                    .where(UserRole.role == AppRole.admin, User.closed_at.is_(None))
                )
            )
            .tuples()
            .all()
        )
        for admin_id, _email in admins:
            await notification_service.notify(
                session,
                user_id=admin_id,
                type="role_review",
                title=f"{label} application waiting for review",
                message=(
                    f"{who} {what} an application for the {label} role. Review it in the admin "
                    "panel under Role Applications."
                ),
                email_category="role_review",
                force_email=True,
                email_subject=subject,
                email_body=body,
            )
        inbox = (get_settings().support_inbox_email or "").strip()
        if inbox and inbox.lower() not in {(e or "").lower() for _i, e in admins}:
            session.add(
                EmailOutbox(
                    user_id=None,
                    to_email=inbox,
                    subject=subject,
                    body=body,
                    category="role_review",
                    status="pending",
                )
            )
    except Exception:  # noqa: BLE001 — best-effort, never block the application
        logger.exception("role application notice to staff failed (request=%s)", req.id)


def _doc_label_key(name: str) -> str:
    """The document's slot label — the part before the first ' - ' the SPA prefixes onto the
    uploaded filename (spec labels like 'Government ID' never contain ' - ')."""
    return name.split(" - ", 1)[0].strip()


async def get_pending_application(
    session: AsyncSession, *, user_id: uuid.UUID, role: str
) -> RoleGrantRequest | None:
    """The caller's still-pending application for ``role`` (fields + document refs), so the SPA can
    pre-fill the edit form. None when there is no pending request."""
    if role not in APPLICATION_ROLES:
        return None
    return (
        await session.execute(
            select(RoleGrantRequest).where(
                RoleGrantRequest.user_id == user_id,
                RoleGrantRequest.role == AppRole(role),
                RoleGrantRequest.status == "pending",
            )
        )
    ).scalar_one_or_none()


# --------------------------------------------------------------------------- #
# Email verification & password reset
# --------------------------------------------------------------------------- #
async def issue_email_token(session: AsyncSession, user: User, *, kind: str) -> str:
    settings = get_settings()
    ttl = (
        settings.email_verify_ttl_seconds
        if kind == "verify"
        else settings.password_reset_ttl_seconds
    )
    raw = new_opaque_token()
    session.add(
        EmailToken(
            user_id=user.id,
            kind=kind,
            token_hash=hash_token(raw),
            expires_at=_utcnow() + dt.timedelta(seconds=ttl),
        )
    )
    path = "/verify-email" if kind == "verify" else "/reset-password"
    link = email_provider.build_link(path, raw)
    if kind == "verify":
        subject = "Verify your Capimax PropShare email"
        intro = (
            "Welcome to Capimax PropShare! Please confirm your email address to activate your "
            "account and start exploring fractional property ownership."
        )
        cta_label = "Verify email address"
        expiry = "24 hours"
        footnote = (
            "If you didn't create a Capimax PropShare account, you can safely ignore this email."
        )
    else:
        subject = "Reset your Capimax PropShare password"
        intro = "We received a request to reset the password for your Capimax PropShare account."
        cta_label = "Reset password"
        expiry = "1 hour"
        footnote = (
            "If you didn't request a password reset, you can safely ignore this email — "
            "your password won't change."
        )
    text = f"{intro}\n\n{cta_label}: {link}\n\nThis secure link expires in {expiry}.\n\n{footnote}"
    html = email_provider.render_email_html(
        title=subject,
        paragraphs=[intro, f"This secure link expires in {expiry}."],
        cta_label=cta_label,
        cta_url=link,
        footnote=footnote,
        preheader=intro,
    )
    await email_provider.send_email(to=user.email, subject=subject, text=text, html=html)
    return raw


RESEND_VERIFY_MAX_PER_HOUR = 3


async def resend_verification(session: AsyncSession, *, user_id: uuid.UUID) -> None:
    """Send a fresh verification link. Refused when the address is already verified and
    capped per hour (each send creates an email_tokens row, so the cap is counted there)."""
    user = await session.get(User, user_id)
    if user is None:
        raise AppError("NOT_FOUND", "User not found", status_code=404)
    if user.email_verified:
        raise AppError(
            "ALREADY_VERIFIED", "This email address is already verified.", status_code=409
        )
    since = _utcnow() - dt.timedelta(hours=1)
    recent = await session.scalar(
        select(func.count())
        .select_from(EmailToken)
        .where(
            EmailToken.user_id == user.id,
            EmailToken.kind == "verify",
            EmailToken.created_at >= since,
        )
    )
    if int(recent or 0) >= RESEND_VERIFY_MAX_PER_HOUR:
        raise AppError(
            "TOO_MANY_REQUESTS",
            "A verification email was sent recently. Please check your inbox and spam folder, "
            "or try again in an hour.",
            status_code=429,
        )
    await issue_email_token(session, user, kind="verify")


async def _consume_email_token(
    session: AsyncSession, *, raw: str, kind: str, only_for: uuid.UUID | None = None
) -> User:
    """Use a link's token once. ``only_for``: the account that must be the one using it; a
    link opened from another account is refused and stays usable."""
    res = await session.execute(
        select(EmailToken).where(EmailToken.token_hash == hash_token(raw), EmailToken.kind == kind)
    )
    row = res.scalar_one_or_none()
    if row is None or row.used_at is not None or row.expires_at <= _utcnow():
        raise AppError("TOKEN_INVALID", "Invalid or expired token", status_code=400)
    if only_for is not None and row.user_id != only_for:
        raise AppError(
            "NOT_YOUR_LINK",
            "This link confirms the email address of another account. Sign in to that "
            "account, then open the link again.",
            status_code=403,
        )
    row.used_at = _utcnow()
    user = await session.get(User, row.user_id)
    if user is None:
        raise AppError("TOKEN_INVALID", "Invalid token", status_code=400)
    return user


async def verify_email(session: AsyncSession, *, raw: str, user_id: uuid.UUID) -> None:
    """Confirm the signed-in account's email address with the link it was sent. The link
    works from inside the account only: a person who receives one for an account they did
    not open cannot confirm that account by following it, so a confirmed address always
    means the one who holds the account also holds the mailbox."""
    user = await _consume_email_token(session, raw=raw, kind="verify", only_for=user_id)
    await _address_confirmed(session, user)


async def _address_confirmed(session: AsyncSession, user: User) -> None:
    """The account's holder has shown the mailbox is theirs: what was sent to this address
    (a family allocation, a gift, a beneficiary's share) is this account's from now on."""
    if user.email_verified:
        return
    user.email_verified = True
    await session.flush()
    await account_service.release_after_confirmation(session, user.id)


async def start_password_reset(session: AsyncSession, *, email: str) -> None:
    """Always succeeds from the caller's view (no account enumeration)."""
    user = await get_user_by_email(session, email)
    if user is not None:
        await issue_email_token(session, user, kind="reset")


async def reset_password(session: AsyncSession, *, raw: str, new_password: str) -> None:
    user = await _consume_email_token(session, raw=raw, kind="reset")
    user.password_hash = hash_password(new_password)
    user.must_change_password = False  # they just chose their own password
    await revoke_all_refresh(session, user_id=user.id)  # force re-login everywhere
    # the link reached their mailbox and the only password is now theirs: the address is
    # confirmed (this is how a person takes back an account opened with their address)
    await _address_confirmed(session, user)


async def change_password(
    session: AsyncSession, *, user: User, current_password: str, new_password: str
) -> None:
    """Authenticated password change — requires the current password."""
    if not user.password_hash or not verify_password(current_password, user.password_hash):
        raise AppError("INVALID_CREDENTIALS", "Current password is incorrect.", status_code=400)
    user.password_hash = hash_password(new_password)
    user.must_change_password = False


# --------------------------------------------------------------------------- #
# Staff-provisioned panel accounts (one-time password, forced change)
# --------------------------------------------------------------------------- #
PANEL_PASSWORD_MIN = 12
_SYMBOLS = "!@#$%^&*()-_=+[]{}:,.?"


def generate_password(length: int = 20) -> str:
    """Random password with letters, digits and symbols (cryptographic RNG)."""
    alphabet = string.ascii_letters + string.digits + _SYMBOLS
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        if (
            any(c.islower() for c in pw)
            and any(c.isupper() for c in pw)
            and any(c.isdigit() for c in pw)
            and any(c in _SYMBOLS for c in pw)
        ):
            return pw


def validate_strong_password(password: str) -> None:
    """Rule for the forced first-login change: plain sentences, no codes shown to users."""
    if len(password) < PANEL_PASSWORD_MIN:
        raise AppError(
            "WEAK_PASSWORD",
            f"New password: use at least {PANEL_PASSWORD_MIN} characters.",
            status_code=422,
        )
    if len(password) > 128:
        raise AppError(
            "WEAK_PASSWORD", "New password: use at most 128 characters.", status_code=422
        )
    if not (any(c.isalpha() for c in password) and any(c.isdigit() for c in password)):
        raise AppError(
            "WEAK_PASSWORD",
            "New password: include at least one letter and one digit.",
            status_code=422,
        )


async def force_change_password(
    session: AsyncSession, *, user: User, current_password: str, new_password: str
) -> None:
    """First-login change for a provisioned account: the shared password stops working,
    every other session is revoked, and an audit row (without any secret) is written."""
    from app.core.audit import write_audit

    if not user.password_hash or not verify_password(current_password, user.password_hash):
        raise AppError("INVALID_CREDENTIALS", "Current password is incorrect.", status_code=400)
    validate_strong_password(new_password)
    if verify_password(new_password, user.password_hash):
        raise AppError(
            "WEAK_PASSWORD",
            "New password: choose a password different from the one you were given.",
            status_code=422,
        )
    user.password_hash = hash_password(new_password)
    user.must_change_password = False
    await revoke_all_refresh(session, user_id=user.id)
    await write_audit(
        session,
        action="auth.password_changed_first_login",
        entity_type="user",
        entity_id=str(user.id),
        actor_id=user.id,
    )


async def provision_panel_user(
    session: AsyncSession, *, email: str, role: str, full_name: str | None = None
) -> str:
    """Create (or re-issue) a staff-provisioned panel account and return its ONE-TIME
    password. The password exists only in the return value: it is never logged, audited or
    stored (only its hash is). ``must_change_password`` forces the holder to replace it at
    first login. Refuses to touch an account that holds the ``admin`` role — demoting or
    re-keying a platform admin must be a deliberate, separate action."""
    from app.core.audit import write_audit

    email = email.strip().lower()
    target = AppRole(role)
    if target is AppRole.admin:
        raise AppError("INVALID_ROLE", "Admins are seeded with seed_admin.py.", status_code=422)
    password = generate_password()
    user = await get_user_by_email(session, email)
    created = user is None
    if user is None:
        user = User(
            email=email,
            password_hash=hash_password(password),
            full_name=full_name,
            active_role=AppRole.investor,
            email_verified=True,  # staff-provisioned: the address is known to the operator
            signup_source="staff",
        )
        session.add(user)
        await session.flush()
        await _provision_new_user(session, user)
        session.add(UserRole(user_id=user.id, role=AppRole.investor))
    else:
        if await has_role(session, user.id, "admin"):
            raise AppError(
                "ADMIN_ACCOUNT",
                f"{email} is a platform admin. Refusing to re-key or re-role it; use another "
                "email for the panel account or demote the admin deliberately first.",
                status_code=409,
            )
        user.password_hash = hash_password(password)
        await revoke_all_refresh(session, user_id=user.id)
    if not await has_role(session, user.id, target.value):
        session.add(UserRole(user_id=user.id, role=target))
    user.must_change_password = True
    await session.flush()
    await write_audit(
        session,
        action="auth.panel_user_provisioned",
        entity_type="user",
        entity_id=str(user.id),
        after={"email": email, "role": target.value, "created": created},
    )
    return password


# --------------------------------------------------------------------------- #
# OAuth (Google / Apple)
# --------------------------------------------------------------------------- #
async def oauth_upsert(
    session: AsyncSession,
    *,
    provider: str,
    subject: str,
    email: str,
    full_name: str | None,
    referral_code: str | None = None,
) -> User:
    """Find or create the user for a verified OAuth identity. A NEW account made this way is
    attributed to the broker whose share link brought the visitor, exactly like a password
    sign-up (an existing account is never linked afterwards)."""
    res = await session.execute(
        select(OAuthIdentity).where(
            OAuthIdentity.provider == provider, OAuthIdentity.provider_subject == subject
        )
    )
    identity = res.scalar_one_or_none()
    if identity is not None:
        user = await session.get(User, identity.user_id)
        assert user is not None
        return user

    user = await get_user_by_email(session, email)
    if user is not None and not user.email_verified:
        # The provider proved this address; the account under it never did. Whoever opened
        # it may not be this person, so what they set to get in goes: the password and the
        # open sessions. The address is confirmed from here on.
        user.password_hash = None
        user.must_change_password = False
        await revoke_all_refresh(session, user_id=user.id)
        await _address_confirmed(session, user)
    if user is None:
        user = User(
            email=email,
            full_name=full_name,
            email_verified=True,  # provider already verified the email
            signup_source=provider,
            active_role=AppRole.investor,
        )
        session.add(user)
        await session.flush()
        await _attribute_signup(session, user, referral_code)
        await _provision_new_user(session, user)
        session.add(UserRole(user_id=user.id, role=AppRole.investor))

    session.add(OAuthIdentity(user_id=user.id, provider=provider, provider_subject=subject))
    return user


# --------------------------------------------------------------------------- #
# Admin role management (admin-only; routes enforce the admin gate)
# --------------------------------------------------------------------------- #
async def admin_grant_role(session: AsyncSession, *, target_user_id: uuid.UUID, role: str) -> None:
    if role not in SELF_SERVE_ROLES and role not in APPROVAL_ROLES:
        raise AppError("INVALID_ROLE", f"Unknown role {role!r}", status_code=422)
    user = await session.get(User, target_user_id)
    if user is None:
        raise AppError("NOT_FOUND", "User not found", status_code=404)
    if not await has_role(session, target_user_id, role):
        session.add(UserRole(user_id=target_user_id, role=AppRole(role)))
        if user.active_role is None:
            user.active_role = AppRole(role)


async def admin_revoke_role(session: AsyncSession, *, target_user_id: uuid.UUID, role: str) -> None:
    res = await session.execute(
        select(UserRole).where(UserRole.user_id == target_user_id, UserRole.role == AppRole(role))
    )
    row = res.scalar_one_or_none()
    if row is None:
        return
    await session.delete(row)
    user = await session.get(User, target_user_id)
    if user is not None and user.active_role is not None and str(user.active_role) == role:
        remaining = [r for r in await get_roles(session, target_user_id) if r != role]
        user.active_role = AppRole(remaining[0]) if remaining else None
    # Force re-auth so the revoked role cannot continue within a live token TTL
    # (works with the action-time DB re-check in api/deps.require_active_role_db).
    await revoke_all_refresh(session, user_id=target_user_id)


async def decide_role_request(
    session: AsyncSession, *, request_id: uuid.UUID, approve: bool, actor_id: uuid.UUID
) -> RoleGrantRequest:
    req = await session.get(RoleGrantRequest, request_id)
    if req is None:
        raise AppError("NOT_FOUND", "Role request not found", status_code=404)
    if req.status != "pending":
        raise AppError("ALREADY_DECIDED", "Request already decided", status_code=409)
    req.status = "approved" if approve else "rejected"
    req.decided_by = actor_id
    req.decided_at = _utcnow()
    if approve:
        await admin_grant_role(session, target_user_id=req.user_id, role=str(req.role))
    await _notify_role_decision(session, user_id=req.user_id, role=str(req.role), approved=approve)
    return req


async def _notify_role_decision(
    session: AsyncSession, *, user_id: uuid.UUID, role: str, approved: bool
) -> None:
    """Tell the applicant their role request was decided — an in-app notification AND a
    transactional email (Task 12 / client requirement: 'after admin approval, an approval
    message is sent to the user's email'). Best-effort: a mail/notify hiccup must never roll
    back the role grant itself."""
    from app.services import notification_service

    label = _ROLE_LABELS.get(role, role.replace("_", " ").title())
    site = get_settings().app_base_url.rstrip("/")
    if approved:
        dash = _ROLE_DASHBOARD.get(role)
        link = f"{site}{dash}" if dash else site
        subject = f"Your {label} application is approved"
        body = (
            f"Great news — your application for the {label} role on Capimax PropShare has been "
            f"approved. Your {label} dashboard and tools are now active.\n\n"
            f"Open your dashboard: {link}\n\n"
            "You can switch to this role anytime from the role switcher in the sidebar."
        )
        title = f"{label} access approved"
        message = f"Your {label} application was approved — your {label} tools are now active."
    else:
        subject = f"Update on your {label} application"
        body = (
            f"Thank you for your interest in the {label} role on Capimax PropShare. After review, "
            "we're unable to approve your application at this time. If you believe this was in "
            "error or would like to reapply, please contact our support team."
        )
        title = f"{label} application update"
        message = f"Your {label} application was not approved. Please contact support for details."
    try:
        await notification_service.notify(
            session,
            user_id=user_id,
            type="account",
            title=title,
            message=message,
            email_category="security",
            force_email=True,
            email_subject=subject,
            email_body=body,
        )
    except Exception:  # noqa: BLE001 — approval email is best-effort, never block the grant
        logger.exception("role-decision notify failed (user=%s role=%s)", user_id, role)
