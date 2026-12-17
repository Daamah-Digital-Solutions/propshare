"""S-11: an investor's file in the Control Center, the remaining tabs (P3-3).

* Certificates (REQ-030): every certificate issued to them, valid, replaced or revoked.
* Exit requests (REQ-030): units they put up for sale on the secondary market and their requests
  to the liquidity provider, with what sold and what they got.
* Wallet (REQ-030): the balance and every wallet entry, newest first.
* Transfers, gifts and family (REQ-030): what they sent and received, and the moves inside their
  family group.
* Bank accounts and withdrawals (REQ-031, REQ-032): each saved account and how often it was used,
  and every withdrawal with the account it went to, its bank reference and its dates. The trace
  the client asked for (WD- -> the withdrawal -> the file -> the account used) ends here.
* Support (REQ-030): their tickets.
* Audit: what they did, and what was done to their account and their records.

Each tab asks for the investor file's area (parties) and, where it shows money or another team's
work, that area too: the wallet and the withdrawals need finance, the tickets support, and the
audit tab audit. Names, contact and bank details are shown as the person's role sees them.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import Text, and_, any_, bindparam, func, or_, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    FamilyGroup,
    FamilyMember,
    FamilyMemberBankAccount,
    FamilyTransfer,
    Investment,
    KycVerification,
    SecondaryListing,
    Transaction,
    UserRole,
    Wallet,
)
from app.models.certificates import InvestmentCertificate
from app.models.compliance import AuditLog
from app.models.estate import EstateBeneficiary, EstateEvent, EstateTransfer
from app.models.gifting import ScheduledGift
from app.models.identity import User
from app.models.installments import InstallmentPayment, InstallmentPlan
from app.models.liquidity import LpExitRequest, LpPosition
from app.models.payments import Payment, SukukCertificate
from app.models.payout_methods import UserBankAccount, UserCryptoWallet
from app.models.secondary import SecondaryTrade
from app.models.support import SupportTicket, SupportTicketMessage
from app.models.transfers import Transfer
from app.models.withdrawals import ConnectAccount, Withdrawal
from app.services.control import audit_view
from app.services.control.access import BANK, PERSONAL, Staff
from app.services.control.investor_file import _investor, _iso, _money, _titles
from app.services.control.sql import among

LIST_MAX = 200  # newest first; the total says when there are more

# a transfer's wallet entries name the other side: "Transfer TR-x from <sender>" and
# "Transfer TR-x to <recipient name or email>"
_PARTY = re.compile(r"^(Transfer \S+ (?:from|to) )(.+)$")
# what an entry names when the other side has no name (not a person: never hidden)
_NO_NAME = {"a Capimax PropShare member", "a family member"}


def _people(staff: Staff, users: dict[uuid.UUID, User], uid: uuid.UUID | None) -> dict | None:
    u = users.get(uid) if uid else None
    if u is None:
        return None
    return {
        "id": str(u.id),
        "name": staff.show(u.full_name, PERSONAL),
        "email": staff.show(u.email, PERSONAL, "email"),
    }


async def _users(session: AsyncSession, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, User]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u for u in await session.scalars(select(User).where(among(User.id, ids)))}


def bank_label(staff: Staff, b: UserBankAccount) -> str:
    """A saved bank account as staff see it: its name and its number (hidden for a role that
    does not see bank data)."""
    number = staff.show(b.iban or b.account_number, BANK)
    return " · ".join(x for x in (b.label or b.bank_name, number) if x)


def crypto_label(staff: Staff, c: UserCryptoWallet) -> str:
    return " · ".join(x for x in (c.label or c.network, staff.show(c.address, BANK)) if x)


# --------------------------------------------------------------------------- certificates
async def certificates(session: AsyncSession, staff: Staff, investor_id: str) -> dict[str, Any]:
    u = await _investor(session, staff, investor_id)
    rows = list(
        await session.scalars(
            select(InvestmentCertificate)
            .where(InvestmentCertificate.user_id == u.id)
            .order_by(InvestmentCertificate.issued_at.desc(), InvestmentCertificate.id.desc())
        )
    )
    return {
        "valid": sum(1 for c in rows if c.status == "valid"),
        "certificates": [
            {
                "id": str(c.id),
                "number": c.number,
                "property_id": str(c.property_id),
                "property_title": c.property_title,
                "units": c.units,
                "ownership": c.ownership,
                "unit_price": _money(c.unit_price),
                "value": _money(c.value),
                "status": c.status,
                "payment_status": c.payment_status,
                "source": c.source_type,
                "issued_at": _iso(c.issued_at),
                "superseded_at": _iso(c.superseded_at),
                "revoked_at": _iso(c.revoked_at),
                "revocation_reason": c.revocation_reason,
                "verifications": c.verification_count,
                "last_verified_at": _iso(c.last_verified_at),
            }
            for c in rows
        ],
    }


# --------------------------------------------------------------------------- exits
async def exits(session: AsyncSession, staff: Staff, investor_id: str) -> dict[str, Any]:
    u = await _investor(session, staff, investor_id)
    listings = list(
        await session.scalars(
            select(SecondaryListing)
            .where(SecondaryListing.seller_id == u.id)
            .order_by(SecondaryListing.created_at.desc())
            .limit(LIST_MAX)
        )
    )
    # a listing made from a purchase may carry only the purchase
    inv_ids = {x.investment_id for x in listings if x.property_id is None and x.investment_id}
    inv_prop: dict[uuid.UUID, uuid.UUID] = {}
    if inv_ids:
        inv_prop = dict(
            (
                await session.execute(
                    select(Investment.id, Investment.property_id).where(
                        among(Investment.id, inv_ids)
                    )
                )
            ).all()
        )
    lp = list(
        await session.scalars(
            select(LpExitRequest)
            .where(LpExitRequest.seller_id == u.id)
            .order_by(LpExitRequest.created_at.desc())
            .limit(LIST_MAX)
        )
    )

    def prop_of(x: SecondaryListing) -> uuid.UUID | None:
        return x.property_id or inv_prop.get(x.investment_id)  # type: ignore[arg-type]

    props = await _titles(session, {prop_of(x) for x in listings} | {r.property_id for r in lp})

    def title(pid: uuid.UUID | None) -> str | None:
        return props[pid].title if pid in props else None

    return {
        "listings": [
            {
                "id": str(x.id),
                "property_id": str(prop_of(x)) if prop_of(x) else None,
                "property_title": title(prop_of(x)),
                "plan": x.plan_id is not None,
                "units": x.units_for_sale,
                "sold": x.units_for_sale - x.units_remaining,
                "price_per_unit": _money(x.price_per_unit),
                "status": x.status,
                "created_at": _iso(x.created_at),
                "sold_at": _iso(x.sold_at),
                "cancelled_at": _iso(x.cancelled_at),
            }
            for x in listings
        ],
        "liquidity_requests": [
            {
                "id": str(r.id),
                "property_id": str(r.property_id),
                "property_title": title(r.property_id),
                "plan": r.plan_id is not None,
                "units": r.units,
                "filled": r.units - r.units_remaining,
                "gross": _money(r.gross),
                "liquidity_fee": _money(r.liquidity_fee),
                "seller_net": _money(r.seller_net),
                "status": r.status,
                "created_at": _iso(r.created_at),
                "expires_at": _iso(r.expires_at),
                "filled_at": _iso(r.filled_at),
                "cancelled_at": _iso(r.cancelled_at),
            }
            for r in lp
        ],
    }


# --------------------------------------------------------------------------- wallet
def _description(staff: Staff, text: str | None) -> str | None:
    """A wallet entry's words, with the other party's name hidden from a role that does not see
    personal data (a transfer names its sender)."""
    if not text or PERSONAL in staff.sees:
        return text
    m = _PARTY.match(text)
    if m:
        who = m.group(2)
        if who in _NO_NAME:
            return text
        return m.group(1) + str(staff.show(who, PERSONAL, "email" if "@" in who else "text"))
    return audit_view.masked(staff, text)


async def wallet(session: AsyncSession, staff: Staff, investor_id: str) -> dict[str, Any]:
    u = await _investor(session, staff, investor_id)
    staff.require("finance")
    w = await session.scalar(select(Wallet).where(Wallet.user_id == u.id))
    total = await session.scalar(
        select(func.count(Transaction.id)).where(Transaction.user_id == u.id)
    )
    rows = list(
        await session.scalars(
            select(Transaction)
            .where(Transaction.user_id == u.id)
            .order_by(Transaction.created_at.desc(), Transaction.id.desc())
            .limit(LIST_MAX)
        )
    )
    return {
        "wallet": None
        if w is None
        else {
            "balance": _money(w.balance),
            "pending": _money(w.pending_balance),
            "invested": _money(w.total_invested),
            "returns": _money(w.total_returns),
        },
        "total": int(total or 0),
        "entries": [
            {
                "id": str(t.id),
                "at": _iso(t.created_at),
                "type": str(t.type.value if hasattr(t.type, "value") else t.type),
                "amount": _money(t.amount),
                "status": t.status,
                "method": None
                if t.payment_method is None
                else str(getattr(t.payment_method, "value", t.payment_method)),
                "description": _description(staff, t.description),
                "source_type": t.source_type,
                "source_id": str(t.source_id) if t.source_id else None,
            }
            for t in rows
        ],
    }


# --------------------------------------------------------------------------- transfers
async def transfers(session: AsyncSession, staff: Staff, investor_id: str) -> dict[str, Any]:
    u = await _investor(session, staff, investor_id)
    sent_or_got = list(
        await session.scalars(
            select(Transfer)
            .where(or_(Transfer.sender_id == u.id, Transfer.recipient_id == u.id))
            .order_by(Transfer.created_at.desc())
            .limit(LIST_MAX)
        )
    )
    gifts = list(
        await session.scalars(
            select(ScheduledGift)
            .where(or_(ScheduledGift.giver_id == u.id, ScheduledGift.recipient_user_id == u.id))
            .order_by(ScheduledGift.scheduled_for.desc(), ScheduledGift.created_at.desc())
            .limit(LIST_MAX)
        )
    )
    groups = list(
        await session.scalars(
            select(FamilyGroup).where(
                or_(
                    FamilyGroup.owner_id == u.id,
                    FamilyGroup.id.in_(
                        select(FamilyMember.family_group_id).where(FamilyMember.user_id == u.id)
                    ),
                )
            )
        )
    )
    gids = [g.id for g in groups]
    members: dict[uuid.UUID, FamilyMember] = {}
    moves: list[FamilyTransfer] = []
    if gids:
        members = {
            m.id: m
            for m in await session.scalars(
                select(FamilyMember).where(among(FamilyMember.family_group_id, gids))
            )
        }
        moves = list(
            await session.scalars(
                select(FamilyTransfer)
                .where(among(FamilyTransfer.family_group_id, gids))
                .order_by(FamilyTransfer.created_at.desc())
                .limit(LIST_MAX)
            )
        )
    users = await _users(
        session,
        {t.sender_id for t in sent_or_got}
        | {t.recipient_id for t in sent_or_got}
        | {g.giver_id for g in gifts}
        | {g.recipient_user_id for g in gifts},
    )
    props = await _titles(
        session,
        {g.property_id for g in gifts if g.property_id}
        | {m.property_id for m in moves if m.property_id},
    )

    def title(pid: uuid.UUID | None) -> str | None:
        return props[pid].title if pid in props else None

    def other_of_transfer(t: Transfer) -> dict | None:
        if t.sender_id == u.id:
            who = _people(staff, users, t.recipient_id)
            return who or {
                "id": None,
                "name": staff.show(t.recipient_name, PERSONAL),
                "email": staff.show(t.recipient_email, PERSONAL, "email"),
            }
        return _people(staff, users, t.sender_id)

    def other_of_gift(g: ScheduledGift) -> dict | None:
        if g.giver_id == u.id:
            who = _people(staff, users, g.recipient_user_id)
            return who or {
                "id": None,
                "name": staff.show(g.recipient_name, PERSONAL),
                "email": staff.show(g.recipient_email, PERSONAL, "email"),
            }
        return _people(staff, users, g.giver_id)

    owners = await _users(session, {g.owner_id for g in groups})
    group_owner = {g.id: g.owner_id for g in groups}

    def member(mid: uuid.UUID | None, gid: uuid.UUID | None = None) -> str | None:
        if mid is None and gid is not None:  # a move from the group's owner
            who = _people(staff, owners, group_owner.get(gid))
            return (who or {}).get("name") or (who or {}).get("email")
        m = members.get(mid) if mid else None
        return staff.show(m.name, PERSONAL) if m else None

    return {
        "transfers": [
            {
                "id": str(t.id),
                "reference": t.reference,
                "direction": "sent" if t.sender_id == u.id else "received",
                "other": other_of_transfer(t),
                "asset": t.asset,
                "property_title": t.property_title,
                "units": t.units,
                "amount": _money(t.amount),
                "fee": _money(t.fee),
                "status": t.status,
                "deliver_on": _iso(t.deliver_on),
                "delivered_at": _iso(t.delivered_at),
                "closed_reason": t.closed_reason,
                "created_at": _iso(t.created_at),
            }
            for t in sent_or_got
        ],
        "gifts": [
            {
                "id": str(g.id),
                "direction": "sent" if g.giver_id == u.id else "received",
                "other": other_of_gift(g),
                "asset": g.asset_type,
                "property_title": title(g.property_id),
                "units": g.units,
                "amount": _money(g.amount) if g.amount is not None else None,
                "occasion": g.occasion,
                "scheduled_for": _iso(g.scheduled_for),
                "recurring": g.recurring,
                "status": g.status,
                "executed_at": _iso(g.executed_at),
                "failure_reason": g.failure_reason,
            }
            for g in gifts
        ],
        "family": [
            {
                "id": str(g.id),
                "name": staff.show(g.name, PERSONAL),
                "owner": g.owner_id == u.id,
                "members": sum(1 for m in members.values() if m.family_group_id == g.id),
            }
            for g in groups
        ],
        "family_moves": [
            {
                "id": str(m.id),
                "from": member(m.from_member_id, m.family_group_id),
                "to": member(m.to_member_id),
                "property_title": title(m.property_id),
                "units": m.units,
                "fee": _money(m.transfer_fee),
                "status": m.status,
                "created_at": _iso(m.created_at),
            }
            for m in moves
        ],
    }


# --------------------------------------------------------------------------- bank + withdrawals
async def payouts(
    session: AsyncSession, staff: Staff, investor_id: str, withdrawal: str | None = None
) -> dict[str, Any]:
    """``withdrawal``: one a search opened the file at; included even when older than the
    newest shown, so the trace (WD- -> the account it went to) always lands on it."""
    u = await _investor(session, staff, investor_id)
    staff.require("finance")
    banks = list(
        await session.scalars(
            select(UserBankAccount)
            .where(UserBankAccount.user_id == u.id)
            .order_by(UserBankAccount.created_at)
        )
    )
    wallets = list(
        await session.scalars(
            select(UserCryptoWallet)
            .where(UserCryptoWallet.user_id == u.id)
            .order_by(UserCryptoWallet.created_at)
        )
    )
    connect = await session.scalar(select(ConnectAccount).where(ConnectAccount.user_id == u.id))
    total = await session.scalar(
        select(func.count(Withdrawal.id)).where(Withdrawal.user_id == u.id)
    )
    wds = list(
        await session.scalars(
            select(Withdrawal)
            .where(Withdrawal.user_id == u.id)
            .order_by(Withdrawal.created_at.desc(), Withdrawal.id.desc())
            .limit(LIST_MAX)
        )
    )
    if withdrawal and not any(str(w.id) == withdrawal for w in wds):
        try:
            asked = await session.get(Withdrawal, uuid.UUID(withdrawal))
        except ValueError:
            asked = None
        if asked is not None and asked.user_id == u.id:
            wds.append(asked)
    # how often, and when last, each saved account was paid to (over all withdrawals, not the page)
    used: dict[uuid.UUID, tuple[int, Any]] = {}
    for col in (Withdrawal.bank_account_id, Withdrawal.crypto_wallet_id):
        rows = await session.execute(
            select(col, func.count(Withdrawal.id), func.max(Withdrawal.completed_at))
            .where(Withdrawal.user_id == u.id, col.is_not(None), Withdrawal.status == "completed")
            .group_by(col)
        )
        used |= {aid: (int(n), last) for aid, n, last in rows.all()}
    reviewers = await _users(session, {w.reviewed_by for w in wds})

    labels = {b.id: bank_label(staff, b) for b in banks} | {
        c.id: crypto_label(staff, c) for c in wallets
    }

    def use(aid: uuid.UUID) -> dict[str, Any]:
        n, last = used.get(aid, (0, None))
        return {"withdrawals": n, "last_used_at": _iso(last)}

    return {
        "bank_accounts": [
            {
                "id": str(b.id),
                "label": b.label,
                "bank_name": b.bank_name,
                "holder": staff.show(b.account_holder, PERSONAL),
                "number": staff.show(b.iban or b.account_number, BANK),
                "swift": staff.show(b.swift_bic, BANK),
                "country": b.country,
                "currency": b.currency,
                "default": b.is_default,
                "added_at": _iso(b.created_at),
                **use(b.id),
            }
            for b in banks
        ],
        "crypto_wallets": [
            {
                "id": str(c.id),
                "label": c.label,
                "network": c.network,
                "address": staff.show(c.address, BANK),
                "default": c.is_default,
                "added_at": _iso(c.created_at),
                **use(c.id),
            }
            for c in wallets
        ],
        "stripe": None
        if connect is None
        else {
            "status": connect.status,
            "payouts_enabled": connect.payouts_enabled,
            "details_submitted": connect.details_submitted,
        },
        "total": int(total or 0),
        "withdrawals": [
            {
                "id": str(w.id),
                "reference": w.reference,
                "created_at": _iso(w.created_at),
                "amount": _money(w.amount),
                "fee": _money(w.fee),
                "method": w.method,
                "speed": w.speed,
                "provider": w.provider,
                "status": w.status,
                # the saved account it went to, as saved today; else the words kept on the
                # withdrawal (they outlive a deleted account and are hidden when written)
                "account": labels.get(w.bank_account_id or w.crypto_wallet_id)  # type: ignore[arg-type]
                or w.destination_label,
                "account_id": str(w.bank_account_id or w.crypto_wallet_id or "") or None,
                "bank_reference": w.transfer_reference,
                "failure_reason": w.failure_reason,
                "reviewed_by": (_people(staff, reviewers, w.reviewed_by) or {}).get("email"),
                "reviewed_at": _iso(w.reviewed_at),
                "completed_at": _iso(w.completed_at),
            }
            for w in wds
        ],
    }


# --------------------------------------------------------------------------- support
async def support(session: AsyncSession, staff: Staff, investor_id: str) -> dict[str, Any]:
    u = await _investor(session, staff, investor_id)
    staff.require("support")
    mine = or_(
        SupportTicket.user_id == u.id,
        and_(
            SupportTicket.user_id.is_(None),
            func.lower(SupportTicket.contact_email) == (u.email or "").lower(),
        ),
    )
    messages = (
        select(func.count(SupportTicketMessage.id))
        .where(SupportTicketMessage.ticket_id == SupportTicket.id)
        .scalar_subquery()
    )
    rows = (
        await session.execute(
            select(SupportTicket, messages)
            .where(mine)
            .order_by(SupportTicket.created_at.desc())
            .limit(LIST_MAX)
        )
    ).all()
    staff_users = await _users(session, {t.assigned_to for t, _n in rows})
    return {
        "open": int(
            await session.scalar(
                select(func.count(SupportTicket.id)).where(
                    mine, SupportTicket.status.not_in(("resolved", "closed"))
                )
            )
            or 0
        ),
        "total": int(await session.scalar(select(func.count(SupportTicket.id)).where(mine)) or 0),
        "tickets": [
            {
                "id": str(t.id),
                "ticket_no": t.ticket_no,
                "kind": t.kind,
                "category": t.category,
                "priority": t.priority,
                "status": t.status,
                # the subject is the person's own words
                "subject": staff.show(t.subject, PERSONAL),
                "source": t.source,
                "assigned_to": (_people(staff, staff_users, t.assigned_to) or {}).get("email"),
                "linked": t.linked_ref,
                "action_taken": t.action_taken,
                "outcome": t.outcome,
                "messages": int(n or 0),
                "csat": t.csat,
                "created_at": _iso(t.created_at),
                "resolved_at": _iso(t.resolved_at),
            }
            for t, n in rows
        ],
    }


# --------------------------------------------------------------------------- audit
# the entity types the log names their records by -> the model and who of theirs it is. The
# services write snake_case; the admin panel writes its view's name, hyphenated (admin_audit).
_THEIRS: list[tuple[str, Any, Any]] = [
    ("withdrawal", Withdrawal, lambda uid: Withdrawal.user_id == uid),
    (
        "transfer",
        Transfer,
        lambda uid: or_(Transfer.sender_id == uid, Transfer.recipient_id == uid),
    ),
    ("investment", Investment, lambda uid: Investment.user_id == uid),
    ("installment_plan", InstallmentPlan, lambda uid: InstallmentPlan.investor_id == uid),
    ("secondary_listing", SecondaryListing, lambda uid: SecondaryListing.seller_id == uid),
    (
        "secondary_trade",
        SecondaryTrade,
        lambda uid: or_(SecondaryTrade.seller_id == uid, SecondaryTrade.buyer_id == uid),
    ),
    ("lp_exit_request", LpExitRequest, lambda uid: LpExitRequest.seller_id == uid),
    ("lp_position", LpPosition, lambda uid: LpPosition.lp_user_id == uid),
    (
        "scheduled_gift",
        ScheduledGift,
        lambda uid: or_(ScheduledGift.giver_id == uid, ScheduledGift.recipient_user_id == uid),
    ),
    ("support_ticket", SupportTicket, lambda uid: SupportTicket.user_id == uid),
    (
        "investment_certificate",
        InvestmentCertificate,
        lambda uid: InvestmentCertificate.user_id == uid,
    ),
    ("kyc_verification", KycVerification, lambda uid: KycVerification.user_id == uid),
    ("user_bank_account", UserBankAccount, lambda uid: UserBankAccount.user_id == uid),
    ("user_crypto_wallet", UserCryptoWallet, lambda uid: UserCryptoWallet.user_id == uid),
    ("connect_account", ConnectAccount, lambda uid: ConnectAccount.user_id == uid),
    ("wallet", Wallet, lambda uid: Wallet.user_id == uid),
    ("payment", Payment, lambda uid: Payment.user_id == uid),
    ("user_role", UserRole, lambda uid: UserRole.user_id == uid),
    ("family_group", FamilyGroup, lambda uid: FamilyGroup.owner_id == uid),
    ("family_member", FamilyMember, lambda uid: FamilyMember.user_id == uid),
    ("estate_beneficiary", EstateBeneficiary, lambda uid: EstateBeneficiary.owner_id == uid),
    ("estate_event", EstateEvent, lambda uid: EstateEvent.subject_user_id == uid),
    (
        "estate_transfer",
        EstateTransfer,
        lambda uid: EstateTransfer.estate_event_id.in_(
            select(EstateEvent.id).where(EstateEvent.subject_user_id == uid)
        ),
    ),
    ("sukuk_certificate", SukukCertificate, lambda uid: SukukCertificate.user_id == uid),
    (
        "installment_payment",
        InstallmentPayment,
        lambda uid: InstallmentPayment.plan_id.in_(
            select(InstallmentPlan.id).where(InstallmentPlan.investor_id == uid)
        ),
    ),
    (
        "family_transfer",
        FamilyTransfer,
        lambda uid: or_(
            FamilyTransfer.from_member_id.in_(_their_members(uid)),
            FamilyTransfer.to_member_id.in_(_their_members(uid)),
            FamilyTransfer.family_group_id.in_(
                select(FamilyGroup.id).where(FamilyGroup.owner_id == uid)
            ),
        ),
    ),
    (
        "family_member_bank_account",
        FamilyMemberBankAccount,
        lambda uid: FamilyMemberBankAccount.member_id.in_(_their_members(uid)),
    ),
]
_IDS_MAX = 5_000  # per kind of record; the newest are kept


def _their_members(uid: uuid.UUID):
    return select(FamilyMember.id).where(FamilyMember.user_id == uid)


async def audit(session: AsyncSession, staff: Staff, investor_id: str) -> dict[str, Any]:
    """What they did, and what was done to their account and their records (by the services
    and in the admin panel). Their records are looked up first, so the log is read by its
    (type, id) and actor indexes rather than scanned."""
    u = await _investor(session, staff, investor_id)
    staff.require(audit_view.AREA)
    about = [and_(AuditLog.entity_type == "user", AuditLog.entity_id == str(u.id))]
    for entity_type, model, owned in _THEIRS:
        ids = [
            str(i)
            for i in await session.scalars(
                select(model.id)
                .where(owned(u.id))
                .order_by(getattr(model, "created_at", model.id).desc())
                .limit(_IDS_MAX)
            )
        ]
        if ids:
            # one array parameter per kind, however many ids (a list would be one each)
            types = (entity_type, entity_type.replace("_", "-"))
            about.append(
                and_(
                    among(AuditLog.entity_type, types),
                    AuditLog.entity_id == any_(bindparam(None, ids, type_=ARRAY(Text))),
                )
            )
    cond = or_(AuditLog.actor_id == u.id, *about)
    total = await session.scalar(select(func.count(AuditLog.id)).where(cond))
    logs = list(
        await session.scalars(
            select(AuditLog)
            .where(cond)
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(LIST_MAX)
        )
    )
    emails = await audit_view._emails(session, {x.actor_id for x in logs if x.actor_id})
    return {
        "total": int(total or 0),
        "rows": [
            {
                **audit_view._row(staff, x, emails.get(x.actor_id)),
                "by_them": x.actor_id == u.id,
            }
            for x in logs
        ],
    }
