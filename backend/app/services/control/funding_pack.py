"""S-57: the funding pack (P6-6, P6-7; R-25, R-26; REQ-116 … REQ-119, AC-23).

A dated pack of the platform's figures for a funding or due diligence review, in one table the
three file formats share: each line is in a section, the sections in the order of REQ-116, then
the attachments of REQ-117. The reference date ends the period the pack covers; a figure of what
stands now is as at the moment the file is made, and the file says so.

* Growth, sales, collection and revenue; the property portfolio; investor activity; installments
  and arrears; the secondary market, liquidity and brokerage: the executive summary's figures
  (R-27, the same records as the dashboard's cards), each in its section.
* Financial reconciliation: the bank statement lines that do not agree and the records the bank
  does not show (S-36), and the platform-wide money checks (``reconciliation_service``).
* Ownership reconciliation: the ledger against the units each listing has issued and against
  the certificates (the register's watchlist).
* Attached: the indicator definitions and their sources (S-50), the data still being completed
  (S-51's checks), and an index of the operational documents behind the figures (each listing's
  documents and the approved reports).

Two versions (REQ-118). The internal one (R-25) adds the detail: each listing, each overdue band,
each document and each approved report by name. The external one (R-26) has totals only, and
before it is made every cell is checked for personal data (AC-23): a person's name, an email, a
bank account number, a phone number, a record id or a link. A pack that fails is refused, never
cut; the file says the check passed and how many cells it read. Neither version names a person:
the pack is made of figures, listings, companies and documents of listings only, never a
member's own document.

The pack is a report of the reports area: a role that downloads from it reads the whole pack
(the figures come from the dashboard, the finance and the after-sales areas, read for the pack
only, in totals). Approved in Downloads, it is kept in Approved reports (S-53) with its date and
fingerprint (REQ-119).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import re
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import Document, Property, User
from app.models.reports import ReportRun
from app.services import reconciliation_service
from app.services.control import (
    archive,
    certificates,
    dictionary,
    kpis,
    quality,
    reconciliation,
    reports,
)
from app.services.control.access import Staff
from app.services.control.export import csv_download

AREA = "reports"
HEADER: tuple[str, ...] = (
    "Section",
    "Item",
    "Indicator code",
    "Measured",
    "Currency",
    "Value",
    "The period before",
    "Difference",
    "Difference (%)",
    "Details",
)
GROWTH = "Growth, sales, collection and revenue"
PORTFOLIO = "Property portfolio"
INVESTORS = "Investor activity"
INSTALLMENTS = "Installments and arrears"
MARKETS = "Secondary market, liquidity and brokerage"
COSTS = "Costs, service providers and technical commitments"
MONEY = "Financial reconciliation"
OWNERSHIP = "Ownership reconciliation"
DEFINITIONS = "Attached: indicator definitions and their sources (S-50)"
COMPLETION = "Attached: data still being completed (S-51)"
DOCUMENTS = "Attached: index of the operational documents"
SECTIONS = (
    GROWTH,
    PORTFOLIO,
    INVESTORS,
    INSTALLMENTS,
    MARKETS,
    COSTS,
    MONEY,
    OWNERSHIP,
    DEFINITIONS,
    COMPLETION,
    DOCUMENTS,
)
_SECTION_OF = {
    **dict.fromkeys(("K-01", "K-12", "K-13", "K-19", "K-21", "K-23"), GROWTH),
    **dict.fromkeys(("K-05", "K-06", "K-07", "K-08", "K-11", "K-22"), PORTFOLIO),
    **dict.fromkeys(("K-02", "K-03", "K-04", "K-09", "K-10", "K-26"), INVESTORS),
    **dict.fromkeys(("K-14", "K-15"), INSTALLMENTS),
    **dict.fromkeys(("K-16", "K-17", "K-18", "K-20", "K-24", "K-25"), MARKETS),
    **dict.fromkeys(("K-31", "K-32", "K-33", "K-34", "K-35", "K-36", "K-37"), COSTS),
}
# the platform-wide checks: the money ones, and those of who owns what
_OWNERSHIP_CHECKS = {"property_units", "ownership_nonneg", "family_pending"}
_CHECK_WORDS = {
    "wallet_balance": "Wallets whose balance is not the sum of their entries",
    "pending_balance": "Wallets whose amount held is not their withdrawals under way",
    "property_units": "Listings whose units do not add up (for sale, reserved, issued, in plans)",
    "ownership_nonneg": "Holdings below zero units",
    "family_pending": "Family transfers waiting on more units than the holder has",
    "distribution_split": "Distributions whose lines do not add up to the amount paid out",
    "distribution_paid": "Distribution lines without the wallet entry that paid them",
}
_WATCH_WORDS = {
    "missing": "Units held without a valid certificate",
    "outdated": "Valid certificates that no longer say what is held",
    "no_units": "Valid certificates of a holder who holds no units",
}
_BANK_WORDS = {
    "unmatched": "Bank statement lines not matched to a record",
    "duplicate": "Bank statement lines marked as a duplicate",
    "reversed": "Bank statement lines marked as reversed",
    "excluded": "Bank statement lines set aside",
}
_NOW = "as it stands now"
_BANDS = ("1-30", "31-60", "61-90", "over 90")
# who downloaded the external pack: never their email (AC-23)
EXTERNAL_BY = "Capimax PropShare staff"
_OVER = "over the period"
_REC = "as it stands now"


def _reader(staff: Staff) -> Staff:
    """The rights the pack reads its figures with: the person's own, and a view of the areas
    the pack is made of (never more of what they see: masking stays theirs). The file is
    handed over on the reports area's download right alone."""
    areas = dict(staff.areas)
    for a in ("overview", "finance", "after_sales", "properties"):
        if areas.get(a, "none") == "none":
            areas[a] = "view"
    return dataclasses.replace(staff, areas=areas, downloaded_from=[])


def _line(section: str, item: str, code: str = "", measured: str = _NOW, **kw: Any) -> list[Any]:
    return [
        section,
        item,
        code,
        measured,
        kw.get("currency", ""),
        kw.get("value", ""),
        kw.get("before", ""),
        kw.get("difference", ""),
        kw.get("pct", ""),
        kw.get("details", ""),
    ]


# ----------------------------------------------------------------------- the figures
async def _figures(
    session: AsyncSession,
    reader: Staff,
    start: dt.date | None,
    end: dt.date | None,
    include_test: bool,
    country: str | None,
) -> tuple[dict[str, list[list[Any]]], str]:
    rows, words = await kpis.summary(
        session,
        reader,
        start=start,
        end=end,
        include_test=include_test,
        property_country=country,
        investor_country=None,
    )
    out: dict[str, list[list[Any]]] = {s: [] for s in SECTIONS}
    for _screen, code, label, measured, currency, now, before, diff, pct, counts in rows:
        out[_SECTION_OF.get(code, GROWTH)].append(
            _line(
                _SECTION_OF.get(code, GROWTH),
                label,
                code,
                measured,
                currency=currency,
                value=now,
                before=before,
                difference=diff,
                pct=pct,
                details=counts,
            )
        )
    return out, words


async def _listings(
    session: AsyncSession, include_test: bool, country: str | None
) -> list[list[Any]]:
    """The internal pack: each published listing with its units and value."""
    f = kpis.FIGURES["published"]
    where = " AND CAST(r.property_country AS text) = :pc" if country else ""
    lo, hi = kpis._window(None, None)
    rows = (
        await session.execute(
            text(
                "SELECT r.title, r.property_country, r.developer_name, r.state, r.build,"
                " r.currency, r.value, r.units, r.units_left"
                f" FROM ({f.sql(include_test)}) r WHERE TRUE{where} ORDER BY r.title"
            ),
            kpis._params(lo, hi, {"pc": country} if country else None),
        )
    ).all()
    out = []
    for title, where_, developer, state, build, currency, value, units, left in rows:
        sold = (units or 0) - (left or 0)
        out.append(
            _line(
                PORTFOLIO,
                title,
                "K-05",
                currency=currency or "",
                value=kpis._money_text(value) if value is not None else "",
                details=(
                    f"Units offered {units or 0}, taken (sold or reserved) {sold}, for sale"
                    f" {left or 0}; country: {where_ or 'not recorded'}; developer:"
                    f" {developer or 'none'}; listing:"
                    f" {state}; building: {kpis.CONSTRUCTION_LABEL.get(build, build or '')}."
                ),
            )
        )
    return out


async def _overdue_bands(
    session: AsyncSession,
    reader: Staff,
    include_test: bool,
    country: str | None,
) -> list[list[Any]]:
    """The internal pack: the overdue amount by how late, as the arrears screen shows it."""
    f = kpis.FIGURES["overdue"]
    lo, hi = kpis._window(None, None)
    where, params = ("", {})
    if country:
        where, params = " AND CAST(r.property_country AS text) = :pc", {"pc": country}
    b = await kpis.breakdown(session, reader, f, "age", include_test, lo, hi, 0, where, params)
    b["rows"].sort(key=lambda x: _BANDS.index(x["value"]) if x["value"] in _BANDS else 99)
    return [
        _line(
            INSTALLMENTS,
            f"Overdue {r['value']} days" if r["value"] != "over 90" else "Overdue over 90 days",
            "K-15",
            currency=r["currency"] or "",
            value=r["figure"],
            details="Installments of running plans past their due date and not paid, with"
            " their fees, by how many days late.",
        )
        for r in b["rows"]
    ]


async def _commissions(
    session: AsyncSession,
    lo: dt.datetime,
    hi: dt.datetime,
    include_test: bool,
) -> list[list[Any]]:
    """Brokerage: the commissions earned in the period, by where they stand."""
    test = (
        ""
        if include_test
        else " AND NOT coalesce(b.is_test, false) AND NOT coalesce(cl.is_test, false)"
    )
    rows = (
        await session.execute(
            text(
                "SELECT c.status, count(*), coalesce(sum(c.commission_amount), 0)"
                " FROM broker_commissions c JOIN users b ON b.id = c.broker_id"
                " LEFT JOIN users cl ON cl.id = c.client_id"
                f" WHERE c.created_at >= :lo AND c.created_at < :hi{test}"
                " GROUP BY c.status ORDER BY c.status"
            ),
            {"lo": lo, "hi": hi},
        )
    ).all()
    out = []
    for status, n, amount in rows or [("paid", 0, 0)]:
        out.append(
            _line(
                MARKETS,
                f"Broker commissions {status}",
                measured=_OVER,
                currency="USD",
                value=kpis._money_text(amount),
                details=f"{n} commission(s) brokers earned in the period on their clients'"
                " purchases, at their amount.",
            )
        )
    return out


async def _money_checks(
    session: AsyncSession, reader: Staff, include_test: bool
) -> tuple[list[list[Any]], list[list[Any]]]:
    """The bank against the records (S-36) and the platform-wide checks, in totals."""
    diff = await reconciliation.differences(session, reader, include_test=include_test)
    money: list[list[Any]] = []
    for state, part in diff["lines"].items():
        details = "; ".join(
            f"{x['currency']}: in {x['money_in']}, out {x['money_out']}"
            for x in part["by_currency"]
        )
        money.append(
            _line(
                MONEY,
                _BANK_WORDS.get(state, state),
                measured=_REC,
                value=part["count"],
                details=(details + "." if details else "None.")
                + (f" Oldest booked on {part['oldest']}." if part["oldest"] else ""),
            )
        )
    for key, words in (
        ("deposits_not_on_statement", "Bank deposits recorded that no statement line shows"),
        ("withdrawals_not_on_statement", "Bank withdrawals paid that no statement line shows"),
    ):
        part = diff[key]
        money.append(
            _line(
                MONEY,
                words,
                measured=_REC,
                value=part["count"],
                details=f"Amount {part['amount']} USD, within the statements imported so far.",
            )
        )
    owned: list[list[Any]] = []
    run = await reconciliation_service.run(session)
    for c in run["checks"]:
        section = OWNERSHIP if c["name"] in _OWNERSHIP_CHECKS else MONEY
        (owned if section == OWNERSHIP else money).append(
            _line(
                section,
                _CHECK_WORDS.get(c["name"], c["name"]),
                measured=_REC,
                value=c["drift_count"],
                details="Records that break the rule; none is the expected answer.",
            )
        )
    for kind, query in certificates._watch_queries(include_test).items():
        n = await session.scalar(select(func.count()).select_from(query.subquery()))
        owned.append(
            _line(
                OWNERSHIP,
                _WATCH_WORDS[kind],
                measured=_REC,
                value=int(n or 0),
                details="The ownership ledger against the certificate register (S-26's"
                " watchlist); none is the expected answer.",
            )
        )
    return money, owned


# ------------------------------------------------------------------------ attachments
def _definitions() -> list[list[Any]]:
    return [
        _line(
            DEFINITIONS,
            k.label,
            k.code,
            "",
            details=f"{k.description} How: {k.calculation} Read from: {', '.join(k.sources)}.",
        )
        for k in dictionary.KPIS
    ]


async def _completion(session: AsyncSession) -> list[list[Any]]:
    out = []
    for c in quality.CHECKS:
        out.append(
            _line(
                COMPLETION,
                c.label,
                measured=_REC,
                value=await quality._count(session, c),
                details=f"{c.meaning} Field: {c.field}.",
            )
        )
    return out


async def _documents(
    session: AsyncSession,
    staff: Staff,
    external: bool,
    include_test: bool,
    country: str | None,
    hi: dt.datetime,
) -> list[list[Any]]:
    """The listings' own documents (never a member's) and the approved reports the person may
    read (each by its code and the library's title: a report's own title can name a member),
    both as they stood at the reference date."""
    D, P = Document, Property
    real = [
        D.user_id.is_(None),
        D.investment_id.is_(None),
        D.property_id.is_not(None),
        D.created_at < hi,
    ]
    if not include_test:
        real += [
            P.is_test.is_(False),
            ~P.content.contains({"sample": True}),
        ]
    if country:
        real.append(text(kpis._country("properties.country") + " = :pc").bindparams(pc=country))
    out: list[list[Any]] = []
    runs = [
        run
        for run in await session.scalars(
            select(ReportRun)
            .where(ReportRun.approved_at < hi)
            .order_by(ReportRun.approved_at.desc())
        )
        if archive._readable(staff, run)
    ]

    def named(code: str | None) -> str:
        r = reports.BY_CODE.get(code or "")
        return f"{code} {r.title}" if r else "a list or built report of the Control Center"

    if external:
        for kind, n, last in await session.execute(
            select(D.type, func.count(), func.max(D.created_at))
            .join(P, P.id == D.property_id)
            .where(*real)
            .group_by(D.type)
            .order_by(D.type)
        ):
            out.append(
                _line(
                    DOCUMENTS,
                    f"Listing documents: {kind}",
                    measured=_REC,
                    value=int(n),
                    details=f"The latest added on {last.date().isoformat()}.",
                )
            )
        by_code: dict[str, list[ReportRun]] = {}
        for run in runs:
            by_code.setdefault(run.code or "", []).append(run)
        for code in sorted(by_code):
            kept = by_code[code]
            r = reports.BY_CODE.get(code)
            out.append(
                _line(
                    DOCUMENTS,
                    f"Approved reports: {r.title if r else 'built reports'}",
                    measured=_REC,
                    value=len(kept),
                    details=f"The latest approved on {kept[0].approved_at.date().isoformat()}.",
                )
            )
        return out
    for kind, title, listing, issuer, issued, added in await session.execute(
        select(D.type, D.title, P.title, D.issuer, D.issued_on, D.created_at)
        .join(P, P.id == D.property_id)
        .where(*real)
        .order_by(P.title, D.type, D.title)
    ):
        out.append(
            _line(
                DOCUMENTS,
                title,
                measured=_REC,
                details=f"Listing: {listing}; kind: {kind}; issued by: {issuer or 'not recorded'};"
                f" issued on: {issued.isoformat() if issued else 'not recorded'}; added on"
                f" {added.date().isoformat()}.",
            )
        )
    for run in runs:
        out.append(
            _line(
                DOCUMENTS,
                f"Approved report: {named(run.code)}",
                measured=_REC,
                value=run.rows,
                details=f"Rows {run.rows}. Approved on {run.approved_at.date().isoformat()};"
                f" SHA-256 {run.file_sha256[:16]}…",
            )
        )
    return out


# --------------------------------------------------------- AC-23: no personal data out
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30}\b")
# with its country code (+20 100 …), or ten digits or more in one run (01001234567): a date
# and a time (2026-11-30 12:00) or an amount (1234567890.00) is not one
_PHONE = re.compile(r"(?<![\w.+])(?:\+\d[\d\s-]{7,16}\d|\d{10,15})(?![\w.])")
_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_LINK = re.compile(r"https?://|www\.", re.I)
_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


async def personal_data_check(
    session: AsyncSession,
    rows: list[list[Any]],
    *,
    data_sections: frozenset[str] = frozenset({DOCUMENTS}),
    head: dict[str, str] | None = None,
) -> tuple[int, list]:
    """Every text cell read for what must never leave in the external pack: an email, a bank
    account number (IBAN), a phone number, a record id or a link anywhere, the head of the
    file included; and a member's name (two words or more, as registered on an open, real
    account) in the cells that come from the records (``data_sections``), not in the pack's
    own fixed words, where a name made of common words would stop every pack. The cells read,
    and each finding as (section, column, what): never the value itself."""
    names = sorted(
        {
            " ".join(n.split()).lower()
            for (n,) in await session.execute(
                select(User.full_name).where(
                    User.full_name.is_not(None),
                    User.closed_at.is_(None),
                    User.is_test.is_(False),
                )
            )
            if n and len(n.strip()) >= 5 and len(n.split()) >= 2
        },
        key=len,
        reverse=True,
    )
    # a whole name, word for word (one pattern for every member)
    named = (
        re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, names)) + r")(?!\w)") if names else None
    )
    found: list[tuple[str, str, str]] = []
    cells = 0
    lines = [("the head of the file", list(head or {}), list((head or {}).values()), False)]
    lines += [(row[0], HEADER, row, row[0] in data_sections) for row in rows]
    for section, heads, values, data in lines:
        for col, v in zip(heads, values, strict=True):
            s = "" if v is None else str(v)
            if not s or _NUMBER.match(s):
                continue
            cells += 1
            low = " ".join(s.split()).lower()
            for what, hit in (
                ("an email", _EMAIL.search(s)),
                ("a bank account number", _IBAN.search(s)),
                ("a phone number", _PHONE.search(s)),
                ("a record id", _UUID.search(s)),
                ("a link", _LINK.search(s)),
                ("a member's name", named.search(low) if named and data else None),
            ):
                if hit:
                    found.append((section, col, what))
    return cells, found


# ------------------------------------------------------------------------------- the pack
async def pack(
    session: AsyncSession,
    staff: Staff,
    *,
    external: bool,
    start: dt.date | None = None,
    end: dt.date | None = None,
    include_test: bool = False,
    property_country: str | None = None,
) -> tuple[list[list[Any]], str]:
    staff.require(AREA)
    reader = _reader(staff)
    today = dt.datetime.now(dt.UTC).date()
    if end is not None and end > today:
        raise AppError(
            "CC_BAD_FILTER", "The reference date cannot be after today.", status_code=422
        )
    end = end or today
    start = start or (end - dt.timedelta(days=364))
    country = kpis._country_code(
        property_country, "Choose the country of the property from the list."
    )
    lo, hi = kpis._window(start, end)
    by, words = await _figures(session, reader, start, end, include_test, country)
    if not external:
        by[PORTFOLIO] += await _listings(session, include_test, country)
        by[INSTALLMENTS] += await _overdue_bands(session, reader, include_test, country)
    if country is None:  # a commission has no listing of its own to narrow it by
        by[MARKETS] += await _commissions(session, lo, hi, include_test)
    money, owned = await _money_checks(session, reader, include_test)
    by[MONEY] += money
    by[OWNERSHIP] += owned
    by[DEFINITIONS] += _definitions()
    by[COMPLETION] += await _completion(session)
    by[DOCUMENTS] += await _documents(session, staff, external, include_test, country, hi)
    rows = [r for s in SECTIONS for r in by[s]]
    notes = [
        f"reference date {end.isoformat()}",
        words,
        "the reconciliation, ownership and completion checks are as they stand now, for every"
        " country (the platform-wide money and ownership checks read every record, test data"
        " included)",
        *(
            ["broker commissions left out, as they cannot be narrowed by country"]
            if country
            else []
        ),
        "internal version: in detail" if not external else "external version: totals only",
    ]
    if external:
        head = {"Filters": "; ".join(notes), "Extracted by": EXTERNAL_BY}
        cells, found = await personal_data_check(session, rows, head=head)
        if found:
            kinds = sorted({f"{what} in {section} ({col})" for section, col, what in found})
            raise AppError(
                "CC_PACK_PERSONAL_DATA",
                "The external pack was not made: it would show "
                + "; ".join(kinds[:5])
                + ". Correct the source or take the internal pack.",
                status_code=409,
            )
        notes.append(
            f"personal data check passed: no name, email, bank account, phone number, record id"
            f" or link in the {cells} text cells read"
        )
    return rows, "; ".join(notes)


async def pack_csv(
    session: AsyncSession,
    staff: Staff,
    *,
    external: bool,
    start: dt.date | None = None,
    end: dt.date | None = None,
    include_test: bool = False,
    property_country: str | None = None,
    ip: str | None = None,
) -> tuple[bytes, str]:
    staff.require_export(AREA)
    rows, words = await pack(
        session,
        staff,
        external=external,
        start=start,
        end=end,
        include_test=include_test,
        property_country=property_country,
    )
    code, version = ("R-26", "external") if external else ("R-25", "internal")
    return await csv_download(
        session,
        staff,
        list_key=f"funding_pack_{version}",
        title=f"Funding pack, {version} ({code})",
        entity_type="cc_list",
        entity_id=code,
        filters_text=words,
        extracted_by=EXTERNAL_BY if external else None,
        header=list(HEADER),
        rows=rows,
        ip=ip,
        file_stem=f"funding-pack-{version}",
    )
