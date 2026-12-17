"""S-51 (P5-7): data quality. REQ-108: missing fields, duplicate records and transactions that
could not be linked are shown, so the team can correct them and follow the effect of the
correction on the reports.

* A fixed set of checks (``CHECKS``), each one query over the live data: what it finds, in
  which table and field, the area that answers for it, and where the record is corrected.
  Test data is always left out.
* Each check's count is kept once a day (``data_quality_counts``), so the page shows whether a
  problem shrinks after it was corrected.
* A correction is made where the record is kept (its file, its own desk), with that place's
  rules and audit. Here it is recorded against the flagged record (``data_corrections``): what
  changed, from what to what, why, who and when, and the reports whose figures it touches
  (read from the report field registry, ``field_words``). It shows as fixed the first time the
  check no longer finds the record.
* R-24 is the data quality report: one row per check.

Only the checks of the areas a person views are shown to them, and a value that names a person
or a bank account is masked for a role that does not see it.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, String, and_, cast, exists, func, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.db import session_scope
from app.core.errors import AppError
from app.models import (
    Distribution,
    DistributionItem,
    Document,
    InvestmentCertificate,
    KycVerification,
    OwnershipLedger,
    Property,
    Transaction,
)
from app.models.identity import User
from app.models.payout_methods import UserBankAccount
from app.models.reconciliation import BankStatementLine
from app.models.reports import DataCorrection, DataQualityCount
from app.services.control import certificates, field_words
from app.services.control.access import BANK, DOCUMENTS, PERSONAL, Staff
from app.services.control.export import csv_download
from app.services.control.investor_file import _iso
from app.services.control.investors import _is_investor
from app.services.control.properties import _PUBLISHED, _is_test, _listed
from app.services.control.sql import among

LIST_MAX = 200
REASON_MAX = 1000
VALUE_MAX = 500
KINDS = ("missing", "duplicate", "unlinked")
KIND_LABEL = {"missing": "Missing field", "duplicate": "Duplicate", "unlinked": "Not linked"}


@dataclass(frozen=True)
class Check:
    key: str
    kind: str  # missing | duplicate | unlinked
    label: str
    meaning: str
    field: str  # table.column the check reads
    area: str  # the area that answers for it
    rows: Callable[[], Select]  # (record id as text, user id, property id, detail, time)
    fix: str  # where the record is corrected: "investor", "property" or a Control Center page
    detail_kind: str | None = None  # PERSONAL / BANK / DOCUMENTS: the detail is masked

    @property
    def table(self) -> str:
        return self.field.split(".", 1)[0]


# --------------------------------------------------------------------------- the checks


def _real_user(col: Any) -> Any:
    """Not a test account (DF-02); a row with no person passes."""
    return ~exists().where(User.id == col, User.is_test.is_(True))


def _real_property(col: Any) -> Any:
    return ~exists().where(Property.id == col, _is_test())


def _blank(col: Any) -> Any:
    return func.coalesce(func.btrim(col), "") == ""


def _open_investor() -> Any:
    return and_(_is_investor(), User.closed_at.is_(None), User.is_test.is_(False))


def _missing_user(col: Any) -> Callable[[], Select]:
    def q() -> Select:
        return select(
            cast(User.id, String).label("rid"),
            User.id.label("user_id"),
            literal(None).label("property_id"),
            literal(None, String).label("detail"),
            User.created_at.label("at"),
        ).where(_open_investor(), _blank(col))

    return q


def _published() -> Any:
    return and_(Property.status.in_(_PUBLISHED), _listed(), ~_is_test())


def _no_spv() -> Select:
    return select(
        cast(Property.id, String).label("rid"),
        literal(None).label("user_id"),
        Property.id.label("property_id"),
        literal(None, String).label("detail"),
        Property.created_at.label("at"),
    ).where(
        _published(),
        ~exists().where(Document.property_id == Property.id, Document.type == "spv"),
    )


def _no_developer() -> Select:
    return select(
        cast(Property.id, String).label("rid"),
        literal(None).label("user_id"),
        Property.id.label("property_id"),
        literal(None, String).label("detail"),
        Property.created_at.label("at"),
    ).where(_published(), Property.developer_id.is_(None))


def _no_certificate() -> Select:
    h = certificates._watch_queries(False)["missing"].subquery()
    return select(
        func.concat(cast(h.c.user_id, String), ":", cast(h.c.property_id, String)).label("rid"),
        h.c.user_id.label("user_id"),
        h.c.property_id.label("property_id"),
        func.concat(cast(h.c.units, String), " units").label("detail"),
        literal(None).label("at"),
    )


def _digits(col: Any) -> Any:
    return func.regexp_replace(col, "[^0-9]", "", "g")


def _shared_phone() -> Select:
    phone = _digits(User.phone)
    shared = (
        select(phone.label("v"))
        .where(_open_investor(), func.length(phone) >= 7)
        .group_by(phone)
        .having(func.count(User.id) > 1)
        .subquery()
    )
    return select(
        cast(User.id, String).label("rid"),
        User.id.label("user_id"),
        literal(None).label("property_id"),
        User.phone.label("detail"),
        User.created_at.label("at"),
    ).where(_open_investor(), phone.in_(select(shared.c.v)))


def _shared_applicant() -> Select:
    K = KycVerification
    shared = (
        select(K.provider_applicant_id.label("v"))
        .where(~_blank(K.provider_applicant_id), _real_user(K.user_id))
        .group_by(K.provider_applicant_id)
        .having(func.count(func.distinct(K.user_id)) > 1)
        .subquery()
    )
    return select(
        cast(K.id, String).label("rid"),
        K.user_id.label("user_id"),
        literal(None).label("property_id"),
        K.provider_applicant_id.label("detail"),
        K.created_at.label("at"),
    ).where(K.provider_applicant_id.in_(select(shared.c.v)), _real_user(K.user_id))


def _iban(col: Any) -> Any:
    return func.upper(func.regexp_replace(col, r"\s", "", "g"))


def _shared_bank_account() -> Select:
    B = UserBankAccount
    iban = _iban(B.iban)  # one expression object: GROUP BY must see the same parameters
    shared = (
        select(iban.label("v"))
        .where(~_blank(B.iban), _real_user(B.user_id))
        .group_by(iban)
        .having(func.count(func.distinct(B.user_id)) > 1)
        .subquery()
    )
    return select(
        cast(B.id, String).label("rid"),
        B.user_id.label("user_id"),
        literal(None).label("property_id"),
        B.iban.label("detail"),
        B.created_at.label("at"),
    ).where(iban.in_(select(shared.c.v)), _real_user(B.user_id))


def _wallet_entry_unlinked() -> Select:
    T = Transaction
    return select(
        cast(T.id, String).label("rid"),
        T.user_id.label("user_id"),
        literal(None).label("property_id"),
        func.concat(cast(T.type, String), " ", cast(T.amount, String)).label("detail"),
        T.created_at.label("at"),
    ).where(T.source_type.is_(None), T.status == "completed", _real_user(T.user_id))


def _units_unlinked() -> Select:
    L = OwnershipLedger
    return select(
        cast(L.id, String).label("rid"),
        L.user_id.label("user_id"),
        L.property_id.label("property_id"),
        func.concat(L.reason, " ", cast(L.units, String)).label("detail"),
        L.created_at.label("at"),
    ).where(L.source_type.is_(None), _real_user(L.user_id), _real_property(L.property_id))


def _return_unlinked() -> Select:
    I = DistributionItem  # noqa: E741
    return (
        select(
            cast(I.id, String).label("rid"),
            I.user_id.label("user_id"),
            Distribution.property_id.label("property_id"),
            cast(I.net_amount, String).label("detail"),
            I.created_at.label("at"),
        )
        .join(Distribution, Distribution.id == I.distribution_id)
        .where(
            Distribution.status == "completed",
            I.net_amount > 0,
            I.transaction_id.is_(None),
            _real_user(I.user_id),
            _real_property(Distribution.property_id),
        )
    )


def _bank_line_unmatched() -> Select:
    S = BankStatementLine
    return select(
        cast(S.id, String).label("rid"),
        literal(None).label("user_id"),
        literal(None).label("property_id"),
        func.concat(
            cast(S.booked_on, String),
            " ",
            cast(S.amount, String),
            " ",
            func.coalesce(S.reference, ""),
        ).label("detail"),
        S.created_at.label("at"),
    ).where(S.status == "unmatched")


def _certificate_unlinked() -> Select:
    C = InvestmentCertificate
    return select(
        cast(C.id, String).label("rid"),
        C.user_id.label("user_id"),
        C.property_id.label("property_id"),
        literal(None, String).label("detail"),
        C.created_at.label("at"),
    ).where(
        C.status == "valid",
        C.source_type.is_(None),
        _real_user(C.user_id),
        _real_property(C.property_id),
    )


CHECKS: tuple[Check, ...] = (
    Check(
        "Q-01",
        "missing",
        label="Investors with no country of residence",
        meaning="Open investor accounts whose country of residence is empty: they are left out of every figure by country.",  # noqa: E501
        field="users.country_of_residence",
        area="parties",
        rows=_missing_user(User.country_of_residence),
        fix="investor",
    ),
    Check(
        "Q-02",
        "missing",
        label="Investors with no phone number",
        meaning="Open investor accounts with no phone number to reach them on.",
        field="users.phone",
        area="parties",
        rows=_missing_user(User.phone),
        fix="investor",
    ),
    Check(
        "Q-03",
        "missing",
        label="Published listings with no SPV document",
        meaning="Listings shown on the site with no SPV document on file: they are not counted as contracted (K-07).",  # noqa: E501
        field="documents.type",
        area="properties",
        rows=_no_spv,
        fix="property",
    ),
    Check(
        "Q-04",
        "missing",
        label="Published listings not linked to a developer",
        meaning="Listings shown on the site that are not linked to a saved developer: they are left out of the developer figures.",  # noqa: E501
        field="properties.developer_id",
        area="properties",
        rows=_no_developer,
        fix="property",
    ),
    Check(
        "Q-05",
        "missing",
        label="Holdings with no valid certificate",
        meaning="Units held today with no valid certificate for them.",
        field="investment_certificates.status",
        area="after_sales",
        rows=_no_certificate,
        fix="certificates",
    ),
    Check(
        "Q-06",
        "duplicate",
        label="Investors sharing a phone number",
        meaning="Open investor accounts with the same phone number (digits only): one person may hold two accounts.",  # noqa: E501
        field="users.phone",
        area="parties",
        rows=_shared_phone,
        fix="investor",
        detail_kind=PERSONAL,
    ),
    Check(
        "Q-07",
        "duplicate",
        label="Accounts sharing an identity check",
        meaning="Accounts tied to the same Sumsub applicant: one identity verified for two accounts.",  # noqa: E501
        field="kyc_verifications.provider_applicant_id",
        area="compliance",
        rows=_shared_applicant,
        fix="investor",
        detail_kind=DOCUMENTS,
    ),
    Check(
        "Q-08",
        "duplicate",
        label="Accounts sharing a bank account",
        meaning="Payout bank accounts with the same IBAN saved by different people.",
        field="user_bank_accounts.iban",
        area="finance",
        rows=_shared_bank_account,
        fix="investor",
        detail_kind=BANK,
    ),
    Check(
        "Q-09",
        "unlinked",
        label="Wallet entries with no known event",
        meaning="Wallet entries the platform cannot tie to the event that moved the money (older entries written without one).",  # noqa: E501
        field="transactions.source_type",
        area="finance",
        rows=_wallet_entry_unlinked,
        fix="investor",
    ),
    Check(
        "Q-10",
        "unlinked",
        label="Unit movements with no known event",
        meaning="Lines of the ownership ledger the platform cannot tie to the purchase, installment, trade or transfer behind them.",  # noqa: E501
        field="ownership_ledger.source_type",
        area="after_sales",
        rows=_units_unlinked,
        fix="investor",
    ),
    Check(
        "Q-11",
        "unlinked",
        label="Returns paid with no wallet entry",
        meaning="Lines of a paid distribution with no wallet entry linked to them.",
        field="distribution_items.transaction_id",
        area="finance",
        rows=_return_unlinked,
        fix="investor",
    ),
    Check(
        "Q-12",
        "unlinked",
        label="Bank statement lines not matched",
        meaning="Lines of an imported bank statement not yet matched to what the platform recorded.",  # noqa: E501
        field="bank_statement_lines.status",
        area="finance",
        rows=_bank_line_unmatched,
        fix="reconciliation",
        detail_kind=BANK,  # the statement line's reference, masked as on the reconciliation page
    ),
    Check(
        "Q-13",
        "unlinked",
        label="Certificates with no known source",
        meaning="Valid certificates the platform cannot tie to the purchase or transfer they were issued for.",  # noqa: E501
        field="investment_certificates.source_type",
        area="after_sales",
        rows=_certificate_unlinked,
        fix="investor",
    ),
)
BY_KEY = {c.key: c for c in CHECKS}


def reports_of(check: Check) -> list[str]:
    """The reports with a column read from the check's field (or, for a field no column reads
    by name, from its table)."""
    by_field, by_table = [], []
    for code, columns in field_words.COLUMNS.items():
        sources = " ".join(f.source for f in columns.values())
        if check.field in sources:
            by_field.append(code)
        elif f"{check.table}." in sources:
            by_table.append(code)
    return sorted(by_field or by_table)


# --------------------------------------------------------------------------- reading


AREAS_OF_CHECKS = tuple(sorted({c.area for c in CHECKS}))


def _visible(staff: Staff) -> list[Check]:
    """The checks of the areas the person views; none at all is refused (the menu's rule)."""
    checks = [c for c in CHECKS if staff.can_view(c.area)]
    if not checks:
        raise AppError("CC_FORBIDDEN", "Your role does not open data quality.", status_code=403)
    return checks


def _get(staff: Staff, key: str, *, act: bool = False) -> Check:
    check = BY_KEY.get(key)
    if check is None:
        raise AppError("CC_NOT_FOUND", "No such check.", status_code=404)
    staff.require(check.area, act=act)
    return check


async def _count(session: AsyncSession, check: Check) -> int:
    q = check.rows().subquery()
    return int(await session.scalar(select(func.count()).select_from(q)) or 0)


async def _flagged(session: AsyncSession, check: Check, rids: set[str]) -> set[str]:
    if not rids:
        return set()
    q = check.rows().subquery()
    return set(await session.scalars(select(q.c.rid).where(among(q.c.rid, rids))))


async def _mark_fixed(session: AsyncSession, checks: list[Check], now: dt.datetime) -> None:
    """Corrections whose record the check no longer finds are fixed from now."""
    for check in checks:
        open_ = list(
            await session.scalars(
                select(DataCorrection).where(
                    DataCorrection.check_key == check.key, DataCorrection.fixed_at.is_(None)
                )
            )
        )
        if not open_:
            continue
        still = await _flagged(session, check, {c.record_id for c in open_})
        for c in open_:
            if c.record_id not in still:
                c.fixed_at = now


async def capture(session: AsyncSession, now: dt.datetime | None = None) -> dict[str, int]:
    """Keep today's count of every check (once a day; a second run the same day keeps the
    first) and mark the corrections that have taken effect. Returns the counts it made."""
    now = now or dt.datetime.now(dt.UTC)
    day = now.date()
    done = set(
        await session.scalars(select(DataQualityCount.check_key).where(DataQualityCount.day == day))
    )
    made: dict[str, int] = {}
    for check in CHECKS:
        if check.key in done:
            continue
        made[check.key] = await _count(session, check)
        await session.execute(
            insert(DataQualityCount)
            .values(day=day, check_key=check.key, count=made[check.key])
            .on_conflict_do_nothing()
        )
    await _mark_fixed(session, list(CHECKS), now)
    return made


async def run_daily() -> int:
    """Cron (inside the downloads cron): today's counts, kept once a day."""
    async with session_scope() as session:
        return len(await capture(session))


HISTORY_SLACK = 3  # days: a past count may come from this many days before the day asked


async def _history(session: AsyncSession, keys: list[str], day: dt.date) -> dict[str, int]:
    """The count each check had on that day, or on the closest day before it that was kept
    (at most HISTORY_SLACK days earlier); none, and so "not available", otherwise."""
    found = await session.execute(
        select(DataQualityCount.check_key, DataQualityCount.count)
        .distinct(DataQualityCount.check_key)
        .where(
            among(DataQualityCount.check_key, keys),
            DataQualityCount.day <= day,
            DataQualityCount.day >= day - dt.timedelta(days=HISTORY_SLACK),
        )
        .order_by(DataQualityCount.check_key, DataQualityCount.day.desc())
    )
    return {k: int(n) for k, n in found.all()}


async def _correction_counts(session: AsyncSession, keys: list[str]) -> dict[str, tuple[int, int]]:
    found = await session.execute(
        select(
            DataCorrection.check_key,
            func.count(),
            func.count().filter(DataCorrection.fixed_at.is_not(None)),
        )
        .where(among(DataCorrection.check_key, keys))
        .group_by(DataCorrection.check_key)
    )
    return {k: (int(n), int(f)) for k, n, f in found.all()}


def _check_out(check: Check) -> dict[str, Any]:
    return {
        "key": check.key,
        "kind": check.kind,
        "label": check.label,
        "meaning": check.meaning,
        "table": check.table,
        "field": check.field,
        "area": check.area,
        "fix": check.fix,
        "reports": reports_of(check),
    }


async def overview(session: AsyncSession, staff: Staff) -> dict[str, Any]:
    """Every check the person's areas show, with its count now, a week and a month ago, and
    its corrections."""
    checks = _visible(staff)
    now = dt.datetime.now(dt.UTC)
    made = await capture(session, now)
    keys = [c.key for c in checks]
    week = await _history(session, keys, now.date() - dt.timedelta(days=7))
    month = await _history(session, keys, now.date() - dt.timedelta(days=30))
    fixes = await _correction_counts(session, keys)
    out = []
    for c in checks:
        recorded, fixed = fixes.get(c.key, (0, 0))
        out.append(
            {
                **_check_out(c),
                "count": made[c.key] if c.key in made else await _count(session, c),
                "week_ago": week.get(c.key),
                "month_ago": month.get(c.key),
                "corrections": recorded,
                "fixed": fixed,
            }
        )
    return {"checks": out, "at": _iso(now)}


async def _people(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, User]:
    if not ids:
        return {}
    return {u.id: u for u in await session.scalars(select(User).where(among(User.id, ids)))}


async def _titles(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    found = await session.execute(
        select(Property.id, Property.title).where(among(Property.id, ids))
    )
    return {i: t for i, t in found.all()}


def _correction_out(staff: Staff, c: DataCorrection, kind: str | None) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "check": c.check_key,
        "record_id": c.record_id,
        "field": c.field,
        "before": staff.show(c.before, kind),
        "after": staff.show(c.after, kind),
        "reason": c.reason,
        "reports": list(c.reports),
        "corrected_at": _iso(c.corrected_at),
        "fixed_at": _iso(c.fixed_at),
    }


def _value_kind(check: Check) -> str | None:
    """What a correction's before / after values are: a check on a person's own field holds
    personal data; a duplicate holds the kind of its shared value."""
    if check.detail_kind:
        return check.detail_kind
    return PERSONAL if check.table == "users" else None


async def records(session: AsyncSession, staff: Staff, key: str) -> dict[str, Any]:
    """The records a check finds now (the first LIST_MAX, newest first), each with where it
    is corrected and the corrections recorded against it."""
    check = _get(staff, key)
    q = check.rows().subquery()
    total = int(await session.scalar(select(func.count()).select_from(q)) or 0)
    rows = (
        await session.execute(
            select(q).order_by(q.c.at.desc().nulls_last(), q.c.rid).limit(LIST_MAX)
        )
    ).all()
    people = await _people(session, {r.user_id for r in rows if r.user_id})
    titles = await _titles(session, {r.property_id for r in rows if r.property_id})
    fixes: dict[str, list[DataCorrection]] = {}
    for c in await session.scalars(
        select(DataCorrection)
        .where(
            DataCorrection.check_key == key,
            among(DataCorrection.record_id, {r.rid for r in rows}),
        )
        .order_by(DataCorrection.corrected_at.desc())
    ):
        fixes.setdefault(c.record_id, []).append(c)
    kind = _value_kind(check)
    out = []
    for r in rows:
        u = people.get(r.user_id) if r.user_id else None
        out.append(
            {
                "record_id": r.rid,
                "person": (
                    {
                        "id": str(u.id),
                        "name": staff.show(u.full_name, PERSONAL),
                        "email": staff.show(u.email, PERSONAL),
                    }
                    if u
                    else None
                ),
                "property": (
                    {"id": str(r.property_id), "title": titles.get(r.property_id)}
                    if r.property_id
                    else None
                ),
                "detail": staff.show(r.detail, check.detail_kind, "phone")
                if check.detail_kind == PERSONAL
                else staff.show(r.detail, check.detail_kind),
                "at": _iso(r.at),
                "corrections": [_correction_out(staff, c, kind) for c in fixes.get(r.rid, [])],
            }
        )
    return {
        "check": _check_out(check),
        "total": total,
        "shown": len(out),
        "rows": out,
        "can_record": staff.can_act(check.area),
        "opens_file": staff.can_view("parties" if check.fix == "investor" else "properties"),
    }


_TABLES: dict[str, Any] = {
    "users": User,
    "properties": Property,
    "documents": Property,  # Q-03's record is the listing
    "kyc_verifications": KycVerification,
    "user_bank_accounts": UserBankAccount,
    "transactions": Transaction,
    "ownership_ledger": OwnershipLedger,
    "distribution_items": DistributionItem,
    "bank_statement_lines": BankStatementLine,
    "investment_certificates": InvestmentCertificate,
}


async def _exists(session: AsyncSession, check: Check, rid: str) -> bool:
    """Whether the record a check names (no longer flagged) is there at all."""
    try:
        if check.key == "Q-05":  # a holding: user and property
            user, prop = (uuid.UUID(x) for x in rid.split(":"))
            return bool(
                await session.scalar(
                    select(exists().where(User.id == user)).where(
                        exists().where(Property.id == prop)
                    )
                )
            )
        model = _TABLES[check.table]
        return (await session.get(model, uuid.UUID(rid))) is not None
    except (ValueError, KeyError):
        return False


def _text(value: str | None, limit: int, too_long: str) -> str | None:
    v = (value or "").strip()
    if len(v) > limit:
        raise AppError("CC_BAD_INPUT", too_long, status_code=422)
    return v or None


async def record_correction(
    session: AsyncSession,
    staff: Staff,
    key: str,
    *,
    record_id: str,
    before: str | None,
    after: str | None,
    reason: str,
    ip: str | None = None,
) -> dict[str, Any]:
    """Record a correction made to a flagged record. It shows as fixed once the check no
    longer finds the record (at once, when it was corrected before it was recorded)."""
    check = _get(staff, key, act=True)
    rid = (record_id or "").strip()
    if not rid or len(rid) > 100:
        raise AppError("CC_BAD_INPUT", "Choose the record that was corrected.", status_code=422)
    why = _text(reason, REASON_MAX, "The reason is too long.")
    if not why:
        raise AppError("CC_BAD_INPUT", "Say what was corrected and why.", status_code=422)
    now = dt.datetime.now(dt.UTC)
    still = await _flagged(session, check, {rid})
    if rid not in still and not await _exists(session, check, rid):
        raise AppError("CC_NOT_FOUND", "No such record.", status_code=404)
    twin = await session.scalar(
        select(DataCorrection.id).where(
            DataCorrection.check_key == check.key,
            DataCorrection.record_id == rid,
            DataCorrection.fixed_at.is_(None),
        )
    )
    if twin is not None:
        raise AppError(
            "CC_CONFLICT",
            "A correction of this record is already waiting to take effect.",
            status_code=409,
        )
    row = DataCorrection(
        check_key=check.key,
        record_id=rid,
        field=check.field,
        before=_text(before, VALUE_MAX, "The value before is too long."),
        after=_text(after, VALUE_MAX, "The value after is too long."),
        reason=why,
        reports=reports_of(check),
        corrected_by=staff.user_id,
        corrected_at=now,
        fixed_at=None if rid in still else now,
    )
    session.add(row)
    await session.flush()
    await write_audit(
        session,
        action="cc.data_correction_recorded",
        entity_type="data_correction",
        entity_id=str(row.id),
        actor_id=staff.user_id,
        # the values themselves stay in the correction (masked by role when shown)
        after={
            "check": check.key,
            "record_id": rid,
            "field": row.field,
            "reports": row.reports,
            "fixed": row.fixed_at is not None,
        },
        ip=ip,
    )
    return _correction_out(staff, row, _value_kind(check))


async def corrections(session: AsyncSession, staff: Staff) -> dict[str, Any]:
    """The corrections recorded on the checks the person sees, newest first."""
    checks = {c.key: c for c in _visible(staff)}
    found = list(
        await session.scalars(
            select(DataCorrection)
            .where(among(DataCorrection.check_key, list(checks)))
            .order_by(DataCorrection.corrected_at.desc())
            .limit(LIST_MAX)
        )
    )
    by = await _people(session, {c.corrected_by for c in found if c.corrected_by})
    out = []
    for c in found:
        who = by.get(c.corrected_by) if c.corrected_by else None
        out.append(
            {
                **_correction_out(staff, c, _value_kind(checks[c.check_key])),
                "label": checks[c.check_key].label,
                "by": who.email if who else None,  # staff address: shown to staff as is
            }
        )
    return {"rows": out}


# --------------------------------------------------------------------------- R-24

HEADER = [
    "Check",
    "Kind",
    "What it finds",
    "Table",
    "Field",
    "Records now",
    "A week ago",
    "A month ago",
    "Corrections recorded",
    "Corrections in effect",
    "Reports affected",
]


async def export_csv(
    session: AsyncSession, staff: Staff, *, ip: str | None = None
) -> tuple[bytes, str]:
    """R-24: one row per check the person sees. A count not kept on that day is left empty
    (not available), never 0."""
    staff.require_export_any(*AREAS_OF_CHECKS)
    data = await overview(session, staff)
    data["checks"] = [c for c in data["checks"] if staff.can_export(c["area"])]
    return await csv_download(
        session,
        staff,
        list_key="data_quality",
        title="Data quality",
        entity_type="data_quality",
        filters_text="test data left out",
        header=HEADER,
        rows=[
            [
                c["key"] + " " + c["label"],
                KIND_LABEL[c["kind"]],
                c["meaning"],
                c["table"],
                c["field"],
                c["count"],
                "" if c["week_ago"] is None else c["week_ago"],
                "" if c["month_ago"] is None else c["month_ago"],
                c["corrections"],
                c["fixed"],
                " ".join(c["reports"]),
            ]
            for c in data["checks"]
        ],
        ip=ip,
    )


__all__ = [
    "BY_KEY",
    "CHECKS",
    "Check",
    "HEADER",
    "KINDS",
    "capture",
    "corrections",
    "export_csv",
    "overview",
    "record_correction",
    "records",
    "reports_of",
    "run_daily",
]
