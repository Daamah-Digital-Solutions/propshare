"""S-12: an investor's statements, downloaded by staff from the investor file (P3-4).

The very statements the investor downloads from their own pages, built for any investor:

* ``wallet``        the account statement for a period (``statement_service``), PDF or Excel
* ``units``         the unit statement for a period (``unit_movement_service``), PDF or Excel
* ``installments``  one plan's schedule (``installment_service``), PDF or Excel; a plan is one
                    property, so this is the statement for a property
* ``withdrawals``   every withdrawal asked for in a period, with the account it went to and the
                    bank's reference, as a CSV with the Control Center's header rows

Who may: a role that opens the investor file (parties) with its download right; the wallet and
withdrawal statements also need finance. A statement names the investor and their contact, so
a role that sees personal data hidden cannot download one (it would show what the screen hides).
Every download is written to the audit log against the investor.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.errors import AppError
from app.models.identity import User
from app.models.payout_methods import UserBankAccount, UserCryptoWallet
from app.models.withdrawals import Withdrawal
from app.services import (
    installment_service,
    statement_render,
    statement_service,
    unit_movement_service,
    unit_statement_render,
)
from app.services.control.access import BANK, PERSONAL, Staff
from app.services.control.dates import day_after
from app.services.control.export import check_size, csv_download
from app.services.control.investor_file import AREA, _investor

KINDS = ("wallet", "units", "installments", "withdrawals")
FORMATS = {
    "wallet": ("pdf", "xlsx"),
    "units": ("pdf", "xlsx"),
    "installments": ("pdf", "xlsx"),
    "withdrawals": ("csv",),
}
MEDIA = {
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv; charset=utf-8",
}
_FINANCE = ("wallet", "withdrawals")


async def _allowed(session: AsyncSession, staff: Staff, investor_id: str, kind: str) -> User:
    user = await _investor(session, staff, investor_id)
    if kind not in KINDS:
        raise AppError("CC_NOT_FOUND", "No such statement.", status_code=404)
    staff.require_export(AREA)
    trace = {
        "action": "cc.export_refused",
        "entity_type": "user",
        "entity_id": str(user.id),
        "actor_id": staff.user_id,
        "after": {"statement": kind, "roles": list(staff.roles)},
    }
    if kind in _FINANCE and not staff.can_view("finance"):
        err = AppError(
            "CC_FORBIDDEN",
            "Your role does not open this part of the Control Center.",
            status_code=403,
            details={"area": "finance", "needs": "view"},
        )
        err.audit = trace
        raise err
    if kind in _FINANCE:
        staff.downloaded_from.append("view:finance")  # the file is kept only while it holds
    if PERSONAL not in staff.sees:
        err = AppError(
            "CC_FORBIDDEN",
            "A statement names the investor, and your role sees personal data hidden.",
            status_code=403,
            details={"needs": PERSONAL},
        )
        err.audit = trace
        raise err
    return user


def _period(start: dt.date | None, end: dt.date | None) -> tuple[dt.date, dt.date]:
    if start is None or end is None:
        raise AppError("CC_BAD_FILTER", "Choose the first and the last day.", status_code=422)
    statement_service.validate_period(start, end)
    return start, end


async def statement(
    session: AsyncSession,
    staff: Staff,
    investor_id: str,
    kind: str,
    *,
    fmt: str,
    start: dt.date | None = None,
    end: dt.date | None = None,
    plan_id: str | None = None,
    ip: str | None = None,
) -> tuple[bytes, str, str]:
    """``(file, its name, its media type)``. Call inside ``doc_language`` for the PDF/Excel."""
    user = await _allowed(session, staff, investor_id, kind)
    if fmt not in FORMATS[kind]:
        raise AppError(
            "CC_BAD_FILTER", f"This statement comes as {', '.join(FORMATS[kind])}.", status_code=422
        )

    if kind == "withdrawals":
        first, last = _period(start, end)
        return await _withdrawals(session, staff, user, first, last, ip)

    logged: dict[str, Any] = {"statement": kind, "format": fmt}
    if kind == "installments":
        try:
            pid = uuid.UUID(plan_id or "")
        except ValueError as exc:
            raise AppError("CC_BAD_FILTER", "Choose a plan.", status_code=422) from exc
        build = (
            installment_service.build_schedule_pdf
            if fmt == "pdf"
            else installment_service.build_schedule_xlsx
        )
        # 404 when the plan is not this investor's
        name, body = await build(session, investor_id=user.id, plan_id=pid)
        logged["plan"] = str(pid)
    else:
        first, last = _period(start, end)
        logged |= {"start": first.isoformat(), "end": last.isoformat()}
        if kind == "wallet":
            stmt = await statement_service.build_statement(session, user.id, first, last)
            render = statement_render.render_pdf if fmt == "pdf" else statement_render.render_xlsx
            body, name = render(stmt), statement_service.filename(stmt, fmt)
        else:
            ustmt = await unit_movement_service.build_statement(session, user.id, first, last)
            render = (
                unit_statement_render.render_pdf
                if fmt == "pdf"
                else unit_statement_render.render_xlsx
            )
            body, name = render(ustmt), unit_movement_service.statement_filename(ustmt, fmt)
    await write_audit(
        session,
        action="cc.statement",
        entity_type="user",
        entity_id=str(user.id),
        actor_id=staff.user_id,
        after=logged,
        ip=ip,
    )
    return body, name, MEDIA[fmt]


async def _withdrawals(
    session: AsyncSession,
    staff: Staff,
    user: User,
    first: dt.date,
    last: dt.date,
    ip: str | None,
) -> tuple[bytes, str, str]:
    since = dt.datetime.combine(first, dt.time(), dt.UTC)
    until = day_after(last)
    rows = list(
        await session.scalars(
            select(Withdrawal)
            .where(
                Withdrawal.user_id == user.id,
                Withdrawal.created_at >= since,
                Withdrawal.created_at < until,
            )
            .order_by(Withdrawal.created_at, Withdrawal.id)
        )
    )
    check_size(len(rows))
    banks = {
        b.id: b
        for b in await session.scalars(
            select(UserBankAccount).where(UserBankAccount.user_id == user.id)
        )
    }
    wallets = {
        c.id: c
        for c in await session.scalars(
            select(UserCryptoWallet).where(UserCryptoWallet.user_id == user.id)
        )
    }

    def account(w: Withdrawal) -> str:
        b = banks.get(w.bank_account_id) if w.bank_account_id else None
        if b is not None:
            number = staff.show(b.iban or b.account_number, BANK)
            return " · ".join(x for x in (b.label or b.bank_name, number) if x)
        c = wallets.get(w.crypto_wallet_id) if w.crypto_wallet_id else None
        if c is not None:
            return " · ".join(x for x in (c.label or c.network, staff.show(c.address, BANK)) if x)
        return w.destination_label or ""

    def day(v: dt.datetime | None) -> str:
        return v.strftime("%Y-%m-%d %H:%M") if v else ""

    who = user.full_name or user.email
    body, name = await csv_download(
        session,
        staff,
        list_key="investor_withdrawals",
        title=f"Withdrawals statement: {who} ({user.id})",
        entity_type="user",
        entity_id=str(user.id),
        filters_text=f"from={first.isoformat()}; to={last.isoformat()}",
        action="cc.statement",
        after={
            "statement": "withdrawals",
            "format": "csv",
            "start": first.isoformat(),
            "end": last.isoformat(),
        },
        header=[
            "Reference",
            "Asked (UTC)",
            "Amount (USD)",
            "Fee (USD)",
            "Method",
            "Speed",
            "Account used",
            "Bank reference",
            "Status",
            "Failure reason",
            "Paid (UTC)",
        ],
        rows=[
            [
                w.reference or "",
                day(w.created_at),
                str(w.amount),
                str(w.fee),
                w.method,
                w.speed,
                account(w),
                w.transfer_reference or "",
                w.status,
                w.failure_reason or "",
                day(w.completed_at),
            ]
            for w in rows
        ],
        ip=ip,
        file_stem=f"withdrawals-{str(user.id)[:8]}",
    )
    return body, name, MEDIA["csv"]
