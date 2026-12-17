"""Operational cases (Batch F, client doc §10, §12, §33): the platform opens an internal
ticket by itself when something needs a person — ledger drift found by the nightly
reconciliation, a bank-transfer claim nobody confirmed, a withdrawal nobody paid.

Cases are ``support_tickets`` rows with ``kind = 'ops_case'`` (no user, staff-only). Each
trigger has a stable ``context.case_key``; while a case with that key is open nothing is
opened again, so the hourly sweep never floods the queue. Closing the case (from the admin
panel) re-arms it. Admins are notified in-app once per new case and the support inbox gets
one email per sweep with the new cases.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.config import get_settings
from app.models import (
    EmailOutbox,
    InstallmentPayment,
    InstallmentPlan,
    Investment,
    Payment,
    SupportTicket,
    SupportTicketMessage,
    Transaction,
    UserRole,
    Withdrawal,
)
from app.models.base import InvestmentStatus
from app.services import (
    manual_deposit_service,
    notification_service,
    payment_service,
    reconciliation_service,
    settings_service,
    withdrawal_service,
)

OPEN = ("open", "in_progress", "waiting_user")

# DF-16: the record a case is about, from the id its context keeps (as in alembic/0062)
_LINKS = (
    ("payment_id", "payment"),
    ("withdrawal_id", "withdrawal"),
    ("installment_payment_id", "installment_payment"),
)
# the new cases look back this far only: the first sweep after release does not flood the queue
# with old, long-settled rows (a failed payout's money is already back in the wallet)
LOOKBACK_DAYS = 30
# a succeeded payment is judged once it is this old (``payments.updated_at`` is never kept up
# to date, so ages count from ``created_at``; a slow crypto invoice gets the longer window)
UNLINKED_PAYMENT_DAYS = 90
UNLINKED_PAYMENT_SETTLE = dt.timedelta(hours=1)


def link_of(context: dict[str, Any]) -> tuple[str | None, uuid.UUID | None, str | None]:
    """(linked_type, linked_id, linked_ref) of a case, from its context."""
    for key, kind in _LINKS:
        if context.get(key):
            try:
                return kind, uuid.UUID(str(context[key])), None
            except ValueError:
                continue
    if context.get("check"):
        return "reconciliation_check", None, str(context["check"])
    return None, None, None


async def _open_keys(session: AsyncSession) -> set[str]:
    rows = (
        await session.execute(
            select(SupportTicket.context).where(
                SupportTicket.kind == "ops_case", SupportTicket.status.in_(OPEN)
            )
        )
    ).all()
    return {str((r[0] or {}).get("case_key")) for r in rows}


async def _open_case(
    session: AsyncSession,
    *,
    case_key: str,
    category: str,
    priority: str,
    subject: str,
    summary: str,
    context: dict[str, Any],
) -> SupportTicket:
    linked_type, linked_id, linked_ref = link_of(context)
    ticket = SupportTicket(
        kind="ops_case",
        linked_type=linked_type,
        linked_id=linked_id,
        linked_ref=linked_ref,
        user_id=None,
        category=category,
        priority=priority,
        status="open",
        subject=subject,
        summary=summary,
        context={**context, "case_key": case_key},
        source="system",
    )
    session.add(ticket)
    await session.flush()
    await session.refresh(ticket)
    await write_audit(
        session,
        action="ops_case.opened",
        entity_type="support_ticket",
        entity_id=str(ticket.id),
        actor_id=None,
        after={"ticket_no": ticket.ticket_no, "case_key": case_key, "category": category},
    )
    return ticket


async def stale_hours(session: AsyncSession) -> int:
    return int(await settings_service.get_setting(session, "ops_stale_hours") or 48)


async def card_payment_stale_hours(session: AsyncSession) -> int:
    """Hours a CARD payment may stay pending before a case is opened. Stripe expires an unpaid
    checkout after 24 hours and the lookup then marks the payment failed, so one still pending
    past that means the lookup itself cannot reach Stripe (key permissions, outage) — never
    merely a member who closed the checkout page."""
    return int(await settings_service.get_setting(session, "ops_payment_stale_hours") or 25)


async def _payment_case_keys(session: AsyncSession, prefix: str = "provider_payment:") -> set[str]:
    """Every case of a kind ever opened, open or closed: a payment (or a failed payout, a late
    installment...) gets ONE case. Once staff close it the hourly sweep does not open it again."""
    rows = (
        await session.execute(
            select(SupportTicket.context).where(
                SupportTicket.kind == "ops_case",
                SupportTicket.context["case_key"].astext.like(f"{prefix}%"),
            )
        )
    ).all()
    return {str((r[0] or {}).get("case_key")) for r in rows}


async def sweep(session: AsyncSession, *, now: dt.datetime | None = None) -> dict[str, Any]:
    """One idempotent pass: reconciliation drift + stale bank claims + stale withdrawals."""
    now = now or dt.datetime.now(dt.UTC)
    open_keys = await _open_keys(session)
    new: list[SupportTicket] = []
    hours = await stale_hours(session)
    cutoff = now - dt.timedelta(hours=hours)

    # 1) ledger drift -> one case per failing check
    report = await reconciliation_service.run(session)
    for check in report["checks"]:
        if not check["drift_count"]:
            continue
        key = f"reconciliation:{check['name']}"
        if key in open_keys:
            continue
        samples = "; ".join(
            ", ".join(f"{k}={v}" for k, v in s.items()) for s in check["samples"][:5]
        )
        new.append(
            await _open_case(
                session,
                case_key=key,
                category="reconciliation",
                priority="high",
                subject=f"Ledger drift: {check['name']} ({check['drift_count']} row(s))",
                summary=(
                    f"The nightly reconciliation found {check['drift_count']} row(s) failing the "
                    f"'{check['name']}' check. Samples: {samples or 'none'}. Nothing was "
                    "changed automatically; investigate in the admin panel."
                ),
                context={"check": check["name"], "drift_count": check["drift_count"]},
            )
        )
        open_keys.add(key)

    # 2) bank-transfer claims nobody confirmed or rejected
    for payment, _email in await manual_deposit_service.list_pending_for_admin(session):
        if payment.created_at > cutoff:
            continue
        key = f"bank_claim:{payment.id}"
        if key in open_keys:
            continue
        age = round((now - payment.created_at).total_seconds() / 3600)
        ref = manual_deposit_service.claim_reference(payment) or "none given"
        new.append(
            await _open_case(
                session,
                case_key=key,
                category="payments",
                priority="normal",
                subject=f"Bank transfer claim unconfirmed for {age}h",
                summary=(
                    f"A bank-transfer deposit claim of {payment.amount} {payment.currency} "
                    f"(reference {ref}) has been pending for {age} hours. Confirm or reject it "
                    "under Bank Deposit Claims."
                ),
                context={"payment_id": str(payment.id), "age_hours": age},
            )
        )
        open_keys.add(key)

    # 3) withdrawals waiting for a payout (in review, or approved but never sent)
    for w, _email in await withdrawal_service.list_awaiting_payout(session):
        if w.created_at > cutoff:
            continue
        key = f"withdrawal:{w.id}"
        if key in open_keys:
            continue
        age = round((now - w.created_at).total_seconds() / 3600)
        new.append(
            await _open_case(
                session,
                case_key=key,
                category="withdrawals",
                priority="high",
                subject=f"Withdrawal unpaid for {age}h",
                summary=(
                    f"A {w.method} withdrawal of {w.amount} has been waiting for {age} hours. "
                    "The member's funds are on hold: mark it paid or reject it under Withdrawals."
                ),
                context={"withdrawal_id": str(w.id), "age_hours": age},
            )
        )
        open_keys.add(key)

    # 4) card / crypto payments no webhook settled. The Stripe lookup settles or fails every
    #    card payment it can (an unpaid checkout expires after 24 h and is then marked failed),
    #    so a card payment still pending past ``card_payment_stale_hours`` means the lookup
    #    cannot reach Stripe — a real problem. Crypto is not looked up: an invoice still
    #    pending after ``ops_stale_hours`` is usually abandoned, so its case is low-key. One
    #    case per payment, ever: a closed case is not reopened.
    await payment_service.reconcile_pending(session, now=now)
    card_cutoff = now - dt.timedelta(hours=await card_payment_stale_hours(session))
    seen_keys = await _payment_case_keys(session)
    stuck = (
        (
            await session.execute(
                select(Payment)
                .where(
                    Payment.status == "pending",
                    Payment.provider.in_(payment_service.WEBHOOK_PROVIDERS),
                    # the younger of the two thresholds; each provider's own one is applied below
                    Payment.created_at <= max(card_cutoff, cutoff),
                    Payment.created_at >= now - payment_service.SYNC_MAX_AGE,
                )
                .order_by(Payment.created_at)
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    for payment in stuck:
        key = f"provider_payment:{payment.id}"
        if key in seen_keys:
            continue
        card = payment.provider == "stripe"
        if card and payment.created_at > card_cutoff:
            continue
        if not card and payment.created_at > cutoff:
            continue
        age = round((now - payment.created_at).total_seconds() / 3600)
        what = {"investment": "purchase", "installment": "down payment"}.get(
            payment.purpose, "deposit"
        )
        ref = payment.provider_payment_id or "none"
        if card:
            subject = f"Card {what} still pending {age}h after checkout"
            summary = (
                f"A card {what} of {payment.amount} {payment.currency} (Stripe checkout {ref}) "
                f"is still pending {age} hours after it started, although Stripe expires an "
                "unpaid checkout after 24 hours: the platform could not get its outcome from "
                "Stripe. Check that the Stripe key can read Checkout Sessions and that the "
                "deposits webhook delivers, then press 'Check with Stripe' on it under Payments."
            )
        else:
            subject = f"Crypto {what} invoice pending for {age}h"
            summary = (
                f"A crypto {what} of {payment.amount} {payment.currency} (NOWPayments invoice "
                f"{ref}) has been pending for {age} hours. Most are simply abandoned invoices: "
                "if the member did not pay, close this case. If they say they paid, find the "
                "payment in the NOWPayments dashboard and check its IPN deliveries."
            )
        new.append(
            await _open_case(
                session,
                case_key=key,
                category="payments",
                priority="high" if card else "normal",
                subject=subject,
                summary=summary,
                context={
                    "payment_id": str(payment.id),
                    "provider": payment.provider,
                    "provider_payment_id": payment.provider_payment_id,
                    "age_hours": age,
                },
            )
        )
        seen_keys.add(key)

    new += await _late_installments(session, now=now, hours=hours)
    new += await _failed_payouts(session, now=now)
    new += await _unlinked_payments(session, now=now)

    await _announce(session, new)
    return {
        "opened": len(new),
        "drift_checks_failing": sum(1 for c in report["checks"] if c["drift_count"]),
        "stale_hours": hours,
    }


async def _late_installments(
    session: AsyncSession, *, now: dt.datetime, hours: int
) -> list[SupportTicket]:
    """DF-16: an installment of an active plan still unpaid ``ops_stale_hours`` after its due
    day (due in the last ``LOOKBACK_DAYS`` days). One case per installment, ever."""
    seen = await _payment_case_keys(session, "installment:")
    cutoff = (now - dt.timedelta(hours=hours)).date()
    oldest = now.date() - dt.timedelta(days=LOOKBACK_DAYS)
    rows = (
        await session.execute(
            select(InstallmentPayment, InstallmentPlan)
            .join(InstallmentPlan, InstallmentPlan.id == InstallmentPayment.plan_id)
            .where(
                InstallmentPlan.status == "active",
                InstallmentPayment.status != "paid",
                InstallmentPayment.due_date < cutoff,
                InstallmentPayment.due_date >= oldest,
            )
            .order_by(InstallmentPayment.due_date)
        )
    ).all()
    new: list[SupportTicket] = []
    for pay, plan in rows:
        key = f"installment:{pay.id}"
        if key in seen:
            continue
        days = (now.date() - pay.due_date).days
        new.append(
            await _open_case(
                session,
                case_key=key,
                category="installments",
                priority="normal",
                subject=f"Installment {days} day(s) overdue",
                summary=(
                    f"Installment {pay.seq} of plan {plan.id} ({pay.total_amount} USD, due "
                    f"{pay.due_date.isoformat()}) is still unpaid. Follow it up with the "
                    "member under Installment Plans."
                ),
                context={
                    "installment_payment_id": str(pay.id),
                    "plan_id": str(plan.id),
                    "days_overdue": days,
                },
            )
        )
        seen.add(key)
    return new


async def _failed_payouts(session: AsyncSession, *, now: dt.datetime) -> list[SupportTicket]:
    """DF-16: a withdrawal the payout provider failed (in the last ``LOOKBACK_DAYS`` days). Its
    money went back to the wallet; the case is for the payout path itself. A withdrawal the team
    marked failed by hand (``reviewed_by`` set) is their own decision and opens nothing. One
    case per withdrawal, ever."""
    seen = await _payment_case_keys(session, "payout_failed:")
    rows = (
        (
            await session.execute(
                select(Withdrawal)
                .where(
                    Withdrawal.status == "failed",
                    Withdrawal.reviewed_by.is_(None),
                    Withdrawal.updated_at >= now - dt.timedelta(days=LOOKBACK_DAYS),
                )
                .order_by(Withdrawal.created_at)
            )
        )
        .scalars()
        .all()
    )
    new: list[SupportTicket] = []
    for w in rows:
        key = f"payout_failed:{w.id}"
        if key in seen:
            continue
        new.append(
            await _open_case(
                session,
                case_key=key,
                category="withdrawals",
                priority="normal",
                subject="Withdrawal payout failed",
                summary=(
                    f"The {w.provider} {w.method} payout of withdrawal {w.reference or w.id} "
                    f"({w.amount} USD) failed"
                    f"{': ' + w.failure_reason if w.failure_reason else ''}. The money is back in "
                    "the member's wallet; check the payout path and the member's details."
                ),
                context={"withdrawal_id": str(w.id), "status": w.status},
            )
        )
        seen.add(key)
    return new


async def _unlinked_payments(session: AsyncSession, *, now: dt.datetime) -> list[SupportTicket]:
    """DF-16: a payment that succeeded but left no result: no wallet entry of its own (a deposit,
    a refund), no investment it paid for, no installment plan it started (and still running or
    done). Payments made in the last ``UNLINKED_PAYMENT_DAYS`` days and at least an hour old.
    One case each, ever."""
    seen = await _payment_case_keys(session, "payment_unlinked:")
    credited = select(Transaction.id).where(
        Transaction.source_type == "payment", Transaction.source_id == Payment.id
    )
    bought = select(Investment.id).where(
        Investment.id == Payment.related_investment_id,
        Investment.status.in_(
            (InvestmentStatus.confirmed, InvestmentStatus.active, InvestmentStatus.completed)
        ),
    )
    started = select(InstallmentPlan.id).where(
        InstallmentPlan.id == Payment.related_plan_id,
        InstallmentPlan.status.in_(("active", "completed")),
    )
    rows = (
        (
            await session.execute(
                select(Payment)
                .where(
                    Payment.status == "succeeded",
                    Payment.created_at >= now - dt.timedelta(days=UNLINKED_PAYMENT_DAYS),
                    Payment.created_at < now - UNLINKED_PAYMENT_SETTLE,
                    ~credited.exists(),
                    ~bought.exists(),
                    ~started.exists(),
                )
                .order_by(Payment.created_at)
            )
        )
        .scalars()
        .all()
    )
    new: list[SupportTicket] = []
    for p in rows:
        key = f"payment_unlinked:{p.id}"
        if key in seen:
            continue
        new.append(
            await _open_case(
                session,
                case_key=key,
                category="payments",
                priority="high",
                subject="Payment received but not applied",
                summary=(
                    f"A {p.provider} {p.purpose} payment of {p.amount_captured or p.amount} "
                    f"{p.currency} succeeded but credited no wallet, bought nothing and started "
                    "no plan. Check it under Payments before the member asks."
                ),
                context={"payment_id": str(p.id), "purpose": p.purpose},
            )
        )
        seen.add(key)
    return new


async def _announce(session: AsyncSession, new: list[SupportTicket]) -> None:
    """Tell the admins (in-app) and the support inbox (one email) about newly opened cases."""
    if not new:
        return
    admins = [
        r[0]
        for r in (
            await session.execute(select(UserRole.user_id).where(UserRole.role == "admin"))
        ).all()
    ]
    lines = [f"{t.ticket_no} · {t.subject}" for t in new]
    for admin_id in admins:
        await notification_service.notify(
            session,
            user_id=admin_id,
            type="ops_case",
            title=f"{len(new)} new operational case(s)",
            message="\n".join(lines[:10]),
        )
    inbox = get_settings().support_inbox_email
    if inbox:
        session.add(
            EmailOutbox(
                user_id=None,
                to_email=inbox,
                subject=f"[Ops] {len(new)} new case(s) need a person",
                body="\n".join(lines),
                category="support",
                status="pending",
            )
        )
    await session.flush()


async def open_payment_review(
    session: AsyncSession, *, payment: Payment, subject: str, summary: str
) -> bool:
    """A payment that needs a person NOW (money arrived that the platform cannot value): one
    case per payment, ever, under the same key the hourly sweep uses, so the sweep does not
    open a second one. False when the payment already has its case."""
    key = f"provider_payment:{payment.id}"
    if key in await _payment_case_keys(session):
        return False
    ticket = await _open_case(
        session,
        case_key=key,
        category="payments",
        priority="high",
        subject=subject,
        summary=summary,
        context={
            "payment_id": str(payment.id),
            "provider": payment.provider,
            "provider_payment_id": payment.provider_payment_id,
        },
    )
    await _announce(session, [ticket])
    return True


async def settle_payment_review(session: AsyncSession, *, payment: Payment, note: str) -> bool:
    """The payment a case is open for settled by itself: say so on the case (a staff-only
    note) and resolve it, so nobody credits the member a second time by hand. False when the
    payment has no open case."""
    ticket = (
        await session.execute(
            select(SupportTicket)
            .where(
                SupportTicket.kind == "ops_case",
                SupportTicket.status.in_(OPEN),
                SupportTicket.context["case_key"].astext == f"provider_payment:{payment.id}",
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if ticket is None:
        return False
    session.add(
        SupportTicketMessage(ticket_id=ticket.id, author_type="system", body=note, internal=True)
    )
    now = dt.datetime.now(dt.UTC)
    ticket.status = "resolved"
    ticket.updated_at = now
    ticket.resolved_at = now
    await write_audit(
        session,
        action="ops_case.resolved",
        entity_type="support_ticket",
        entity_id=str(ticket.id),
        actor_id=None,
        after={"ticket_no": ticket.ticket_no, "by": "payment_settled"},
    )
    await session.flush()
    return True
