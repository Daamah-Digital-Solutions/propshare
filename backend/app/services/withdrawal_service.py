"""Withdrawal engine (Phase 7) — money LEAVES the platform here.

Safeguards (there is no auto-reversing webhook for a wrong send):
  * **Hold-on-request**: funds are debited to ``pending_balance`` atomically; the
    provider is NEVER called inside the request transaction.
  * **Three double-pay guards**: ``withdrawals.idempotency_key`` UNIQUE (request
    replay), the **provider idempotency key = withdrawal.id** (a retried submit can't
    send twice), and a **status-transition guard under FOR UPDATE** (executor only
    acts on ``approved``; webhook only settles ``processing``).
  * **Settlement**: a Stripe transfer is final when Stripe accepts it (the money is in the
    investor's own Stripe balance), so the row completes right there; a crypto payout
    completes only on its signed webhook, deduped on ``payout_events``.
  * **Failure → idempotent compensating credit** (funds returned, never lost) — but only for
    money still ours. A failed payout from an investor's Stripe account to their bank or card
    leaves the funds in their Stripe balance: they are told to act, the wallet is not credited.
  * **Reconciliation sweep** re-queries the provider for stuck ``processing`` rows.

Threshold: ``withdrawal_auto_approve_limit`` (platform_settings, default $5000). ≤ limit
auto-approves; above it goes to the admin review queue.

**Manual vs automatic, per method** (``payout_auto_methods``, default empty = all manual):
a method listed there is settled by its provider without an admin (bank → Stripe Connect,
crypto → NOWPayments); every other method follows the legacy global ``manual_payouts_enabled``
switch. So ``payout_auto_methods="bank"`` with ``manual_payouts_enabled=true`` gives automatic
bank payouts while crypto still waits for an admin — the shape the owner asked for.
An automatic, auto-approved withdrawal is submitted to the provider immediately after the
request commits (``execute_now``); the executor cron stays as the retry net.
"""

from __future__ import annotations

import datetime as dt
import decimal
import logging
import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.errors import AppError
from app.models import ConnectAccount, PayoutEvent, Withdrawal
from app.models.identity import User
from app.models.payout_methods import UserBankAccount, UserCryptoWallet
from app.services import (
    connect_service,
    notification_service,
    payout_methods_service,
    settings_service,
    wallet_service,
)
from app.services.integrations.payments import nowpayments_gateway, stripe_gateway

logger = logging.getLogger(__name__)

_CENTS = decimal.Decimal("0.01")
_PROVIDER_FOR_METHOD = {"bank": "stripe", "crypto": "nowpayments"}
RECONCILE_AFTER = dt.timedelta(hours=24)


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


# The request's number (WD-XXXXXXXXXX): no 0/O or 1/I, so it reads back over the phone.
_REF_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


async def _new_reference(session: AsyncSession) -> str:
    for _ in range(5):
        ref = "WD-" + "".join(secrets.choice(_REF_ALPHABET) for _ in range(10))
        if await session.scalar(select(Withdrawal.id).where(Withdrawal.reference == ref)) is None:
            return ref
    raise AppError("REFERENCE_UNAVAILABLE", "Please try again.", status_code=503)


def masked(value: str | None) -> str:
    """The last four characters only (``****4321``): what a screen or an email shows of an
    account number, IBAN or wallet address."""
    tail = "".join((value or "").split())[-4:]
    return f"****{tail}" if tail else "****"


def destination_label(dest: dict) -> str:
    """Where a withdrawal goes, as text that survives the saved account being deleted."""
    if dest.get("connect_account_id"):
        return "Bank linked through Stripe"
    if dest.get("type") == "bank":
        number = dest.get("iban") or dest.get("account_number")
        return f"{dest.get('bank_name') or 'Bank'} · {masked(number)}"
    if dest.get("address"):
        return f"{dest.get('network') or 'Crypto'} · {masked(dest.get('address'))}"
    return "—"


async def _tell_staff(session: AsyncSession, wd: Withdrawal, *, who: str) -> None:
    """A withdrawal waits for the team: every open admin account gets an in-app notice and an
    email, the support inbox an email, each with the link to it. Best-effort."""
    from app.core.config import get_settings
    from app.models import EmailOutbox, UserRole
    from app.models.base import AppRole

    link = get_settings().admin_url(f"/admin/withdrawals-desk/{wd.id}")
    kind = "manual" if wd.provider == "manual" else "over the automatic limit"
    subject = f"[Withdrawal] {wd.reference} — ${wd.amount} {wd.method} ({kind})"
    body = (
        f"{who} asked for a ${wd.amount} {wd.method} withdrawal ({kind}), {wd.reference}, "
        f"to {wd.destination_label}.\n\nPay it and close it in the admin panel "
        f"(Withdrawals desk):\n{link}"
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
                type="withdrawal_review",
                title=f"Withdrawal {wd.reference} waiting",
                message=f"{who}: ${wd.amount} by {wd.method} to {wd.destination_label}.",
                email_category="withdrawal_review",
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
                    category="withdrawal_review",
                    status="pending",
                )
            )
    except Exception:  # noqa: BLE001 — best-effort, never block the request
        logger.exception("withdrawal notice to staff failed (withdrawal=%s)", wd.id)


def _provider_configured(method: str) -> bool:
    return (
        stripe_gateway.connect_configured()
        if method == "bank"
        else nowpayments_gateway.payout_configured()
    )


async def _manual_enabled(session: AsyncSession) -> bool:
    """Manual mode (owner default): withdrawals are settled by hand by an admin — no Stripe
    Connect / NOWPayments payout. Held on request, then admin mark-paid / reject."""
    raw = await settings_service.get_setting(session, "manual_payouts_enabled")
    return (raw or "true").strip().lower() in ("true", "1", "yes", "on")


async def auto_methods(session: AsyncSession) -> set[str]:
    """Methods that settle through their provider instead of an admin."""
    raw = await settings_service.get_setting(session, "payout_auto_methods")
    return {m.strip().lower() for m in (raw or "").split(",") if m.strip()}


async def is_manual_for(session: AsyncSession, method: str) -> bool:
    """A method is automatic when it is listed in ``payout_auto_methods`` **and** its provider
    is configured; otherwise the legacy global switch decides. A listed-but-unconfigured
    provider falls back to manual instead of 503-ing the customer."""
    if method in await auto_methods(session) and _provider_configured(method):
        return False
    return await _manual_enabled(session)


async def _instant_enabled(session: AsyncSession) -> bool:
    raw = await settings_service.get_setting(session, "payout_instant_enabled")
    return (raw or "false").strip().lower() in ("true", "1", "yes", "on")


async def _instant_fee_pct(session: AsyncSession) -> decimal.Decimal:
    raw = await settings_service.get_setting(session, "payout_instant_fee_pct")
    try:
        return decimal.Decimal(raw)
    except (decimal.InvalidOperation, TypeError):
        return decimal.Decimal("1.0")


async def _instant_max(session: AsyncSession) -> decimal.Decimal:
    """Stripe caps each instant payout (9,999 in the account currency)."""
    raw = await settings_service.get_setting(session, "payout_instant_max")
    try:
        return decimal.Decimal(raw)
    except (decimal.InvalidOperation, TypeError):
        return decimal.Decimal("9999")


def instant_fee_for(amount: decimal.Decimal, pct: decimal.Decimal) -> decimal.Decimal:
    """Rounded UP to the cent: the platform must never collect less than Stripe charges it."""
    return (amount * pct / 100).quantize(_CENTS, rounding=decimal.ROUND_CEILING)


async def instant_readiness(session: AsyncSession, user_id: uuid.UUID) -> dict:
    """Can THIS user take money out in minutes right now? Checked before the option is ever
    shown, because Stripe fails an instant payout to an ineligible destination."""
    enabled = await _instant_enabled(session)
    out = {
        "available": False,
        "fee_pct": str(await _instant_fee_pct(session)),
        "max_amount": str(await _instant_max(session)),
        "reason": None,
    }
    if not enabled:
        out["reason"] = "DISABLED"
        return out
    if await is_manual_for(session, "bank"):
        out["reason"] = "BANK_NOT_AUTOMATIC"
        return out
    acct: ConnectAccount | None = await connect_service.get_account(session, user_id)
    if acct is None or not acct.payouts_enabled or not acct.stripe_account_id:
        out["reason"] = "CONNECT_NOT_READY"
        return out
    if await stripe_gateway.instant_destination(acct.stripe_account_id) is None:
        # linked, but no debit card that supports instant
        out["reason"] = "NO_ELIGIBLE_CARD"
        return out
    out["available"] = True
    return out


async def _auto_limit(session: AsyncSession) -> decimal.Decimal:
    raw = await settings_service.get_setting(session, "withdrawal_auto_approve_limit")
    try:
        return decimal.Decimal(raw)
    except (decimal.InvalidOperation, TypeError):
        return decimal.Decimal("5000")


# --- request (hold) -------------------------------------------------------- #
async def request_withdrawal(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    amount: float,
    method: str,
    address: str | None,
    idempotency_key: str,
    user_email: str,
    payout_method_id: uuid.UUID | None = None,
    speed: str = "standard",
    route: str | None = None,
) -> dict:
    """``route="auto"`` asks for the automatic payout (Stripe Connect for bank, NOWPayments for
    crypto) and goes down that path unchanged; anything else is a MANUAL withdrawal the team
    pays by hand to a saved bank account or crypto wallet (owner, 2026-10-20)."""
    if method not in _PROVIDER_FOR_METHOD:
        raise AppError("INVALID_METHOD", "method must be 'bank' or 'crypto'.", status_code=422)

    # Idempotency-Key replay -> return the existing withdrawal (no second hold).
    existing = (
        await session.execute(
            select(Withdrawal).where(Withdrawal.idempotency_key == idempotency_key)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return _result(existing)

    if route not in (None, "auto", "manual"):
        raise AppError("INVALID_ROUTE", "route must be 'auto' or 'manual'.", status_code=422)
    if route == "auto":
        if await is_manual_for(session, method):
            raise AppError(
                "AUTO_NOT_AVAILABLE",
                f"Automatic {method} withdrawals are not available. Choose a manual withdrawal.",
                status_code=409,
            )
        manual = False
    else:
        manual = True
        user = await session.get(User, user_id)
        if user is None or not user.email_verified:
            raise AppError(
                "EMAIL_NOT_VERIFIED",
                "Confirm your email address before withdrawing.",
                status_code=403,
            )
    provider = "manual" if manual else _PROVIDER_FOR_METHOD[method]

    if not manual and not _provider_configured(method):
        raise AppError(
            "PAYOUTS_NOT_CONFIGURED", f"{provider} payouts are not configured yet.", status_code=503
        )

    amount_dec = decimal.Decimal(str(amount)).quantize(_CENTS)
    if amount_dec <= 0:
        raise AppError("INVALID_AMOUNT", "Withdrawal amount must be positive.", status_code=422)

    # Instant is opt-in per request, and every reason it cannot run is answered BEFORE the
    # hold, so the customer picks again instead of discovering it from a failed payout.
    fee = decimal.Decimal("0").quantize(_CENTS)
    if speed == "instant":
        if manual or method != "bank":
            raise AppError(
                "INSTANT_NOT_AVAILABLE",
                "Instant payouts are only available for automatic bank withdrawals.",
                status_code=409,
            )
        ready = await instant_readiness(session, user_id)
        if not ready["available"]:
            raise AppError(
                "INSTANT_NOT_AVAILABLE",
                "Instant payouts are not available on this account.",
                status_code=409,
                details={"reason": ready["reason"]},
            )
        if amount_dec > decimal.Decimal(ready["max_amount"]):
            raise AppError(
                "INSTANT_LIMIT_EXCEEDED",
                f"Instant payouts are capped at {ready['max_amount']} per request.",
                status_code=422,
                details={"max_amount": ready["max_amount"]},
            )
        fee = instant_fee_for(amount_dec, decimal.Decimal(ready["fee_pct"]))
        if fee >= amount_dec:
            raise AppError(
                "INVALID_AMOUNT", "Amount is too small for an instant payout.", status_code=422
            )
    elif speed != "standard":
        raise AppError("INVALID_SPEED", "speed must be 'standard' or 'instant'.", status_code=422)

    if manual:
        # Snapshot the chosen saved destination; ALL manual payouts wait for the admin.
        destination, saved = await _resolve_manual_destination(
            session, user_id, method, payout_method_id, address
        )
        status = "pending_review"
    else:
        destination, saved = await _resolve_destination(session, user_id, method, address), None
        limit = await _auto_limit(session)
        status = "approved" if amount_dec <= limit else "pending_review"

    wd = Withdrawal(
        user_id=user_id,
        amount=amount_dec,
        method=method,
        provider=provider,
        destination=destination,
        bank_account_id=saved.id if isinstance(saved, UserBankAccount) else None,
        crypto_wallet_id=saved.id if isinstance(saved, UserCryptoWallet) else None,
        reference=await _new_reference(session),
        destination_label=destination_label(destination),
        status=status,
        idempotency_key=idempotency_key,
        speed=speed,
        fee=fee,
    )
    session.add(wd)
    await session.flush()  # assign wd.id

    # Hold the funds (debit spendable -> pending_balance). Over-balance -> 422 and the
    # whole request rolls back (no withdrawal row left behind).
    await wallet_service.hold_for_withdrawal(
        session, user_id=user_id, amount=amount_dec, reference_id=wd.id, actor_id=user_id
    )
    await write_audit(
        session,
        action="withdrawal.requested",
        entity_type="withdrawal",
        entity_id=str(wd.id),
        actor_id=user_id,
        after={
            "amount": str(amount_dec),
            "method": method,
            "status": status,
            "provider": provider,
            "speed": speed,
            "fee": str(fee),
            "reference": wd.reference,
        },
    )
    if status == "approved":
        # Make the row + its hold durable NOW. The instant submitter runs on its own session
        # (and so does the cron): until this commits, they would see nothing. The request
        # session now commits before the response as well (api.deps.SessionDep); committing
        # here keeps that guarantee in the money path itself, however the caller's session is
        # scoped. Everything written in this call still commits as one unit; nothing after
        # this point can fail money.
        await session.commit()
    if status == "pending_review" and manual:
        message = (
            f"We received your ${amount_dec} withdrawal request {wd.reference} to "
            f"{wd.destination_label}. Our team pays it by hand and tells you when it is sent."
        )
        await notification_service.notify(
            session,
            user_id=user_id,
            type="withdrawal",
            title="Withdrawal requested",
            message=message,
            email_category="security",
            force_email=True,
            email_subject=f"Withdrawal request {wd.reference} received",
            email_body=message,
        )
    elif status == "pending_review":
        await notification_service.notify(
            session,
            user_id=user_id,
            type="withdrawal",
            title="Withdrawal under review",
            message=f"Your ${amount_dec} withdrawal is over the auto-approve limit "
            "and is being reviewed.",
        )
    if status == "pending_review":
        who = (
            await session.execute(select(User.full_name, User.email).where(User.id == user_id))
        ).one_or_none()
        name = ((who[0] or "").strip() or who[1]) if who else user_email
        await _tell_staff(session, wd, who=name)
    return _result(wd)


async def _resolve_destination(
    session: AsyncSession, user_id: uuid.UUID, method: str, address: str | None
) -> dict:
    if method == "crypto":
        if not address:
            raise AppError("ADDRESS_REQUIRED", "A payout address is required.", status_code=422)
        return {"address": address}  # tokenized: the address only
    # bank -> require a payouts-enabled Connect account
    acct: ConnectAccount | None = await connect_service.get_account(session, user_id)
    if acct is None or not acct.payouts_enabled or not acct.stripe_account_id:
        raise AppError(
            "CONNECT_NOT_READY",
            "Link your bank (complete Stripe onboarding) before withdrawing to bank.",
            status_code=409,
        )
    return {"connect_account_id": acct.stripe_account_id}  # tokenized: account id only


async def _resolve_manual_destination(
    session: AsyncSession,
    user_id: uuid.UUID,
    method: str,
    payout_method_id: uuid.UUID | None,
    address: str | None,
) -> tuple[dict, UserBankAccount | UserCryptoWallet]:
    """Snapshot the chosen saved destination onto the withdrawal so an admin can pay it out
    by hand: bank -> a saved UserBankAccount; crypto -> a saved UserCryptoWallet. Returns the
    copy and the saved record it came from (DF-20). Raise NO_PAYOUT_METHOD if the user has
    nothing saved."""
    dest, saved = await _pick_saved(session, user_id, method, payout_method_id)
    # held (FOR KEY SHARE) until the withdrawal is saved: a delete of the account in another
    # request waits, or has already happened and the member is told to add one
    model = type(saved)
    if (
        await session.execute(
            select(model.id).where(model.id == saved.id).with_for_update(key_share=True)
        )
    ).scalar_one_or_none() is None:
        raise AppError(
            "NO_PAYOUT_METHOD",
            f"Add a {'bank account' if method == 'bank' else 'crypto wallet'} before "
            f"withdrawing to {method}.",
            status_code=409,
        )
    return dest, saved


async def _pick_saved(
    session: AsyncSession,
    user_id: uuid.UUID,
    method: str,
    payout_method_id: uuid.UUID | None,
) -> tuple[dict, UserBankAccount | UserCryptoWallet]:
    """The saved account to pay to (the chosen one, else the default) and its copy."""
    if method == "bank":
        if payout_method_id is not None:
            acct = await payout_methods_service.get_bank_account(session, user_id, payout_method_id)
        else:
            accts = await payout_methods_service.list_bank_accounts(session, user_id)
            acct = next((a for a in accts if a.is_default), accts[0] if accts else None)
        if acct is None:
            raise AppError(
                "NO_PAYOUT_METHOD",
                "Add a bank account before withdrawing to bank.",
                status_code=409,
            )
        return {
            "type": "bank",
            "label": acct.label,
            "account_holder": acct.account_holder,
            "bank_name": acct.bank_name,
            "iban": acct.iban,
            "account_number": acct.account_number,
            "swift_bic": acct.swift_bic,
            "country": acct.country,
            "currency": acct.currency,
        }, acct
    # crypto
    if payout_method_id is not None:
        w = await payout_methods_service.get_crypto_wallet(session, user_id, payout_method_id)
        return {
            "type": "crypto",
            "label": w.label,
            "network": w.network,
            "address": w.address,
        }, w
    # never a typed-in address: the team pays only to a wallet the member saved (owner brief)
    wallets = await payout_methods_service.list_crypto_wallets(session, user_id)
    default = next((w for w in wallets if w.is_default), wallets[0] if wallets else None)
    if default is None:
        raise AppError(
            "NO_PAYOUT_METHOD",
            "Add a crypto wallet before withdrawing to crypto.",
            status_code=409,
        )
    return {
        "type": "crypto",
        "label": default.label,
        "network": default.network,
        "address": default.address,
    }, default


# --- executor (provider call, AFTER commit of the request) ----------------- #
def _is_provider_balance_shortfall(exc: AppError) -> bool:
    """Stripe transfers pay out of the PLATFORM's Stripe balance. Deposits that arrived by
    bank transfer or crypto are not in it, so a perfectly valid withdrawal can be refused
    with ``balance_insufficient``. That is our operational problem, not the customer's:
    the request goes back to the admin queue with its hold intact instead of failing."""
    body = str((exc.details or {}).get("body", "")).lower()
    return "balance_insufficient" in body or "insufficient funds" in body


async def _push_instant(wd: Withdrawal, *, account_id: str, amount: decimal.Decimal) -> None:
    """Second leg of an instant payout: from the connected account to the investor's card.

    The transfer already succeeded, so the money IS the investor's — it will arrive on the
    normal schedule whatever happens here. A failure therefore downgrades the speed and is
    recorded, never fails the withdrawal and never returns funds the investor now owns."""
    try:
        destination = await stripe_gateway.instant_destination(account_id)
        if destination is None:
            raise AppError("INSTANT_NOT_AVAILABLE", "No instant-eligible card.", status_code=409)
        available = await stripe_gateway.instant_available(account_id, "usd")
        if available < amount:
            raise AppError(
                "INSTANT_NOT_AVAILABLE",
                f"Only {available} of {amount} is instantly available.",
                status_code=409,
            )
        payout = await stripe_gateway.create_instant_payout(
            withdrawal_id=wd.id,
            account_id=account_id,
            destination=destination,
            amount=amount,
            currency="usd",
            idempotency_key=f"{wd.id}-instant",
        )
        dest = dict(wd.destination or {})
        dest["instant_payout_id"] = payout.provider_payout_id
        wd.destination = dest
    except AppError as exc:
        wd.speed = "standard"
        wd.failure_reason = f"Instant unavailable, paid on the standard schedule: {exc.message}"
        logger.warning(
            "instant payout leg failed; standard schedule applies",
            extra={"withdrawal_id": str(wd.id), "reason": exc.message},
        )


async def execute_approved(
    session: AsyncSession, *, limit: int = 50, withdrawal_id: uuid.UUID | None = None
) -> int:
    """Submit approved withdrawals to the provider, idempotently. Cron/admin-triggered, or
    for one row right after its request (``withdrawal_id``). Each provider call uses
    idempotency key = withdrawal.id (no double-send on retry), and the ``approved`` filter
    under FOR UPDATE means the cron and the instant path can never submit the same row twice."""
    stmt = (
        select(Withdrawal)
        .where(Withdrawal.status == "approved")
        .with_for_update(skip_locked=True)
        .limit(limit)
    )
    if withdrawal_id is not None:
        stmt = stmt.where(Withdrawal.id == withdrawal_id)
    rows = (await session.execute(stmt)).scalars().all()
    processed = 0
    for wd in rows:
        dest = wd.destination if isinstance(wd.destination, dict) else {}
        try:
            if wd.provider == "stripe":
                account_id = str(dest.get("connect_account_id"))
                payable = wd.amount - wd.fee  # the fee stays with us to cover Stripe's
                result = await stripe_gateway.create_payout(
                    withdrawal_id=wd.id,
                    account_id=account_id,
                    amount=payable,
                    currency="usd",
                    idempotency_key=str(wd.id),
                )
                if wd.speed == "instant":
                    await _push_instant(wd, account_id=account_id, amount=payable)
            else:
                result = await nowpayments_gateway.create_payout(
                    withdrawal_id=wd.id,
                    address=str(dest.get("address")),
                    amount=wd.amount,
                    currency="usd",
                    idempotency_key=str(wd.id),
                )
            wd.provider_payout_id = result.provider_payout_id
            wd.status = "processing"
            wd.updated_at = _utcnow()
            await write_audit(
                session,
                action="withdrawal.submitted",
                entity_type="withdrawal",
                entity_id=str(wd.id),
                after={"provider_payout_id": wd.provider_payout_id},
            )
            if result.status == "settled":
                # Nothing further will arrive for it: waiting would only leave the investor
                # looking at "processing" until the 24-hour reconcile.
                await _complete(session, wd, action="withdrawal.completed")
        except AppError as exc:
            if _is_provider_balance_shortfall(exc):
                # Keep the hold; an admin settles it by hand (or tops the provider up and
                # re-approves). The customer's money is never released into limbo.
                wd.status = "pending_review"
                wd.failure_reason = "Awaiting manual settlement (provider balance)."
                wd.updated_at = _utcnow()
                await write_audit(
                    session,
                    action="withdrawal.submit_deferred",
                    entity_type="withdrawal",
                    entity_id=str(wd.id),
                    after={"reason": "provider balance shortfall"},
                )
                processed += 1
                continue
            # Submission failed -> return funds, mark failed (idempotent compensating credit).
            wd.status = "failed"
            wd.failure_reason = exc.message
            await wallet_service.release_hold(
                session,
                user_id=wd.user_id,
                amount=wd.amount,
                reference_id=wd.id,
                reason="payout submit failed",
            )
            await write_audit(
                session,
                action="withdrawal.submit_failed",
                entity_type="withdrawal",
                entity_id=str(wd.id),
                after={"reason": exc.message},
            )
        processed += 1
    return processed


async def execute_now(withdrawal_id: uuid.UUID) -> None:
    """Submit one just-approved withdrawal without waiting for the cron.

    Runs as a background task **after** the request transaction committed, on its own
    session: the row (and its hold) is already durable, so a crash here leaves an
    ``approved`` row that the executor cron picks up on its next pass. Never raises into
    the caller — a provider outage must not turn a successful request into a 500."""
    from app.core.db import session_scope  # local: avoids a circular import at module load

    try:
        async with session_scope() as session:
            await execute_approved(session, limit=1, withdrawal_id=withdrawal_id)
    except Exception:  # noqa: BLE001 - background task: log-and-leave-for-the-cron
        logger.exception(
            "instant payout submit failed; cron will retry",
            extra={"withdrawal_id": str(withdrawal_id)},
        )


async def payout_config(session: AsyncSession) -> dict:
    """What the wallet UI needs to render the right destination flow per method."""
    auto = await auto_methods(session)
    modes = {}
    for method in _PROVIDER_FOR_METHOD:
        manual = await is_manual_for(session, method)
        modes[method] = {
            "mode": "manual" if manual else "auto",
            # auto bank payouts go to a Stripe-held account, not to a saved IBAN
            "connect_required": method == "bank" and not manual,
            "requested_auto": method in auto,
            "provider_configured": _provider_configured(method),
        }
    return {"methods": modes, "auto_approve_limit": str(await _auto_limit(session))}


# --- admin review ---------------------------------------------------------- #
async def admin_review(
    session: AsyncSession,
    *,
    withdrawal_id: uuid.UUID,
    approve: bool,
    actor_id: uuid.UUID | None,
    reason: str | None = None,
) -> Withdrawal:
    wd = (
        await session.execute(
            select(Withdrawal)
            .where(Withdrawal.id == withdrawal_id)
            .with_for_update()
            # the row as it is now, under the lock: never a copy the session read before
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if wd is None:
        raise AppError("NOT_FOUND", "Withdrawal not found", status_code=404)
    if wd.status != "pending_review":
        raise AppError(
            "INVALID_TRANSITION",
            "Only a pending-review withdrawal can be decided.",
            status_code=409,
        )
    if approve and wd.provider == "manual":
        # the executor would hand it to a provider it was never meant for
        raise AppError(
            "MANUAL_WITHDRAWAL",
            "A manual withdrawal is paid by hand: use Mark as processing / paid / failed.",
            status_code=409,
        )
    wd.reviewed_by = actor_id
    wd.reviewed_at = _utcnow()
    if approve:
        wd.status = "approved"  # executor will submit it
        action = "withdrawal.approved"
    else:
        wd.status = "rejected"
        wd.failure_reason = reason or "Rejected by reviewer"
        await wallet_service.release_hold(
            session,
            user_id=wd.user_id,
            amount=wd.amount,
            reference_id=wd.id,
            reason="review rejected",
            actor_id=actor_id,
        )
        action = "withdrawal.rejected"
    await write_audit(
        session,
        action=action,
        entity_type="withdrawal",
        entity_id=str(wd.id),
        actor_id=actor_id,
        after={"status": wd.status, "reason": reason},
    )
    return wd


async def admin_mark_paid(
    session: AsyncSession,
    *,
    withdrawal_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    reference: str | None = None,
    note: str | None = None,
) -> Withdrawal:
    """Manual settlement — an admin sent the money by hand: clear the hold + complete.
    Idempotent (a completed row is returned untouched); guards the transition under the row
    lock so a double-click can't settle twice."""
    wd = (
        await session.execute(
            select(Withdrawal)
            .where(Withdrawal.id == withdrawal_id)
            .with_for_update()
            # the row as it is now, under the lock: never a copy the session read before
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if wd is None:
        raise AppError("NOT_FOUND", "Withdrawal not found", status_code=404)
    if wd.status == "completed":
        return wd
    if wd.status not in ("pending_review", "approved", "processing"):
        raise AppError(
            "INVALID_TRANSITION",
            "A failed or rejected withdrawal was already returned to the wallet: it cannot be "
            "marked paid.",
            status_code=409,
        )
    wd.status = "completed"
    wd.completed_at = _utcnow()
    wd.reviewed_by = actor_id
    wd.reviewed_at = _utcnow()
    if reference and reference.strip():
        wd.transfer_reference = reference.strip()
    if note and note.strip():
        dest = dict(wd.destination) if isinstance(wd.destination, dict) else {}
        dest["admin_note"] = note.strip()
        wd.destination = dest
    # Money has actually left: clear the in-flight hold (balance was already debited at request).
    await wallet_service.settle_withdrawal(
        session, user_id=wd.user_id, amount=wd.amount, reference_id=wd.id, actor_id=actor_id
    )
    paid = (
        f"Your ${wd.amount} withdrawal {wd.reference} has been paid to {wd.destination_label}."
        + (f" Transfer reference: {wd.transfer_reference}." if wd.transfer_reference else "")
    )
    await notification_service.notify(
        session,
        user_id=wd.user_id,
        type="withdrawal",
        title="Withdrawal sent",
        message=paid,
        email_category="security",
        force_email=True,
        email_subject=f"Withdrawal {wd.reference} paid",
        email_body=paid,
    )
    await write_audit(
        session,
        action="withdrawal.marked_paid",
        entity_type="withdrawal",
        entity_id=str(wd.id),
        actor_id=actor_id,
        after={"status": "completed", "reference": reference},
    )
    return wd


async def _lock(session: AsyncSession, withdrawal_id: uuid.UUID) -> Withdrawal:
    wd = (
        await session.execute(
            select(Withdrawal)
            .where(Withdrawal.id == withdrawal_id)
            .with_for_update()
            # the row as it is now, under the lock: never a copy the session read before
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if wd is None:
        raise AppError("NOT_FOUND", "Withdrawal not found", status_code=404)
    return wd


def _with_provider(wd: Withdrawal) -> bool:
    """Handed to Stripe / NOWPayments and not back yet: the provider decides how it ends."""
    return wd.status == "processing" and bool(wd.provider_payout_id)


async def admin_mark_processing(
    session: AsyncSession, *, withdrawal_id: uuid.UUID, actor_id: uuid.UUID | None
) -> Withdrawal:
    """The team started the transfer by hand. A waiting automatic withdrawal (balance short,
    over the limit) can be taken over the same way: the automatic submitter only picks
    ``approved`` rows, so it no longer touches it."""
    wd = await _lock(session, withdrawal_id)
    if wd.status == "processing" and not wd.provider_payout_id:
        return wd
    if wd.status not in ("pending_review", "approved"):
        raise AppError(
            "INVALID_TRANSITION",
            "Only a pending withdrawal can be marked as processing.",
            status_code=409,
        )
    before = wd.status
    wd.status = "processing"
    wd.updated_at = _utcnow()
    wd.reviewed_by = actor_id
    wd.reviewed_at = _utcnow()
    await notification_service.notify(
        session,
        user_id=wd.user_id,
        type="withdrawal",
        title="Withdrawal being transferred",
        message=f"Our team is transferring your ${wd.amount} withdrawal {wd.reference} "
        f"to {wd.destination_label}.",
    )
    await write_audit(
        session,
        action="withdrawal.marked_processing",
        entity_type="withdrawal",
        entity_id=str(wd.id),
        actor_id=actor_id,
        before={"status": before},
        after={"status": "processing", "provider": wd.provider},
    )
    return wd


async def admin_mark_failed(
    session: AsyncSession,
    *,
    withdrawal_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    reason: str,
) -> Withdrawal:
    """It was not sent: the amount goes back to the member's wallet, ONCE. Pressed twice, the
    second press finds it failed and returns it untouched; the refund row is also unique per
    withdrawal in the database (0037), whatever else tries to return it."""
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise AppError("REASON_REQUIRED", "Write why it was not sent.", status_code=422)
    wd = await _lock(session, withdrawal_id)
    if wd.status == "failed":
        return wd
    if wd.status == "completed":
        raise AppError(
            "INVALID_TRANSITION",
            "This withdrawal was paid: it cannot be marked failed.",
            status_code=409,
        )
    if wd.status not in ("pending_review", "approved", "processing"):
        raise AppError(
            "INVALID_TRANSITION",
            "This withdrawal was already returned to the wallet.",
            status_code=409,
        )
    if _with_provider(wd):
        raise AppError(
            "WITH_PROVIDER",
            "This withdrawal is with the payment provider: it settles or fails there.",
            status_code=409,
        )
    before = wd.status
    wd.status = "failed"
    wd.failure_reason = reason
    wd.updated_at = _utcnow()
    wd.reviewed_by = actor_id
    wd.reviewed_at = _utcnow()
    await wallet_service.release_hold(
        session,
        user_id=wd.user_id,
        amount=wd.amount,
        reference_id=wd.id,
        reason=f"not sent: {reason}",
        actor_id=actor_id,
    )
    message = (
        f"Your ${wd.amount} withdrawal {wd.reference} could not be sent: {reason}. "
        "The amount is back in your wallet."
    )
    await notification_service.notify(
        session,
        user_id=wd.user_id,
        type="withdrawal",
        title="Withdrawal returned",
        message=message,
        email_category="security",
        force_email=True,
        email_subject=f"Withdrawal {wd.reference} was not sent",
        email_body=message,
    )
    await write_audit(
        session,
        action="withdrawal.marked_failed",
        entity_type="withdrawal",
        entity_id=str(wd.id),
        actor_id=actor_id,
        before={"status": before},
        after={"status": "failed", "reason": reason},
    )
    return wd


# Requested, not yet paid out, funds on hold: waiting for a person (review / mark paid) or for
# the automatic submitter. ``processing`` is with the provider and has its own reconcile.
AWAITING_PAYOUT = ("pending_review", "approved")


async def list_awaiting_payout(session: AsyncSession) -> list[tuple[Withdrawal, str | None]]:
    """Withdrawals nobody has paid yet (oldest first), each with the requester's email."""
    res = await session.execute(
        select(Withdrawal, User.email)
        .join(User, User.id == Withdrawal.user_id, isouter=True)
        .where(
            Withdrawal.status.in_(AWAITING_PAYOUT)
            # a transfer the team started by hand and never closed waits for a person too
            | ((Withdrawal.status == "processing") & Withdrawal.provider_payout_id.is_(None))
        )
        .order_by(Withdrawal.created_at)
    )
    return [(row[0], row[1]) for row in res.all()]


async def list_for_admin(
    session: AsyncSession,
    *,
    status: str | None = None,
    method: str | None = None,
    provider: str | None = None,
    search: str | None = None,
    limit: int = 200,
) -> list[tuple[Withdrawal, str | None]]:
    """Withdrawals for the admin queue, newest first, each with the requester's email:
    filtered by status, method and kind (manual / automatic), searched by email or number."""
    q = select(Withdrawal, User.email).join(User, User.id == Withdrawal.user_id, isouter=True)
    if status:
        q = q.where(Withdrawal.status == status)
    if method:
        q = q.where(Withdrawal.method == method)
    if provider == "manual":
        q = q.where(Withdrawal.provider == "manual")
    elif provider == "auto":
        q = q.where(Withdrawal.provider != "manual")
    if search and search.strip():
        term = search.strip()
        q = q.where(User.email.ilike(f"%{term}%") | Withdrawal.reference.ilike(f"%{term}%"))
    q = q.order_by(Withdrawal.created_at.desc()).limit(limit)
    res = await session.execute(q)
    return [(row[0], row[1]) for row in res.all()]


# --- webhook settlement ---------------------------------------------------- #
async def process_payout_webhook(
    session: AsyncSession, *, provider: str, raw_body: bytes, signature: str | None
) -> dict:
    parsed = (
        stripe_gateway.parse_payout_event(raw_body, signature)
        if provider == "stripe"
        else nowpayments_gateway.verify_payout_ipn(raw_body, signature)
    )

    # Connect onboarding status updates (Stripe account.updated).
    if parsed.kind == "account":
        if parsed.account_id:
            live = await stripe_gateway.get_account_status(parsed.account_id)
            await connect_service.update_from_webhook(
                session,
                account_id=parsed.account_id,
                payouts_enabled=live["payouts_enabled"],
                details_submitted=live["details_submitted"],
            )
        return {"status": "account_updated"}

    if parsed.kind != "payout" or parsed.status == "ignored":
        return {"status": "ignored"}

    # Dedupe layer: a replayed settlement webhook can't double-process.
    seen = await session.execute(
        select(PayoutEvent.id).where(
            PayoutEvent.provider == provider, PayoutEvent.event_id == parsed.event_id
        )
    )
    if seen.first() is not None:
        return {"status": "duplicate"}

    wd = await _locate(session, parsed)
    session.add(
        PayoutEvent(
            provider=provider,
            event_id=parsed.event_id,
            withdrawal_id=wd.id if wd else None,
            type=parsed.status,
        )
    )
    if wd is None:
        if parsed.account_id:
            # An investor's Stripe account paying its own balance out on Stripe's schedule.
            # Our ledger paid them when the transfer went through; only a failure needs them.
            if parsed.status == "failed":
                return await _connected_payout_failed(session, parsed)
            return {"status": "ignored"}
        await write_audit(
            session,
            action="withdrawal.webhook.unmatched",
            entity_type="withdrawal",
            entity_id=parsed.provider_payout_id,
            after={"status": parsed.status},
        )
        return {"status": "ignored_unknown_withdrawal"}

    # Status-transition guard under the row lock (exactly-once).
    locked = (
        await session.execute(
            select(Withdrawal)
            .where(Withdrawal.id == wd.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()

    if locked.provider == "stripe":
        return await _stripe_payout_outcome(session, locked, parsed)

    if parsed.status == "settled":
        if locked.status == "completed":
            return {"status": "already_completed"}
        if locked.status not in ("processing", "approved"):
            return {"status": "ignored_state"}
        await _complete(session, locked, action="withdrawal.completed")
        return {"status": "processed", "result": "completed"}

    # failed -> release funds (idempotent: only from a live state).
    if locked.status in ("processing", "approved") and parsed.status == "failed":
        return await _fail(session, locked, reason="payout failed")
    return {"status": "ignored_state"}


def _sent_message(wd: Withdrawal) -> str:
    if wd.provider != "stripe":
        return f"Your ${wd.amount} withdrawal has been paid out."
    net = wd.amount - wd.fee
    if wd.speed == "instant":
        return (
            f"Your ${wd.amount} withdrawal is on its way to your debit card: ${net} after the "
            "instant fee, usually within 30 minutes."
        )
    return (
        f"Your ${wd.amount} withdrawal was sent to your linked bank account through Stripe. "
        "Banks usually post it within 1-2 business days."
    )


async def _complete(session: AsyncSession, wd: Withdrawal, *, action: str) -> None:
    """The money has left the platform: clear the hold, tell the investor, audit."""
    wd.status = "completed"
    wd.completed_at = _utcnow()
    wd.updated_at = wd.completed_at
    await wallet_service.settle_withdrawal(
        session, user_id=wd.user_id, amount=wd.amount, reference_id=wd.id
    )
    await notification_service.notify(
        session,
        user_id=wd.user_id,
        type="withdrawal",
        title="Withdrawal sent",
        message=_sent_message(wd),
        email_category="security",
    )
    await write_audit(
        session,
        action=action,
        entity_type="withdrawal",
        entity_id=str(wd.id),
        after={"provider_payout_id": wd.provider_payout_id},
    )


def _failure_code(parsed) -> str | None:
    obj = ((parsed.raw or {}).get("data") or {}).get("object") or {}
    return obj.get("failure_code")


async def _stripe_payout_outcome(session: AsyncSession, wd: Withdrawal, parsed) -> dict:
    """How one of our instant payouts left the investor's Stripe account for their card.

    The transfer before it already made the money theirs, so nothing here moves money on our
    side: when the card payout fails, Stripe puts the funds back in the investor's Stripe
    balance, not ours, and crediting the wallet would pay them twice."""
    if wd.status not in ("processing", "completed"):
        return {"status": "ignored_state"}
    outcome = {"status": "already_completed"}
    if parsed.status == "failed" and wd.speed == "instant":
        wd.speed = "standard"
        wd.failure_reason = "Instant payout to the card failed; paid on the standard schedule."
        wd.updated_at = _utcnow()
        await notification_service.notify(
            session,
            user_id=wd.user_id,
            type="withdrawal",
            title="Instant payout did not go through",
            message=(
                "Your card could not take the instant payout, so Stripe put the money back in "
                "your Stripe account. Nothing is lost: Stripe pays it out on the standard "
                "schedule. If Stripe asks you to update your payout details, use Link bank "
                "account in your wallet."
            ),
            email_category="security",
        )
        await write_audit(
            session,
            action="withdrawal.instant_failed",
            entity_type="withdrawal",
            entity_id=str(wd.id),
            after={"payout": parsed.provider_payout_id, "failure_code": _failure_code(parsed)},
        )
        outcome = {"status": "processed", "result": "instant_failed"}
    if wd.status == "processing":  # submitted before a Stripe transfer counted as final
        await _complete(session, wd, action="withdrawal.completed")
        outcome = {"status": "processed", "result": "completed"}
    return outcome


async def _connected_payout_failed(session: AsyncSession, parsed) -> dict:
    """An investor's bank refused the payout Stripe made from their Stripe balance (account
    closed, wrong number...). The money waits in their Stripe account and Stripe blocks payouts
    to that bank until the details are fixed, so tell them how; our ledger does not change."""
    acct = (
        await session.execute(
            select(ConnectAccount).where(ConnectAccount.stripe_account_id == parsed.account_id)
        )
    ).scalar_one_or_none()
    if acct is None:
        await write_audit(
            session,
            action="withdrawal.webhook.unmatched",
            entity_type="withdrawal",
            entity_id=parsed.provider_payout_id,
            after={"status": parsed.status, "account": parsed.account_id},
        )
        return {"status": "ignored_unknown_withdrawal"}
    await notification_service.notify(
        session,
        user_id=acct.user_id,
        type="withdrawal",
        title="Your bank did not accept a payout",
        message=(
            "Stripe could not pay your linked bank account, so the money is back in your "
            "Stripe account. Nothing is lost. Update your bank details with Link bank "
            "account in your wallet and Stripe will pay it out again."
        ),
        email_category="security",
    )
    await write_audit(
        session,
        action="connect.payout_failed",
        entity_type="connect_account",
        entity_id=str(acct.id),
        after={"payout": parsed.provider_payout_id, "failure_code": _failure_code(parsed)},
    )
    return {"status": "processed", "result": "bank_payout_failed"}


async def _fail(session: AsyncSession, wd: Withdrawal, *, reason: str) -> dict:
    wd.status = "failed"
    wd.failure_reason = reason
    await wallet_service.release_hold(
        session, user_id=wd.user_id, amount=wd.amount, reference_id=wd.id, reason=reason
    )
    await notification_service.notify(
        session,
        user_id=wd.user_id,
        type="withdrawal",
        title="Withdrawal returned",
        message=f"Your ${wd.amount} withdrawal could not be sent and was returned to your wallet.",
    )
    await write_audit(
        session, action="withdrawal.failed", entity_type="withdrawal", entity_id=str(wd.id)
    )
    return {"status": "processed", "result": "failed"}


async def _locate(session: AsyncSession, parsed) -> Withdrawal | None:
    wd = None
    if parsed.withdrawal_id:
        try:
            wid = uuid.UUID(str(parsed.withdrawal_id))
        except ValueError:
            wid = None
        if wid is not None:
            wd = await session.get(Withdrawal, wid)
    if wd is None and parsed.provider_payout_id:
        wd = (
            await session.execute(
                select(Withdrawal).where(Withdrawal.provider_payout_id == parsed.provider_payout_id)
            )
        ).scalar_one_or_none()
    # A payout reported by one investor's Stripe account only ever belongs to their own
    # withdrawal, whatever its metadata says.
    if wd is not None and parsed.account_id:
        dest = wd.destination if isinstance(wd.destination, dict) else {}
        if dest.get("connect_account_id") != parsed.account_id:
            return None
    return wd


# --- reconciliation sweep -------------------------------------------------- #
async def reconcile_processing(session: AsyncSession, *, now: dt.datetime | None = None) -> int:
    """Safety net: for withdrawals stuck in ``processing`` past the window, re-query the
    provider and settle/fail accordingly (the webhook may have been missed)."""
    cutoff = (now or _utcnow()) - RECONCILE_AFTER
    rows = (
        (
            await session.execute(
                select(Withdrawal).where(
                    Withdrawal.status == "processing", Withdrawal.updated_at < cutoff
                )
            )
        )
        .scalars()
        .all()
    )
    settled = 0
    for wd in rows:
        if not wd.provider_payout_id:
            continue
        if wd.provider == "stripe":
            state = await stripe_gateway.get_payout_status(wd.provider_payout_id)
        else:
            state = await nowpayments_gateway.get_payout_status(wd.provider_payout_id)
        locked = (
            await session.execute(
                select(Withdrawal).where(Withdrawal.id == wd.id).with_for_update()
            )
        ).scalar_one()
        if locked.status != "processing":
            continue
        if state == "settled":
            await _complete(session, locked, action="withdrawal.reconciled_completed")
            settled += 1
        elif state == "failed":
            await _fail(session, locked, reason="reconcile: provider reported failed")
            settled += 1
    return settled


# --- reads ----------------------------------------------------------------- #
async def list_my_withdrawals(session: AsyncSession, user_id: uuid.UUID) -> list[Withdrawal]:
    res = await session.execute(
        select(Withdrawal)
        .where(Withdrawal.user_id == user_id)
        .order_by(Withdrawal.created_at.desc())
    )
    return list(res.scalars().all())


def _result(wd: Withdrawal) -> dict:
    return {
        "withdrawal_id": wd.id,
        "amount": str(wd.amount),
        "method": wd.method,
        "status": wd.status,
        "speed": wd.speed,
        "fee": str(wd.fee),
        "net_amount": str(wd.amount - wd.fee),
        "created_at": wd.created_at.isoformat() if wd.created_at else None,
        "reference": wd.reference,
        "destination_label": wd.destination_label,
        "provider": wd.provider,
    }
