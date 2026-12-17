"""The payments register and the payment-gateway messages (S-33 / S-34; REQ-070, REQ-072).

S-33: every payment taken in, by card (Stripe), crypto (NOWPayments) or bank transfer (a claim
staff confirm), with who paid, the method, what it was for, the amount asked and the amount
taken, its state, its reference, when it was made, when the money reached the wallet (the
wallet entry it left, DF-03), and, for a bank transfer, whether a bank statement line was
matched to it (DF-07). A deposit to the wallet and the funding of a purchase are counted apart
(REQ-072). Amounts are USD only (Q-06); a payment in another currency is shown, never summed.

S-34: every message a gateway sent, as kept on arrival (DF-06): when, from whom, its id, what
handling gave, and the payment it is about when it can be read from the message. Its raw body
can carry personal and bank data: only a role that sees both opens it, and each opening is
written to the audit log (``cc.gateway_message_viewed``).

The payment path itself is not touched (L-06): this only reads.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import case, func, literal, select
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.errors import AppError
from app.models import GatewayMessage, Payment, PlatformBankAccount, Transaction
from app.models.identity import User
from app.models.reconciliation import ReconciliationMatch
from app.services.control.access import BANK, PERSONAL, Staff
from app.services.control.dates import day_after
from app.services.control.export import check_size, csv_download
from app.services.control.investor_file import _iso, _money
from app.services.control.sql import among
from app.services.gateway_message_service import _REJECTED_CODES

AREA = "finance"
LIST_MAX = 500
PERIOD_MAX_DAYS = 3660
STATES = ("requires_action", "pending", "succeeded", "failed", "cancelled")
PURPOSES = ("deposit", "investment", "installment")
METHODS = ("card", "crypto", "bank_transfer", "pronova", "other")
CHANNELS = ("payment", "payout")
# how a gateway message ended: handled, failed while handled, refused before it was trusted,
# or never finished (no outcome recorded)
MESSAGE_KINDS = ("handled", "error", "refused", "unfinished")
# a message refused before its sender was trusted is kept with outcome "error" and an error
# that starts with one of these codes (gateway_message_service._failed)
_REFUSED = tuple(sorted(_REJECTED_CODES))


@dataclass(frozen=True)
class Filters:
    state: str | None = None
    purpose: str | None = None
    method: str | None = None
    start: dt.date | None = None
    end: dt.date | None = None
    party_id: str | None = None
    include_test: bool = False


def _period(start: dt.date | None, end: dt.date | None):
    if start and end and (start > end or (end - start).days > PERIOD_MAX_DAYS):
        raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422)
    lo = dt.datetime.combine(start, dt.time.min, dt.UTC) if start else None
    hi = day_after(end) if end else None
    return lo, hi


def _method():
    """card / crypto / bank_transfer / pronova, from the method or the provider."""
    return case(
        (Payment.provider == "manual_bank", literal("bank_transfer")),
        (Payment.payment_method.in_(METHODS), Payment.payment_method),
        (Payment.provider == "stripe", literal("card")),
        (Payment.provider == "nowpayments", literal("crypto")),
        else_=literal("other"),
    )


def _uuid(value: str | None, what: str) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise AppError("CC_BAD_FILTER", f"No such {what}.", status_code=422) from exc


def _base(f: Filters) -> list:
    """Every condition but the state (the counts by state read the rest)."""
    if f.purpose and f.purpose not in PURPOSES:
        raise AppError("CC_BAD_FILTER", "Unknown purpose.", status_code=422)
    if f.method and f.method not in METHODS:
        raise AppError("CC_BAD_FILTER", "Unknown payment method.", status_code=422)
    cond: list = []
    lo, hi = _period(f.start, f.end)
    if lo is not None:
        cond.append(Payment.created_at >= lo)
    if hi is not None:
        cond.append(Payment.created_at < hi)
    if f.purpose:
        cond.append(Payment.purpose == f.purpose)
    if f.method:
        cond.append(_method() == f.method)
    party = _uuid(f.party_id, "party")
    if party is not None:
        cond.append(Payment.user_id == party)
    if not f.include_test:
        cond.append(Payment.user_id.not_in(select(User.id).where(User.is_test.is_(True))))
    return cond


def _person(staff: Staff, u: User | None) -> dict | None:
    if u is None:
        return None
    return {
        "id": str(u.id),
        "name": staff.show(u.full_name, PERSONAL),
        "email": staff.show(u.email, PERSONAL, "email"),
    }


def _reference(p: Payment) -> str | None:
    raw = p.raw_payload if isinstance(p.raw_payload, dict) else {}
    if p.provider == "manual_bank":
        return raw.get("reference") or p.provider_payment_id
    return p.provider_payment_id


async def _read(
    session: AsyncSession, staff: Staff, f: Filters, *, limit: int | None
) -> dict[str, Any]:
    if f.state and f.state not in STATES:
        raise AppError("CC_BAD_FILTER", "Unknown payment state.", status_code=422)
    cond = _base(f)
    counts = {
        str(s): int(n)
        for s, n in await session.execute(
            select(Payment.status, func.count()).where(*cond).group_by(Payment.status)
        )
    }
    # REQ-072: money taken in, a wallet deposit apart from a purchase's funding (USD only)
    taken = func.coalesce(Payment.amount_captured, Payment.amount)
    by_purpose = {
        str(pp): {"count": int(n), "amount": _money(a or 0)}
        for pp, n, a in await session.execute(
            select(Payment.purpose, func.count(), func.sum(taken))
            .where(*cond, Payment.status == "succeeded", Payment.currency == "USD")
            .group_by(Payment.purpose)
        )
    }
    other_ccy = int(
        await session.scalar(
            select(func.count())
            .select_from(Payment)
            .where(*cond, Payment.status == "succeeded", Payment.currency != "USD")
        )
        or 0
    )
    if f.state:
        cond.append(Payment.status == f.state)
    total = int(await session.scalar(select(func.count()).select_from(Payment).where(*cond)) or 0)
    q = (
        select(Payment, _method().label("method"))
        .where(*cond)
        .order_by(Payment.created_at.desc(), Payment.id)
    )
    got = (await session.execute(q.limit(limit) if limit else q)).all()
    pays = [p for p, _ in got]
    ids = [p.id for p in pays]
    users = {
        u.id: u
        for u in await session.scalars(
            select(User).where(among(User.id, {p.user_id for p in pays}))
        )
    } if pays else {}  # fmt: skip
    credited: dict[uuid.UUID, dt.datetime] = {}
    matched: dict[uuid.UUID, str] = {}
    if ids:
        credited = dict(
            (
                await session.execute(
                    select(Transaction.source_id, func.min(Transaction.created_at))
                    .where(Transaction.source_type == "payment", among(Transaction.source_id, ids))
                    .group_by(Transaction.source_id)
                )
            ).all()
        )
        matched = {
            t: str(m)
            for t, m in await session.execute(
                select(ReconciliationMatch.target_id, ReconciliationMatch.method).where(
                    ReconciliationMatch.target_type == "payment",
                    among(ReconciliationMatch.target_id, ids),
                    ReconciliationMatch.undone_at.is_(None),
                )
            )
        }
    accounts = {str(a.id): a.bank_name for a in await session.scalars(select(PlatformBankAccount))}
    rows = []
    for p, method in got:
        raw = p.raw_payload if isinstance(p.raw_payload, dict) else {}
        bank = (
            accounts.get(str(raw.get("platform_account_id"))) if method == "bank_transfer" else None
        )
        rows.append(
            {
                "id": str(p.id),
                "party": _person(staff, users.get(p.user_id)),
                "provider": p.provider,
                "method": method,
                "purpose": p.purpose,
                "amount": _money(p.amount),
                "captured": _money(p.amount_captured) if p.amount_captured is not None else None,
                "currency": p.currency,
                "state": p.status,
                "reference": staff.show(_reference(p), BANK) if method == "bank_transfer"
                else _reference(p),
                "bank": bank,
                "created_at": _iso(p.created_at),
                "credited_at": _iso(credited.get(p.id)),
                # bank transfers only: was a statement line matched to it (DF-07)
                "bank_match": (matched.get(p.id) or "none") if method == "bank_transfer" else None,
                "investment_id": str(p.related_investment_id) if p.related_investment_id else None,
                "plan_id": str(p.related_plan_id) if p.related_plan_id else None,
            }
        )  # fmt: skip
    return {
        "state": f.state,
        "counts": counts,
        "succeeded_by_purpose": by_purpose,
        "succeeded_other_currency": other_ccy,
        "total": total,
        "rows": rows,
    }


async def payments(session: AsyncSession, staff: Staff, f: Filters) -> dict[str, Any]:
    """S-33: the payments, counted by state, money taken in by purpose."""
    staff.require(AREA)
    return await _read(session, staff, f, limit=LIST_MAX)


def _filters_text(f: Filters) -> str:
    text = []
    for k in ("state", "purpose", "method"):
        if getattr(f, k):
            text.append(f"{k}={getattr(f, k)}")
    if f.start or f.end:
        text.append(f"made={f.start or '…'}..{f.end or '…'}")
    if f.party_id:
        text.append(f"party={f.party_id}")
    text.append("test data included" if f.include_test else "test data left out")
    return ", ".join(text)


def _who(p: dict | None) -> str:
    return " · ".join(x for x in ((p or {}).get("name"), (p or {}).get("email")) if x)


async def payments_csv(
    session: AsyncSession, staff: Staff, f: Filters, *, ip: str | None = None
) -> tuple[bytes, str]:
    staff.require_export(AREA)
    check_size((await _read(session, staff, f, limit=1))["total"])
    data = await _read(session, staff, f, limit=None)
    return await csv_download(
        session,
        staff,
        list_key="payments",
        title="Payments register",
        entity_type="payment",
        filters_text=_filters_text(f),
        header=["Payment id", "Party", "Method", "Provider", "Purpose", "Amount asked",
                "Amount taken", "Currency", "State", "Reference", "Bank", "Made (UTC)",
                "Credited to the wallet (UTC)", "Bank statement match", "Purchase", "Plan"],
        rows=[[r["id"], _who(r["party"]), r["method"], r["provider"], r["purpose"], r["amount"],
               r["captured"] or "", r["currency"], r["state"], r["reference"] or "",
               r["bank"] or "", r["created_at"] or "", r["credited_at"] or "",
               r["bank_match"] or "", r["investment_id"] or "", r["plan_id"] or ""]
              for r in data["rows"]],
        ip=ip,
    )  # fmt: skip


# ---- S-34 gateway messages ------------------------------------------------------------


def _kind():
    return case(
        (func.split_part(GatewayMessage.error, ":", 1).in_(_REFUSED), literal("refused")),
        (GatewayMessage.error.is_not(None), literal("error")),
        (GatewayMessage.outcome.is_(None), literal("unfinished")),
        else_=literal("handled"),
    )


@dataclass(frozen=True)
class _Refs:
    """What a message says about its payment, read the way the webhook handling finds it
    (``payment_service._locate``): our own payment id first, then the gateway's ids."""

    shown: str | None  # the gateway's id, for the screen
    order: uuid.UUID | None  # our payments.id, echoed back by the gateway
    ids: tuple[str, ...]  # what our row may keep as provider_payment_id
    # NOWPayments: a re-deposit / wrong-asset deposit names the payment it was added to, kept
    # under the payment's raw_payload["nowpayments"]
    parent: str | None = None


def _uuid_or_none(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


def _refs(provider: str, body: str) -> _Refs | None:
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    if provider == "stripe":
        # a Checkout Session event: the row keeps the session id (cs_...); our id comes back
        # as client_reference_id or metadata.payment_id
        obj = (data.get("data") or {}).get("object") or {}
        if not isinstance(obj, dict):
            return None
        meta = obj.get("metadata") if isinstance(obj.get("metadata"), dict) else {}
        order = _uuid_or_none(obj.get("client_reference_id") or meta.get("payment_id"))
        sid = str(obj["id"]) if obj.get("id") else None
        return _Refs(sid, order, (sid,) if sid else ())
    # NOWPayments: our id is order_id; the row keeps the invoice id, and a payment's own id
    # is a different number
    pay, invoice = data.get("payment_id"), data.get("invoice_id")
    ids = tuple(str(x) for x in (invoice, pay) if x not in (None, ""))
    shown = str(pay) if pay not in (None, "") else (ids[0] if ids else None)
    parent = data.get("parent_payment_id")
    parent = str(parent) if parent not in (None, "", 0, "0") else None
    return _Refs(shown, _uuid_or_none(data.get("order_id")), ids, parent)


async def _linked(session: AsyncSession, refs: dict) -> dict:
    """message id -> our payment id, for the messages whose payment is on the platform."""
    orders = {r.order for _, r in refs.values() if r and r.order}
    by_id = (
        {
            (p.provider, p.id): p.id
            for p in await session.scalars(select(Payment).where(among(Payment.id, orders)))
        }
        if orders
        else {}
    )
    wanted = {x for _, r in refs.values() if r for x in r.ids}
    by_ref = (
        {
            (p.provider, p.provider_payment_id): p.id
            for p in await session.scalars(
                select(Payment).where(among(Payment.provider_payment_id, wanted))
            )
        }
        if wanted
        else {}
    )
    # a NOWPayments re-deposit names only the payment it was added to: one query for them all
    parents = {r.parent for p, r in refs.values() if r and r.parent and p == "nowpayments"}
    by_parent: dict[str, uuid.UUID] = {}
    if parents:
        for pid, raw in await session.execute(
            select(Payment.id, Payment.raw_payload["nowpayments"]).where(
                Payment.provider == "nowpayments",
                Payment.raw_payload["nowpayments"].has_any(array(sorted(parents))),
            )
        ):
            for key in raw or {}:
                if key in parents:
                    by_parent.setdefault(key, pid)
    out = {}
    for mid, (provider, r) in refs.items():
        if r is None:
            continue
        hit = by_id.get((provider, r.order)) if r.order else None
        for x in r.ids:
            hit = hit or by_ref.get((provider, x))
        if not hit and r.parent and provider == "nowpayments":
            hit = by_parent.get(r.parent)
        if hit:
            out[mid] = hit
    return out


async def messages(
    session: AsyncSession,
    staff: Staff,
    *,
    provider: str | None = None,
    channel: str | None = None,
    kind: str | None = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    limit: int = LIST_MAX,
) -> dict[str, Any]:
    """S-34: the gateway messages, counted by how they ended, each with its payment."""
    staff.require(AREA)
    if channel and channel not in CHANNELS:
        raise AppError("CC_BAD_FILTER", "Unknown channel.", status_code=422)
    if kind and kind not in MESSAGE_KINDS:
        raise AppError("CC_BAD_FILTER", "Unknown message outcome.", status_code=422)
    if provider and provider not in ("stripe", "nowpayments"):
        raise AppError("CC_BAD_FILTER", "Unknown gateway.", status_code=422)
    cond: list = []
    lo, hi = _period(start, end)
    if lo is not None:
        cond.append(GatewayMessage.received_at >= lo)
    if hi is not None:
        cond.append(GatewayMessage.received_at < hi)
    if provider:
        cond.append(GatewayMessage.provider == provider)
    if channel:
        cond.append(GatewayMessage.channel == channel)
    k = _kind()
    counts = {
        str(x): int(n)
        for x, n in await session.execute(select(k, func.count()).where(*cond).group_by(k))
    }
    if kind:
        cond.append(k == kind)
    total = int(
        await session.scalar(select(func.count()).select_from(GatewayMessage).where(*cond)) or 0
    )
    got = (
        await session.execute(
            select(GatewayMessage, k.label("kind"))
            .where(*cond)
            .order_by(GatewayMessage.received_at.desc(), GatewayMessage.id)
            .limit(limit)
        )
    ).all()
    refs = {
        m.id: (m.provider, _refs(m.provider, m.body) if m.channel == "payment" else None)
        for m, _ in got
    }
    linked = await _linked(session, refs)
    return {
        "counts": counts,
        "total": total,
        "rows": [
            {
                "id": str(m.id),
                "provider": m.provider,
                "channel": m.channel,
                "received_at": _iso(m.received_at),
                "event_key": m.event_key,
                "bytes": m.body_bytes,
                "truncated": m.body_truncated,
                "kind": str(kd),
                "outcome": m.outcome,
                "error": m.error,
                "handled_at": _iso(m.handled_at),
                "payment_key": refs[m.id][1].shown if refs[m.id][1] else None,
                # the payment it is about, when it is on the platform
                "payment_id": str(linked[m.id]) if m.id in linked else None,
            }
            for m, kd in got
        ],
        "opens_body": PERSONAL in staff.sees and BANK in staff.sees,
    }


async def message_body(
    session: AsyncSession, staff: Staff, message_id: str, *, ip: str | None = None
) -> dict[str, Any]:
    """One message as it arrived (it can carry personal and bank data); the opening is logged."""
    staff.require(AREA)
    if not (PERSONAL in staff.sees and BANK in staff.sees):
        raise AppError(
            "CC_FORBIDDEN",
            "A gateway message can carry personal and bank data, which your role sees hidden.",
            status_code=403,
            details={"needs": "personal+bank"},
        )
    try:
        mid = uuid.UUID(message_id)
    except ValueError as exc:
        raise AppError("CC_NOT_FOUND", "No such message.", status_code=404) from exc
    m = await session.get(GatewayMessage, mid)
    if m is None:
        raise AppError("CC_NOT_FOUND", "No such message.", status_code=404)
    await write_audit(
        session,
        action="cc.gateway_message_viewed",
        entity_type="gateway_message",
        entity_id=str(m.id),
        actor_id=staff.user_id,
        ip=ip,
    )
    return {
        "id": str(m.id),
        "body": m.body,
        "truncated": m.body_truncated,
        "sha256": m.body_sha256,
        "result": m.result,
    }
