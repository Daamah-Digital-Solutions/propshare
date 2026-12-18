"""Auth & identity routes (Phase 1).

Token model (owner-mandated): the access token is returned in the body (client
keeps it in memory); the refresh token is set as an httpOnly, Secure, SameSite
cookie and never exposed to JS.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Annotated

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from sqlalchemy import select

from app.api.deps import PrincipalDep, SessionDep, current_principal
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.ratelimit import (
    EMAIL_CHANGE_LIMIT,
    EMAIL_LINK_LIMIT,
    FORGOT_LIMIT,
    LOGIN_LIMIT,
    MFA_LIMIT,
    REGISTER_LIMIT,
    RESEND_VERIFY_LIMIT,
    limiter,
)
from app.models import KycVerification, Wallet
from app.models.identity import User
from app.schemas.auth import (
    ChangePasswordIn,
    EmailChangeIn,
    EmailChangeLinkIn,
    EmailChangeLinkOut,
    EmailChangeOut,
    EmailChangeRejectOut,
    EmailChangeStatusOut,
    ForgotPasswordIn,
    LoginIn,
    LoginOut,
    MeOut,
    MfaCodeIn,
    MfaDisableIn,
    MfaLoginIn,
    MfaRecoveryCodesOut,
    MfaSetupOut,
    MfaStatusOut,
    OAuthCallbackIn,
    RegisterIn,
    RequestRoleIn,
    ResetPasswordIn,
    ResidenceIn,
    SwitchRoleIn,
    TokenOut,
    VerifyEmailIn,
    WalletSummary,
)
from app.services import auth_service, email_change_service, mfa_service
from app.services.control.access import staff_roles_of
from app.services.integrations import oauth

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


# --------------------------------------------------------------------------- #
# Refresh-token cookie helpers
# --------------------------------------------------------------------------- #
def _set_refresh_cookie(response: Response, raw: str, max_age: int) -> None:
    s = get_settings()
    response.set_cookie(
        key=s.refresh_cookie_name,
        value=raw,
        max_age=max_age,
        httponly=True,
        secure=s.cookie_secure,
        samesite=s.cookie_samesite,  # type: ignore[arg-type]
        domain=s.cookie_domain or None,
        path="/api/v1/auth",
    )


def _clear_refresh_cookie(response: Response) -> None:
    """Expire the refresh cookie with the same attributes it was set with, so the browser
    replaces it (a SameSite=None cookie is only overwritten by a Secure one)."""
    s = get_settings()
    response.delete_cookie(
        key=s.refresh_cookie_name,
        path="/api/v1/auth",
        domain=s.cookie_domain or None,
        secure=s.cookie_secure,
        httponly=True,
        samesite=s.cookie_samesite,  # type: ignore[arg-type]
    )


def _token_out(access: str) -> TokenOut:
    return TokenOut(access_token=access, expires_in=get_settings().access_token_ttl_seconds)


async def _start_session(
    session: SessionDep, user: User, request: Request, response: Response, *, mfa: bool = False
) -> LoginOut:
    """Mint the access token + refresh cookie. Only ever reached after every factor passed;
    ``mfa``: the second step was one of them."""
    access, raw_refresh, _exp = await auth_service.issue_tokens(
        session,
        user,
        user_agent=request.headers.get("user-agent"),
        ip=request.client.host if request.client else None,
        mfa_at=dt.datetime.now(dt.UTC) if mfa else None,
    )
    _set_refresh_cookie(response, raw_refresh, get_settings().refresh_token_ttl_seconds)
    return LoginOut(access_token=access, expires_in=get_settings().access_token_ttl_seconds)


async def _session_or_challenge(
    session: SessionDep, user: User, request: Request, response: Response, *, via: str
) -> LoginOut:
    """First factor passed. With 2FA on, hand back a short-lived challenge instead of tokens:
    no access token, no refresh cookie, until the code step succeeds."""
    if await mfa_service.is_enabled(session, user.id):
        return LoginOut(mfa_required=True, mfa_token=mfa_service.issue_challenge(user.id, via=via))
    return await _start_session(session, user, request, response)


async def _build_me(session: SessionDep, user: User) -> MeOut:
    roles = await auth_service.get_roles(session, user.id)
    pending_roles = await auth_service.pending_role_names(session, user.id)
    kyc = await session.execute(
        select(KycVerification.status).where(KycVerification.user_id == user.id)
    )
    wallet = await session.execute(select(Wallet).where(Wallet.user_id == user.id))
    w = wallet.scalar_one_or_none()
    wallet_summary = WalletSummary(
        balance=str(w.balance if w else 0),
        pending_balance=str(w.pending_balance if w else 0),
        total_invested=str(w.total_invested if w else 0),
        total_returns=str(w.total_returns if w else 0),
    )
    staff = bool(await staff_roles_of(session, user.id))
    return MeOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        phone=user.phone,
        email_verified=user.email_verified,
        roles=roles,
        pending_roles=pending_roles,
        active_role=str(user.active_role) if user.active_role is not None else None,
        kyc_status=str(kyc.scalar_one_or_none() or "pending"),
        wallet=wallet_summary,
        country_of_residence=user.country_of_residence,
        # staff are not asked: the question is for members
        residence_prompt=auth_service.residence_prompt(user) and not staff,
        staff=staff,
    )


# --------------------------------------------------------------------------- #
# Register / login / logout / refresh
# --------------------------------------------------------------------------- #
@router.post("/register", response_model=TokenOut, status_code=201)
@limiter.limit(REGISTER_LIMIT)
async def register(body: RegisterIn, request: Request, response: Response, session: SessionDep):
    user = await auth_service.register(
        session,
        email=str(body.email),
        password=body.password,
        full_name=body.full_name,
        phone=body.phone,
        referral_code=body.referral_code,
        country_of_residence=body.country_of_residence,
    )
    access, raw_refresh, _exp = await auth_service.issue_tokens(
        session,
        user,
        user_agent=request.headers.get("user-agent"),
        ip=request.client.host if request.client else None,
    )
    _set_refresh_cookie(response, raw_refresh, get_settings().refresh_token_ttl_seconds)
    return _token_out(access)


@router.post("/login", response_model=LoginOut)
@limiter.limit(LOGIN_LIMIT)
async def login(body: LoginIn, request: Request, response: Response, session: SessionDep):
    user = await auth_service.authenticate(session, email=str(body.email), password=body.password)
    if user.must_change_password:
        raise AppError(
            "PASSWORD_CHANGE_REQUIRED",
            "This account was given a one-time password. Sign in to the admin panel once to "
            "choose your own password, then sign in here.",
            status_code=403,
        )
    return await _session_or_challenge(session, user, request, response, via="password")


@router.post("/login/mfa", response_model=LoginOut)
@limiter.limit(MFA_LIMIT)
async def login_mfa(body: MfaLoginIn, request: Request, response: Response, session: SessionDep):
    """Second sign-in step: the challenge from /login (or /oauth) + a code."""
    user_id, _via = mfa_service.read_challenge(body.mfa_token)
    user = await session.get(User, user_id)
    if user is None:
        raise AppError("MFA_CHALLENGE_EXPIRED", "Please sign in again.", status_code=401)
    await mfa_service.verify_second_factor(session, user, body.code)
    return await _start_session(session, user, request, response, mfa=True)


@router.post("/refresh", response_model=TokenOut)
async def refresh(request: Request, response: Response, session: SessionDep):
    raw = request.cookies.get(get_settings().refresh_cookie_name)
    if not raw:
        raise AppError("UNAUTHENTICATED", "Missing refresh cookie", status_code=401)
    _user, access, new_refresh, _exp = await auth_service.rotate_refresh(
        session,
        raw_refresh=raw,
        user_agent=request.headers.get("user-agent"),
        ip=request.client.host if request.client else None,
    )
    _set_refresh_cookie(response, new_refresh, get_settings().refresh_token_ttl_seconds)
    return _token_out(access)


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response, session: SessionDep):
    raw = request.cookies.get(get_settings().refresh_cookie_name)
    if raw:
        await auth_service.revoke_refresh(session, raw_refresh=raw)
    _clear_refresh_cookie(response)
    # Return nothing: FastAPI then sends the injected ``response`` headers, cookie included.
    # A new Response here would drop the Set-Cookie and leave the revoked cookie in place.
    return None


# --------------------------------------------------------------------------- #
# Me / roles
# --------------------------------------------------------------------------- #
@router.get("/me", response_model=MeOut)
async def me(principal: PrincipalDep, session: SessionDep):
    user = await session.get(User, principal.user_id)
    if user is None:
        raise AppError("NOT_FOUND", "User not found", status_code=404)
    return await _build_me(session, user)


@router.post("/me/residence", response_model=MeOut)
async def set_residence(body: ResidenceIn, principal: PrincipalDep, session: SessionDep):
    """The country-of-residence question (asked once after sign-in, also used by the profile
    page): a country is stored; null puts the question aside for good."""
    user = await session.get(User, principal.user_id)
    if user is None:
        raise AppError("NOT_FOUND", "User not found", status_code=404)
    await auth_service.set_residence(session, user=user, country=body.country)
    return await _build_me(session, user)


@router.post("/switch-role", response_model=MeOut)
async def switch_role(body: SwitchRoleIn, principal: PrincipalDep, session: SessionDep):
    user = await session.get(User, principal.user_id)
    if user is None:
        raise AppError("NOT_FOUND", "User not found", status_code=404)
    await auth_service.switch_active_role(session, user=user, role=body.role)
    return await _build_me(session, user)


@router.post("/roles/request")
async def request_role(body: RequestRoleIn, principal: PrincipalDep, session: SessionDep) -> dict:
    user = await session.get(User, principal.user_id)
    if user is None:
        raise AppError("NOT_FOUND", "User not found", status_code=404)
    return await auth_service.request_role(session, user=user, role=body.role)


_MAX_APP_FILES = 8
_MAX_APP_FILE_BYTES = 12 * 1024 * 1024  # 12 MB per document


@router.post("/roles/apply")
async def apply_for_role(
    principal: PrincipalDep,
    session: SessionDep,
    role: Annotated[str, Form()],
    fields: Annotated[str, Form()] = "{}",
    files: Annotated[list[UploadFile] | None, File()] = None,
) -> dict:
    """Submit a Broker / Liquidity-Provider join application (form fields + documents). Creates
    or updates the caller's pending approval request; the admin reviews it in the panel."""
    user = await session.get(User, principal.user_id)
    if user is None:
        raise AppError("NOT_FOUND", "User not found", status_code=404)
    try:
        parsed = json.loads(fields or "{}")
    except json.JSONDecodeError as exc:
        raise AppError("INVALID_FIELDS", "fields must be valid JSON.", status_code=422) from exc
    if not isinstance(parsed, dict):
        raise AppError("INVALID_FIELDS", "fields must be a JSON object.", status_code=422)

    incoming = [f for f in (files or []) if f.filename]
    if len(incoming) > _MAX_APP_FILES:
        raise AppError("TOO_MANY_FILES", f"At most {_MAX_APP_FILES} documents.", status_code=422)
    file_tuples: list[tuple[str, bytes, str | None]] = []
    for f in incoming:
        data = await f.read()
        if not data:
            continue
        if len(data) > _MAX_APP_FILE_BYTES:
            raise AppError("FILE_TOO_LARGE", f"'{f.filename}' exceeds 12 MB.", status_code=422)
        file_tuples.append((f.filename or "document", data, f.content_type))

    req = await auth_service.submit_role_application(
        session, user=user, role=role, fields=parsed, files=file_tuples
    )
    return {"status": "pending_approval", "role": role, "request_id": str(req.id)}


@router.get("/roles/application/{role}")
async def my_role_application(role: str, principal: PrincipalDep, session: SessionDep) -> dict:
    """The caller's own pending application for ``role`` (fields + document names), so the SPA can
    pre-fill the 'Edit & resubmit' form. 404 when there's no pending request. Storage keys are
    never exposed — only the display label + filename."""
    req = await auth_service.get_pending_application(session, user_id=principal.user_id, role=role)
    if req is None:
        raise AppError("NOT_FOUND", "No pending application for this role.", status_code=404)
    app = req.application if isinstance(req.application, dict) else {}
    documents = [
        {"label": str(d.get("label", "")), "filename": str(d.get("filename", ""))}
        for d in (app.get("documents") or [])
    ]
    return {
        "role": role,
        "status": req.status,
        "fields": app.get("fields") or {},
        "documents": documents,
    }


# --------------------------------------------------------------------------- #
# Email verification & password reset
# --------------------------------------------------------------------------- #
@router.post("/verify-email", status_code=204)
async def verify_email(body: VerifyEmailIn, principal: PrincipalDep, session: SessionDep):
    """Confirm the signed-in account's email address with the link it was sent (the link
    does nothing for a visitor, or from another account)."""
    await auth_service.verify_email(session, raw=body.token, user_id=principal.user_id)
    return Response(status_code=204)


@router.post("/resend-verification", status_code=204)
@limiter.limit(RESEND_VERIFY_LIMIT)
async def resend_verification(request: Request, principal: PrincipalDep, session: SessionDep):
    """A fresh verification link for the signed-in user (also the assistant's executor)."""
    await auth_service.resend_verification(session, user_id=principal.user_id)
    return Response(status_code=204)


# --------------------------------------------------------------------------- #
# Changing the sign-in email: approved from the current address, confirmed from the new one
# --------------------------------------------------------------------------- #
def _change_out(req) -> EmailChangeOut:
    return EmailChangeOut(
        status=req.status,
        new_email=email_change_service.mask_email(req.new_email),
        sent_to=email_change_service.mask_email(
            req.old_email if req.status == "awaiting_approval" else req.new_email
        ),
        expires_at=req.expires_at,
    )


@router.get("/email-change", response_model=EmailChangeStatusOut)
async def email_change_status(principal: PrincipalDep, session: SessionDep):
    req = await email_change_service.pending_request(session, user_id=principal.user_id)
    return EmailChangeStatusOut(pending=_change_out(req) if req else None)


@router.post("/email-change", response_model=EmailChangeOut, status_code=202)
@limiter.limit(EMAIL_CHANGE_LIMIT)
async def start_email_change(
    body: EmailChangeIn, request: Request, principal: PrincipalDep, session: SessionDep
):
    """Start a change: the approval link goes to the CURRENT address; nothing changes yet."""
    req = await email_change_service.request_change(
        session, user_id=principal.user_id, new_email=body.new_email, source="settings"
    )
    return _change_out(req)


@router.post("/email-change/cancel", status_code=204)
async def cancel_email_change(principal: PrincipalDep, session: SessionDep):
    await email_change_service.cancel_request(session, user_id=principal.user_id)
    return Response(status_code=204)


@router.post("/email-change/inspect", response_model=EmailChangeLinkOut)
@limiter.limit(EMAIL_LINK_LIMIT)
async def inspect_email_change_link(body: EmailChangeLinkIn, request: Request, session: SessionDep):
    """What a link from the emails is about, changing nothing. Opening a link never acts (mail
    scanners open links on their own): the page shows this and waits for a button."""
    return EmailChangeLinkOut(**await email_change_service.inspect_link(session, raw=body.token))


@router.post("/email-change/confirm", response_model=EmailChangeOut)
@limiter.limit(EMAIL_LINK_LIMIT)
async def follow_email_change_link(body: EmailChangeLinkIn, request: Request, session: SessionDep):
    """The button on either link's page (no sign-in needed: the link is the proof). The
    approval sends the confirmation link; the confirmation makes the change."""
    out = await email_change_service.follow_link(session, raw=body.token)
    return EmailChangeOut(status=out["status"], new_email=out["new_email"])


@router.post("/email-change/reject", response_model=EmailChangeRejectOut)
@limiter.limit(EMAIL_LINK_LIMIT)
async def reject_email_change_link(body: EmailChangeLinkIn, request: Request, session: SessionDep):
    """ "This wasn't me" on either link's page: the change stops (and, from the current
    address, every device is signed out)."""
    return EmailChangeRejectOut(**await email_change_service.reject_link(session, raw=body.token))


@router.post("/password/forgot", status_code=202)
@limiter.limit(FORGOT_LIMIT)
async def forgot_password(body: ForgotPasswordIn, request: Request, session: SessionDep):
    # Always 202 — never reveal whether the email exists.
    await auth_service.start_password_reset(session, email=str(body.email))
    return Response(status_code=202)


@router.post("/password/reset", status_code=204)
async def reset_password(body: ResetPasswordIn, session: SessionDep):
    await auth_service.reset_password(session, raw=body.token, new_password=body.new_password)
    return Response(status_code=204)


@router.post("/password/change", status_code=204)
async def change_password(body: ChangePasswordIn, principal: PrincipalDep, session: SessionDep):
    user = await session.get(User, principal.user_id)
    if user is None:
        raise AppError("NOT_FOUND", "User not found", status_code=404)
    await auth_service.change_password(
        session,
        user=user,
        current_password=body.current_password,
        new_password=body.new_password,
    )
    return Response(status_code=204)


# --------------------------------------------------------------------------- #
# OAuth (Google / Apple) — SPA posts the provider authorization code
# --------------------------------------------------------------------------- #
@router.post("/oauth/{provider}", response_model=LoginOut)
async def oauth_login(
    provider: str, body: OAuthCallbackIn, request: Request, response: Response, session: SessionDep
):
    profile = await oauth.exchange(provider, body.code, body.redirect_uri)
    user = await auth_service.oauth_upsert(
        session,
        provider=provider,
        subject=profile.subject,
        email=profile.email,
        full_name=profile.full_name,
        referral_code=body.referral_code,
    )
    # Google proves the first factor only; an account with 2FA on still needs its code.
    return await _session_or_challenge(session, user, request, response, via=f"oauth:{provider}")


# --------------------------------------------------------------------------- #
# Two-factor authentication management (signed-in user)
# --------------------------------------------------------------------------- #
async def _me_user(session: SessionDep, principal: PrincipalDep) -> User:
    user = await session.get(User, principal.user_id)
    if user is None:
        raise AppError("NOT_FOUND", "User not found", status_code=404)
    return user


@router.get("/mfa", response_model=MfaStatusOut)
async def mfa_status(principal: PrincipalDep, session: SessionDep):
    return MfaStatusOut(**await mfa_service.status(session, principal.user_id))


@router.post("/mfa/setup", response_model=MfaSetupOut)
@limiter.limit(MFA_LIMIT)
async def mfa_setup(request: Request, principal: PrincipalDep, session: SessionDep):
    """Step 1: a new secret + QR code. Nothing is enforced until /mfa/enable succeeds."""
    user = await _me_user(session, principal)
    return MfaSetupOut(**await mfa_service.begin_setup(session, user))


@router.post("/mfa/enable", response_model=MfaRecoveryCodesOut)
@limiter.limit(MFA_LIMIT)
async def mfa_enable(
    body: MfaCodeIn, request: Request, principal: PrincipalDep, session: SessionDep
):
    """Step 2: the first code from the app turns 2FA on. Recovery codes are returned ONCE."""
    user = await _me_user(session, principal)
    codes = await mfa_service.confirm_setup(session, user, body.code)
    return MfaRecoveryCodesOut(recovery_codes=codes)


@router.post("/mfa/disable", status_code=204)
@limiter.limit(MFA_LIMIT)
async def mfa_disable(
    body: MfaDisableIn, request: Request, principal: PrincipalDep, session: SessionDep
):
    user = await _me_user(session, principal)
    await mfa_service.disable(session, user, password=body.password, code=body.code)
    return Response(status_code=204)


@router.post("/mfa/recovery-codes", response_model=MfaRecoveryCodesOut)
@limiter.limit(MFA_LIMIT)
async def mfa_recovery_codes(
    body: MfaCodeIn, request: Request, principal: PrincipalDep, session: SessionDep
):
    """Replace every recovery code (the old ones stop working). Returned ONCE."""
    user = await _me_user(session, principal)
    codes = await mfa_service.regenerate_recovery_codes(session, user, body.code)
    return MfaRecoveryCodesOut(recovery_codes=codes)


# expose for tests / other routers
__all__ = ["router", "current_principal"]
