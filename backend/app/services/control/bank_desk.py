"""Bank accounts and the withdrawals desk (S-32 / S-37; REQ-069, REQ-012).

S-32: the platform's own accounts (where bank transfers are paid in), each with the bank-transfer
deposits claimed to it and the statements imported for it; and the accounts the parties saved
to be paid to (bank accounts and crypto wallets), each with how often and when it was last paid
to. The account used by each operation is on the operation: a bank deposit names the platform
account it was sent to (the payments register, S-33); a withdrawal names the saved account it
was paid to (below, DF-20).

S-37: every withdrawal, counted by state, with its WD- number, who asked, the amount, the fee
and what reaches the person, where it goes, who reviewed it, and the bank transfer number or
transaction hash it was paid with. A withdrawal's file shows where it is paid to and its
history; a role that acts in finance closes it there (Mark as processing, Mark as paid with the
transfer number, Mark as failed with the reason: the amount goes back to the wallet, once). This
replaces the English-only Withdrawals desk of the old admin panel for the Control Center.

Account numbers, IBANs, SWIFT codes and wallet addresses are bank data, a holder's name is
personal data: a role that does not see them gets them masked. Test accounts (DF-02) are left
out unless asked for.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import Payment, PlatformBankAccount
from app.models.compliance import AuditLog
from app.models.identity import User
from app.models.payout_methods import UserBankAccount, UserCryptoWallet
from app.models.reconciliation import BankStatementImport
from app.models.withdrawals import Withdrawal
from app.services import withdrawal_service
from app.services.control.access import BANK, PERSONAL, Staff
from app.services.control.dates import day_after
from app.services.control.export import check_size, csv_download
from app.services.control.investor_activity import bank_label, crypto_label
from app.services.control.investor_file import _iso, _money
from app.services.control.sql import among

AREA = "finance"
LIST_MAX = 500
PERIOD_MAX_DAYS = 3660
STATES = ("pending_review", "approved", "processing", "completed", "failed", "returned",
          "rejected")  # fmt: skip
IN_FLIGHT = ("pending_review", "approved", "processing")
METHODS = ("bank", "crypto")


def _uuid(value: str | None, what: str) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise AppError("CC_BAD_FILTER", f"No such {what}.", status_code=422) from exc


def _not_test(col) -> Any:
    return col.not_in(select(User.id).where(User.is_test.is_(True)))


def _person(staff: Staff, u: User | None) -> dict | None:
    if u is None:
        return None
    return {
        "id": str(u.id),
        "name": staff.show(u.full_name, PERSONAL),
        "email": staff.show(u.email, PERSONAL, "email"),
    }


async def _users(session: AsyncSession, ids: set) -> dict[uuid.UUID, User]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u for u in await session.scalars(select(User).where(among(User.id, ids)))}


# --------------------------------------------------------------------------- S-32 accounts
async def accounts(
    session: AsyncSession, staff: Staff, *, include_test: bool = False
) -> dict[str, Any]:
    """S-32: the platform's accounts and the parties' saved accounts."""
    staff.require(AREA)
    acct = Payment.raw_payload["platform_account_id"].astext
    claim_cond = [Payment.provider == "manual_bank"]
    if not include_test:
        claim_cond.append(_not_test(Payment.user_id))
    claims = {
        str(a): (int(n), int(ok), _money(amt or 0))
        for a, n, ok, amt in await session.execute(
            select(
                acct,
                func.count(),
                func.count().filter(Payment.status == "succeeded"),
                func.sum(Payment.amount).filter(Payment.status == "succeeded"),
            )
            .where(*claim_cond)
            .group_by(acct)
        )
    }
    imports = {
        a: (int(n), last)
        for a, n, last in await session.execute(
            select(
                BankStatementImport.bank_account_id,
                func.count(),
                func.max(BankStatementImport.imported_at),
            ).group_by(BankStatementImport.bank_account_id)
        )
    }
    platform = []
    for a in await session.scalars(
        select(PlatformBankAccount).order_by(
            PlatformBankAccount.is_active.desc(), PlatformBankAccount.sort_order
        )
    ):
        n, ok, amt = claims.get(str(a.id), (0, 0, "0.00"))
        imp, last = imports.get(a.id, (0, None))
        platform.append(
            {
                "id": str(a.id),
                "bank_name": a.bank_name,
                "holder": a.account_holder,  # the platform's own name
                "number": staff.show(a.iban or a.account_number, BANK),
                "swift": staff.show(a.swift_bic, BANK),
                "currency": a.currency,
                "country": a.country,
                "active": a.is_active,
                "deposits_claimed": n,
                "deposits_confirmed": ok,
                "confirmed_amount": amt,
                "statements_imported": imp,
                "last_import_at": _iso(last),
            }
        )
    # a claim naming no account, or one not listed (deleted, or not an account id)
    listed = {p["id"] for p in platform}
    unclaimed = sum(n for k, (n, _, _) in claims.items() if k not in listed)

    # the parties' saved accounts, each with its use (completed withdrawals paid to it)
    used: dict[uuid.UUID, tuple[int, Any]] = {}
    for col in (Withdrawal.bank_account_id, Withdrawal.crypto_wallet_id):
        for aid, n, last in await session.execute(
            select(col, func.count(Withdrawal.id), func.max(Withdrawal.completed_at))
            .where(col.is_not(None), Withdrawal.status == "completed")
            .group_by(col)
        ):
            used[aid] = (int(n), last)
    bq = select(UserBankAccount).order_by(UserBankAccount.created_at.desc())
    cq = select(UserCryptoWallet).order_by(UserCryptoWallet.created_at.desc())
    if not include_test:
        bq = bq.where(_not_test(UserBankAccount.user_id))
        cq = cq.where(_not_test(UserCryptoWallet.user_id))
    banks = list(await session.scalars(bq.limit(LIST_MAX)))
    coins = list(await session.scalars(cq.limit(LIST_MAX)))
    n_banks = await session.scalar(select(func.count()).select_from(bq.subquery()))
    n_coins = await session.scalar(select(func.count()).select_from(cq.subquery()))
    users = await _users(session, {b.user_id for b in banks} | {c.user_id for c in coins})

    def use(aid: uuid.UUID) -> dict:
        n, last = used.get(aid, (0, None))
        return {"withdrawals": n, "last_used_at": _iso(last)}

    return {
        "platform": platform,
        # bank-transfer deposits that name no platform account (older claims)
        "deposits_without_account": unclaimed,
        "party_banks_total": int(n_banks or 0),
        "party_wallets_total": int(n_coins or 0),
        "party_banks": [
            {
                "id": str(b.id),
                "party": _person(staff, users.get(b.user_id)),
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
        "party_wallets": [
            {
                "id": str(c.id),
                "party": _person(staff, users.get(c.user_id)),
                "label": c.label,
                "network": c.network,
                "address": staff.show(c.address, BANK),
                "default": c.is_default,
                "added_at": _iso(c.created_at),
                **use(c.id),
            }
            for c in coins
        ],
    }


# --------------------------------------------------------------------------- S-37 withdrawals
@dataclass(frozen=True)
class Filters:
    state: str | None = None  # one of STATES, or "in_flight"
    method: str | None = None
    start: dt.date | None = None
    end: dt.date | None = None
    party_id: str | None = None
    include_test: bool = False


def _base(f: Filters) -> list:
    if f.method and f.method not in METHODS:
        raise AppError("CC_BAD_FILTER", "Unknown withdrawal method.", status_code=422)
    if f.start and f.end and (f.start > f.end or (f.end - f.start).days > PERIOD_MAX_DAYS):
        raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422)
    cond: list = []
    if f.start:
        cond.append(Withdrawal.created_at >= dt.datetime.combine(f.start, dt.time.min, dt.UTC))
    if f.end:
        hi = day_after(f.end)
        cond.append(Withdrawal.created_at < hi)
    if f.method:
        cond.append(Withdrawal.method == f.method)
    party = _uuid(f.party_id, "party")
    if party is not None:
        cond.append(Withdrawal.user_id == party)
    if not f.include_test:
        cond.append(_not_test(Withdrawal.user_id))
    return cond


def _account(staff: Staff, w: Withdrawal, banks: dict, coins: dict) -> str | None:
    if w.bank_account_id in banks:
        return bank_label(staff, banks[w.bank_account_id])
    if w.crypto_wallet_id in coins:
        return crypto_label(staff, coins[w.crypto_wallet_id])
    # the words kept on the withdrawal outlive a deleted account; they hold a number
    return staff.show(w.destination_label, BANK) if w.destination_label else None


def _row(staff: Staff, w: Withdrawal, users: dict, account: str | None) -> dict[str, Any]:
    return {
        "id": str(w.id),
        "reference": w.reference,
        "party": _person(staff, users.get(w.user_id)),
        "created_at": _iso(w.created_at),
        "amount": _money(w.amount),
        "fee": _money(w.fee),
        "net": _money(w.amount - w.fee),
        "method": w.method,
        "speed": w.speed,
        "provider": w.provider,
        "state": w.status,
        "account": account,
        "transfer_reference": staff.show(w.transfer_reference, BANK)
        if w.transfer_reference
        else None,
        "failure_reason": w.failure_reason,
        "reviewed_by": (_person(staff, users.get(w.reviewed_by)) or {}).get("email"),
        "reviewed_at": _iso(w.reviewed_at),
        "completed_at": _iso(w.completed_at),
    }


async def _read(
    session: AsyncSession, staff: Staff, f: Filters, *, limit: int | None
) -> dict[str, Any]:
    if f.state and f.state not in (*STATES, "in_flight"):
        raise AppError("CC_BAD_FILTER", "Unknown withdrawal state.", status_code=422)
    cond = _base(f)
    counts = {
        str(s): int(n)
        for s, n in await session.execute(
            select(Withdrawal.status, func.count()).where(*cond).group_by(Withdrawal.status)
        )
    }
    held, paid = (
        await session.execute(
            select(
                func.coalesce(
                    func.sum(Withdrawal.amount).filter(Withdrawal.status.in_(IN_FLIGHT)), 0
                ),
                func.coalesce(
                    func.sum(Withdrawal.amount - Withdrawal.fee).filter(
                        Withdrawal.status == "completed"
                    ),
                    0,
                ),
            ).where(*cond)
        )
    ).one()
    if f.state == "in_flight":
        cond.append(Withdrawal.status.in_(IN_FLIGHT))
    elif f.state:
        cond.append(Withdrawal.status == f.state)
    total = int(
        await session.scalar(select(func.count()).select_from(Withdrawal).where(*cond)) or 0
    )
    q = select(Withdrawal).where(*cond).order_by(Withdrawal.created_at.desc(), Withdrawal.id)
    wds = list(await session.scalars(q.limit(limit) if limit else q))
    banks = {
        b.id: b
        for b in await session.scalars(
            select(UserBankAccount).where(
                among(UserBankAccount.id, {w.bank_account_id for w in wds if w.bank_account_id})
            )
        )
    } if wds else {}  # fmt: skip
    coins = {
        c.id: c
        for c in await session.scalars(
            select(UserCryptoWallet).where(
                among(UserCryptoWallet.id, {w.crypto_wallet_id for w in wds if w.crypto_wallet_id})
            )
        )
    } if wds else {}  # fmt: skip
    users = await _users(session, {w.user_id for w in wds} | {w.reviewed_by for w in wds})

    def account(w: Withdrawal) -> str | None:
        return _account(staff, w, banks, coins)

    return {
        "state": f.state,
        "counts": counts,
        "in_flight": _money(held),
        "paid_out": _money(paid),
        "total": total,
        "rows": [_row(staff, w, users, account(w)) for w in wds],
    }


async def withdrawals(session: AsyncSession, staff: Staff, f: Filters) -> dict[str, Any]:
    """S-37: the withdrawals, counted by state, newest first."""
    staff.require(AREA)
    return await _read(session, staff, f, limit=LIST_MAX)


def _filters_text(f: Filters) -> str:
    text = [f"{k}={getattr(f, k)}" for k in ("state", "method") if getattr(f, k)]
    if f.start or f.end:
        text.append(f"asked={f.start or '…'}..{f.end or '…'}")
    if f.party_id:
        text.append(f"party={f.party_id}")
    text.append("test data included" if f.include_test else "test data left out")
    return ", ".join(text)


async def withdrawals_csv(
    session: AsyncSession, staff: Staff, f: Filters, *, ip: str | None = None
) -> tuple[bytes, str]:
    staff.require_export(AREA)
    check_size((await _read(session, staff, f, limit=1))["total"])
    data = await _read(session, staff, f, limit=None)

    def who(p: dict | None) -> str:
        return " · ".join(x for x in ((p or {}).get("name"), (p or {}).get("email")) if x)

    return await csv_download(
        session,
        staff,
        list_key="withdrawals",
        title="Withdrawals",
        entity_type="withdrawal",
        filters_text=_filters_text(f),
        header=["Withdrawal id", "Number", "Party", "Asked (UTC)", "Amount", "Fee",
                "Paid to the person", "Method", "Speed", "Provider", "State", "Paid to",
                "Bank transfer / hash", "Failure reason", "Reviewed by", "Reviewed (UTC)",
                "Completed (UTC)"],
        rows=[[r["id"], r["reference"] or "", who(r["party"]), r["created_at"] or "",
               r["amount"], r["fee"], r["net"], r["method"], r["speed"], r["provider"],
               r["state"], r["account"] or "", r["transfer_reference"] or "",
               r["failure_reason"] or "", r["reviewed_by"] or "", r["reviewed_at"] or "",
               r["completed_at"] or ""]
              for r in data["rows"]],
        ip=ip,
    )  # fmt: skip


# ----------------------------------------------------------- a withdrawal's file and its steps
# what the request was paid to, kept on it when it was asked; each with the kind of data it is
DEST_FIELDS = (
    ("bank_name", "Bank", None),
    ("account_holder", "Account holder", PERSONAL),
    ("iban", "IBAN", BANK),
    ("account_number", "Account number", BANK),
    ("swift_bic", "SWIFT / BIC", BANK),
    ("country", "Country", None),
    ("currency", "Currency", None),
    ("network", "Network", None),
    ("address", "Wallet address", BANK),
    ("connect_account_id", "Stripe account", BANK),
    ("admin_note", "Note", None),
)
STEPS = ("processing", "paid", "failed")


def _steps(w: Withdrawal) -> dict[str, bool]:
    """What can still be done: the same rules as ``withdrawal_service``."""
    with_provider = w.status == "processing" and bool(w.provider_payout_id)
    return {
        "processing": w.status in ("pending_review", "approved"),
        "paid": w.status in IN_FLIGHT,
        "failed": w.status in IN_FLIGHT and not with_provider,
    }


def _wid(withdrawal_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(withdrawal_id))
    except ValueError:
        raise AppError("CC_NOT_FOUND", "Withdrawal not found.", status_code=404) from None


async def _get(session: AsyncSession, withdrawal_id: str) -> Withdrawal:
    w = await session.get(Withdrawal, _wid(withdrawal_id))
    if w is None:
        raise AppError("CC_NOT_FOUND", "Withdrawal not found.", status_code=404)
    return w


async def withdrawal_file(session: AsyncSession, staff: Staff, withdrawal_id: str) -> dict:
    """A withdrawal: who asked, where it is paid to, what was done and what can still be done."""
    staff.require(AREA)
    w = await _get(session, withdrawal_id)
    banks = coins = {}
    if w.bank_account_id:
        b = await session.get(UserBankAccount, w.bank_account_id)
        banks = {b.id: b} if b else {}
    if w.crypto_wallet_id:
        c = await session.get(UserCryptoWallet, w.crypto_wallet_id)
        coins = {c.id: c} if c else {}
    history = list(
        await session.scalars(
            select(AuditLog)
            .where(AuditLog.entity_type == "withdrawal", AuditLog.entity_id == str(w.id))
            .order_by(AuditLog.created_at, AuditLog.id)
        )
    )
    users = await _users(session, {w.user_id, w.reviewed_by} | {h.actor_id for h in history})
    dest = w.destination if isinstance(w.destination, dict) else {}
    can_act = staff.can_act(AREA)
    steps = _steps(w)
    return {
        **_row(staff, w, users, _account(staff, w, banks, coins)),
        "pay_to": [
            {"key": key, "label": label, "value": staff.show(str(dest[key]), kind)}
            for key, label, kind in DEST_FIELDS
            if dest.get(key) not in (None, "")
        ],
        "with_provider": w.status == "processing" and bool(w.provider_payout_id),
        "steps": {k: v and can_act for k, v in steps.items()},
        "history": [
            {
                "at": _iso(h.created_at),
                "action": h.action,
                "by": (_person(staff, users.get(h.actor_id)) or {}).get("email"),
            }
            for h in history
        ],
    }


async def withdrawal_step(
    session: AsyncSession,
    staff: Staff,
    withdrawal_id: str,
    step: str,
    *,
    reference: str | None = None,
    reason: str | None = None,
) -> dict:
    """Close a withdrawal by hand, as the Withdrawals desk did: the member is told by notice and
    email, and a failed one gives the amount back to the wallet once."""
    staff.require(AREA, act=True)
    if step not in STEPS:
        raise AppError("CC_BAD_STEP", "Unknown step.", status_code=422)
    # The service reads and locks the row itself; reading it here first would leave it a
    # copy from before the lock, and its checks would run on that copy.
    wid = _wid(withdrawal_id)
    if step == "processing":
        await withdrawal_service.admin_mark_processing(
            session, withdrawal_id=wid, actor_id=staff.user_id
        )
    elif step == "paid":
        ref = (reference or "").strip()
        if len(ref) < 3:
            raise AppError(
                "REFERENCE_REQUIRED",
                "Enter the bank transfer number or the transaction hash.",
                status_code=422,
            )
        await withdrawal_service.admin_mark_paid(
            session, withdrawal_id=wid, actor_id=staff.user_id, reference=ref[:200]
        )
    else:
        await withdrawal_service.admin_mark_failed(
            session, withdrawal_id=wid, actor_id=staff.user_id, reason=(reason or "")[:500]
        )
    await session.flush()
    return await withdrawal_file(session, staff, str(wid))
