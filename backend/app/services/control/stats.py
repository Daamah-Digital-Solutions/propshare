"""S-45: statistics by category (REQ-014 … REQ-017, REQ-020, REQ-024).

Every category the platform records is defined here once: the rows it counts, how its test
data is told apart (DF-02), and the columns it is broken down by: its state, the country
(where the party lives, or the property's country for a listing) and the month (of the date
the period filters on). A count and the list it opens are the same query, so they can never
disagree: clicking any count lists exactly those rows, and each row opens its record's file.

The rows follow the category's own Control Center list where there is one (its total is checked
against that list's in the tests); the categories with no list of their own (purchases,
holdings) are defined in the words beside them.

Parties are counted once within a count (REQ-024): beside the number of records, the number of
different people they are about (for a trade, its seller and its buyer). For brokers,
developers, owners and liquidity providers the number active in the period is given too
(REQ-020), with what "active" means in words.

Smart contracts (REQ-016) do not exist on PropShare (no blockchain), so there is no category.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.services.control import sales_rule
from app.services.control.access import PERSONAL, Staff
from app.services.control.dates import day_after, day_start

PAGE = 100
OFFSET_MAX = 100_000
GROUPS_MAX = 200  # distinct values shown per breakdown (the rest are still in the total)
PERIOD_MAX_DAYS = 3660

_TEST_USERS = "(SELECT id FROM users WHERE is_test)"
_TEST_PROPS = """(SELECT id FROM properties WHERE is_test OR content @> '{"sample": true}')"""


def _real_user(col: str) -> str:
    return f"({col} IS NULL OR {col} NOT IN {_TEST_USERS})"


def _real_prop(col: str) -> str:
    return f"({col} IS NULL OR {col} NOT IN {_TEST_PROPS})"


_BOUGHT = "('confirmed', 'active', 'completed')"
_LISTED = (
    "(p.owner_id IS NULL OR (p.status::text IN ('active', 'funded', 'closed')"
    " AND coalesce(p.review_outcome, '') <> 'declined'))"
)
_STAFF = (
    "(EXISTS (SELECT 1 FROM user_roles r WHERE r.user_id = {u}"
    " AND r.role::text IN ('admin', 'content_editor'))"
    " OR EXISTS (SELECT 1 FROM staff_members s WHERE s.user_id = {u}))"
)
_INVESTOR = (
    "EXISTS (SELECT 1 FROM user_roles r WHERE r.user_id = u.id AND r.role::text = 'investor')"
    f" AND NOT {_STAFF.format(u='u.id')} AND u.closed_at IS NULL"
)
_BROKERS = (
    "u.id IN (SELECT user_id FROM user_roles WHERE role::text = 'broker'"
    " UNION SELECT broker_id FROM broker_referrals UNION SELECT broker_id FROM broker_codes"
    " UNION SELECT broker_id FROM broker_leads UNION SELECT broker_id FROM broker_commissions)"
)
_OWNERS = (
    "u.id IN (SELECT user_id FROM user_roles WHERE role::text = 'owner'"
    " UNION SELECT owner_id FROM properties WHERE owner_id IS NOT NULL)"
)
_PROVIDERS = (
    "u.id IN (SELECT user_id FROM user_roles WHERE role::text = 'liquidity_provider'"
    " UNION SELECT lp_user_id FROM lp_positions)"
)
# "Active in the period" templates: {t_*} become the test-data conditions unless test data is
# asked for (_active). A listing's sale (``sales_rule``): a purchase that went through or a
# plan started, whoever holds it now (not a part taken out of a plan, as K-03 counts them).
_SOLD = (
    "EXISTS (SELECT 1 FROM properties sp WHERE {cond}{t_sp} AND (EXISTS (SELECT 1 FROM"
    " investments i WHERE i.property_id = sp.id AND i.status::text IN " + _BOUGHT + "{t_i}"
    " AND " + sales_rule.sold_at_sql("i") + " >= :lo AND " + sales_rule.sold_at_sql("i") + ""
    " < :hi) OR EXISTS (SELECT 1 FROM"
    " installment_plans ip WHERE ip.property_id = sp.id AND ip.status IN ('active', 'completed')"
    " AND ip.parent_plan_id IS NULL{t_ip}"
    " AND " + sales_rule.plan_started_sql("ip") + " >= :lo"
    " AND " + sales_rule.plan_started_sql("ip") + " < :hi)))"
)
_ACTIVE_TEST = {
    "t_sp": " AND NOT (sp.is_test OR sp.content @> '{\"sample\": true}')",
    "t_i": " AND " + _real_user("i.user_id"),
    "t_ip": " AND " + _real_user("ip.first_investor_id"),
    "t_client": " AND " + _real_user("x.client_id"),
    "t_xprop": " AND " + _real_prop("x.property_id"),
}


@dataclass(frozen=True)
class Category:
    key: str
    title: str
    group: str
    area: str
    source: str  # FROM … (the record's alias is t, or u for people, p for listings)
    rid: str  # the record's id
    label: str  # what the row is called
    where: tuple[str, ...] = ()
    real: tuple[str, ...] = ()  # left out unless test data is asked for
    state: str | None = None
    country: str | None = None
    at: str | None = None  # the date the period and the months use
    parties: tuple[str, ...] = ()  # the people each record is about (the first is shown)
    party_kind: str = "investor"  # whose file the party opens
    prop: str | None = None  # the listing the record is about
    record_kind: str = ""  # whose file the record itself opens ("property", "broker" …)
    active: str | None = None  # active in the period (REQ-020)
    active_words: str = ""
    words: str = ""  # what is counted
    screen: str = ""  # the category's own list page


CATEGORIES: tuple[Category, ...] = (
    Category(
        "properties",
        "Properties",
        "Properties",
        "properties",
        "properties p",
        "p.id",
        "p.title",
        where=(_LISTED,),
        real=("NOT (p.is_test OR p.content @> '{\"sample\": true}')",),
        state="p.status::text",
        country="p.country",
        at="p.created_at",
        record_kind="property",
        words="Every listing: the platform's own in any state, an owner's once approved and not"
        " declined. The period is when the listing was created.",
        screen="properties",
    ),
    Category(
        "investors",
        "Investors",
        "Parties",
        "parties",
        "users u",
        "u.id",
        "coalesce(u.full_name, u.email)",
        where=(_INVESTOR,),
        real=("NOT u.is_test",),
        state="coalesce((SELECT k.status::text FROM kyc_verifications k"
        " WHERE k.user_id = u.id LIMIT 1), 'none')",
        country="u.country_of_residence",
        at="u.created_at",
        parties=("u.id",),
        record_kind="investor",
        words="Open accounts with the investor role, staff accounts left out (K-01), by"
        " identity check. The period is when they signed up.",
        screen="investors",
    ),
    Category(
        "developers",
        "Developers",
        "Parties",
        "properties",
        "saved_developers t",
        "t.id",
        "t.name",
        at="t.created_at",
        record_kind="developer",
        active=_SOLD.replace("{cond}", "sp.developer_id = t.id"),
        active_words="a listing of theirs sold units in the period (a purchase or a plan started)",
        words="Every saved developer. The period is when it was saved.",
        screen="developers",
    ),
    Category(
        "owners",
        "Property owners",
        "Parties",
        "properties",
        "users u",
        "u.id",
        "coalesce(u.full_name, u.email)",
        where=(_OWNERS,),
        real=("NOT u.is_test",),
        country="u.country_of_residence",
        at="u.created_at",
        parties=("u.id",),
        record_kind="owner",
        active=_SOLD.replace("{cond}", "sp.owner_id = u.id"),
        active_words="a listing of theirs sold units in the period",
        words="Everyone with the owner role or a listing they created. The period is when they"
        " signed up.",
        screen="owners",
    ),
    Category(
        "brokers",
        "Brokers",
        "Parties",
        "parties",
        "users u",
        "u.id",
        "coalesce(u.full_name, u.email)",
        where=(_BROKERS,),
        real=("NOT u.is_test",),
        country="u.country_of_residence",
        at="u.created_at",
        parties=("u.id",),
        record_kind="broker",
        active="(EXISTS (SELECT 1 FROM broker_referrals x WHERE x.broker_id = u.id{t_client}"
        " AND x.created_at >= :lo AND x.created_at < :hi) OR EXISTS (SELECT 1 FROM"
        " broker_commissions x WHERE x.broker_id = u.id{t_client}"
        " AND x.created_at >= :lo AND x.created_at < :hi))",
        active_words="a referral or a commission in the period",
        words="Everyone with the broker role, a broker code, a referral, a lead or a commission"
        " (the brokers list). The period is when they signed up.",
        screen="brokers",
    ),
    Category(
        "providers",
        "Liquidity providers",
        "Parties",
        "parties",
        "users u",
        "u.id",
        "coalesce(u.full_name, u.email)",
        where=(_PROVIDERS,),
        real=("NOT u.is_test",),
        country="u.country_of_residence",
        at="u.created_at",
        parties=("u.id",),
        record_kind="provider",
        active="EXISTS (SELECT 1 FROM lp_positions x WHERE x.lp_user_id = u.id{t_xprop}"
        " AND x.created_at >= :lo AND x.created_at < :hi)",
        active_words="took a position in the period",
        words="Everyone with the liquidity provider role or a position. The period is when they"
        " signed up.",
        screen="providers",
    ),
    Category(
        "holdings",
        "Holdings (units held)",
        "Investments",
        "parties",
        "(SELECT l.user_id, l.property_id, sum(l.units) AS units FROM ownership_ledger l"
        " GROUP BY l.user_id, l.property_id HAVING sum(l.units) > 0) t"
        " LEFT JOIN users hu ON hu.id = t.user_id",
        "t.user_id::text || ':' || t.property_id::text",
        "t.units::text || ' units'",
        real=(_real_user("t.user_id"), _real_prop("t.property_id")),
        country="hu.country_of_residence",
        parties=("t.user_id",),
        prop="t.property_id",
        words="Each person's units of each property held today (more than zero), however they"
        " came to them. Not dated.",
        screen="investors",
    ),
    Category(
        "investments",
        "Purchases",
        "Investments",
        "parties",
        "investments t LEFT JOIN users hu ON hu.id = t.user_id",
        "t.id",
        "t.units::text || ' units, ' || t.amount::text",
        real=(_real_user("t.user_id"), _real_prop("t.property_id")),
        state="t.status::text",
        country="hu.country_of_residence",
        at="t.created_at",
        parties=("t.user_id",),
        prop="t.property_id",
        words="Every purchase from a listing, in every state. Installment plans are counted on"
        " their own.",
        screen="investors",
    ),
    Category(
        "plans",
        "Installment plans",
        "Investments",
        "after_sales",
        "installment_plans t LEFT JOIN users hu ON hu.id = t.investor_id",
        "t.id",
        "t.units_total::text || ' units'",
        real=(_real_user("t.investor_id"), _real_prop("t.property_id")),
        state="t.status::text",
        country="hu.country_of_residence",
        at="t.created_at",
        parties=("t.investor_id",),
        prop="t.property_id",
        words="Every installment plan, in every state. The period is when it was made.",
        screen="after-sales",
    ),
    Category(
        "offers",
        "Secondary market offers",
        "Markets",
        "after_sales",
        "secondary_listings t LEFT JOIN users hu ON hu.id = t.seller_id",
        "t.id",
        "t.units_for_sale::text || ' units'",
        real=(_real_user("t.seller_id"), _real_prop("t.property_id")),
        state="t.status::text",
        country="hu.country_of_residence",
        at="t.created_at",
        parties=("t.seller_id",),
        prop="t.property_id",
        words="Every offer put on the secondary market, in every state.",
        screen="secondary",
    ),
    Category(
        "trades",
        "Secondary market trades",
        "Markets",
        "after_sales",
        "secondary_trades t LEFT JOIN users hu ON hu.id = t.buyer_id",
        "t.id",
        "t.units::text || ' units, ' || t.gross::text",
        real=(
            _real_user("t.seller_id"),
            _real_user("t.buyer_id"),
            _real_prop("t.property_id"),
        ),
        country="hu.country_of_residence",
        at="t.created_at",
        parties=("t.buyer_id", "t.seller_id"),
        prop="t.property_id",
        record_kind="trade",
        words="Every trade. The country is the buyer's; the parties are buyers and sellers,"
        " each once.",
        screen="secondary",
    ),
    Category(
        "liquidity",
        "Liquidity requests",
        "Markets",
        "after_sales",
        "lp_exit_requests t LEFT JOIN users hu ON hu.id = t.seller_id",
        "t.id",
        "t.units::text || ' units'",
        real=(_real_user("t.seller_id"), _real_prop("t.property_id")),
        state="CASE WHEN t.status::text = 'open' AND t.expires_at <= now() THEN 'expired'"
        " ELSE t.status::text END",
        country="hu.country_of_residence",
        at="t.created_at",
        parties=("t.seller_id",),
        prop="t.property_id",
        words="Every exit request to the liquidity providers; an open one past its time is"
        " expired.",
        screen="liquidity",
    ),
    Category(
        "wallets",
        "Wallets",
        "Finance",
        "finance",
        "wallets t JOIN users hu ON hu.id = t.user_id",
        "t.id",
        "t.balance::text",
        real=("NOT hu.is_test",),
        state="CASE WHEN t.pending_balance <> 0 THEN 'held' WHEN t.balance <> 0"
        " THEN 'with_balance' ELSE 'empty' END",
        country="hu.country_of_residence",
        at="t.created_at",
        parties=("t.user_id",),
        words="Every wallet: with money held for a withdrawal, with a balance, or empty.",
        screen="wallets",
    ),
    Category(
        "payments",
        "Payments",
        "Finance",
        "finance",
        "payments t LEFT JOIN users hu ON hu.id = t.user_id",
        "t.id",
        "t.amount::text || ' ' || upper(coalesce(t.currency, 'usd'))",
        real=(_real_user("t.user_id"),),
        state="t.status::text",
        country="hu.country_of_residence",
        at="t.created_at",
        parties=("t.user_id",),
        words="Every payment made by card, bank transfer or crypto, in every state.",
        screen="payments",
    ),
    Category(
        "withdrawals",
        "Withdrawals",
        "Finance",
        "finance",
        "withdrawals t LEFT JOIN users hu ON hu.id = t.user_id",
        "t.id",
        "coalesce(t.reference, '') || ' ' || t.amount::text",
        real=(_real_user("t.user_id"),),
        state="t.status::text",
        country="hu.country_of_residence",
        at="t.created_at",
        parties=("t.user_id",),
        words="Every withdrawal asked for, in every state.",
        screen="withdrawals",
    ),
    Category(
        "certificates",
        "Certificates",
        "After-sales",
        "after_sales",
        "investment_certificates t LEFT JOIN users hu ON hu.id = t.user_id",
        "t.id",
        "t.number",
        real=(_real_user("t.user_id"), _real_prop("t.property_id")),
        state="t.status::text",
        country="hu.country_of_residence",
        at="t.issued_at",
        parties=("t.user_id",),
        prop="t.property_id",
        words="Every certificate issued: valid, superseded or revoked. The period is when it"
        " was issued.",
        screen="certificates",
    ),
    Category(
        "requests",
        "Support requests",
        "Service",
        "support",
        "support_tickets t LEFT JOIN users hu ON hu.id = t.user_id",
        "t.id",
        "coalesce(t.subject, '')",
        where=("t.kind = 'support'",),
        real=(_real_user("t.user_id"),),
        state="t.status::text",
        country="hu.country_of_residence",
        at="t.created_at",
        parties=("t.user_id",),
        words="Every support request. The parties are the members who asked (a request sent"
        " without an account has none).",
        screen="requests",
    ),
)

BY_KEY = {c.key: c for c in CATEGORIES}


def _category(staff: Staff, key: str) -> Category:
    c = BY_KEY.get(key)
    if c is None:
        raise AppError("CC_NOT_FOUND", "No such category.", status_code=404)
    staff.require(c.area)
    return c


def _period(start: dt.date | None, end: dt.date | None) -> tuple[dt.datetime | None, ...]:
    if start and end and (start > end or (end - start).days > PERIOD_MAX_DAYS):
        raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422)
    return (day_start(start) if start else None, day_after(end) if end else None)


def _where(
    c: Category, lo: dt.datetime | None, hi: dt.datetime | None, include_test: bool
) -> tuple[str, dict[str, Any]]:
    parts = list(c.where)
    if not include_test:
        parts += c.real
    params: dict[str, Any] = {}
    if c.at and lo is not None:
        parts.append(f"{c.at} >= :plo")
        params["plo"] = lo
    if c.at and hi is not None:
        parts.append(f"{c.at} < :phi")
        params["phi"] = hi
    return (" AND ".join(f"({p})" for p in parts) or "TRUE"), params


def _active(c: Category, include_test: bool) -> str:
    return (c.active or "TRUE").format(
        **{k: ("" if include_test else v) for k, v in _ACTIVE_TEST.items()}
    )


def _dim(c: Category, name: str) -> str | None:
    """A breakdown's value; an empty text is no value, so a count of it can be opened."""
    if name == "month":
        return f"date_trunc('month', {c.at} AT TIME ZONE 'UTC')" if c.at else None
    expr = c.state if name == "state" else c.country
    return f"nullif({expr}, '')" if expr else None


def _narrow(
    c: Category,
    where: str,
    params: dict[str, Any],
    chosen: dict[str, str | None],
    skip: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """The records with the values chosen (all but ``skip``'s): ``"-"`` is no value."""
    params = dict(params)
    for name in ("state", "country"):
        value = chosen.get(name)
        if value is None or name == skip:
            continue
        expr = _dim(c, name)
        if not expr:
            raise AppError("CC_BAD_FILTER", f"This category has no {name}.", status_code=422)
        if value == "-":
            where += f" AND ({expr}) IS NULL"
        else:
            where += f" AND ({expr}) = :{name}"
            params[name] = value
    month = chosen.get("month")
    if month is not None and skip != "month":
        if not c.at:
            raise AppError("CC_BAD_FILTER", "This category is not dated.", status_code=422)
        try:
            first = dt.datetime.strptime(month, "%Y-%m").replace(tzinfo=dt.UTC)
            after = (first + dt.timedelta(days=32)).replace(day=1)
        except (ValueError, OverflowError) as exc:
            raise AppError("CC_BAD_FILTER", "Unknown month.", status_code=422) from exc
        where += f" AND {c.at} >= :mlo AND {c.at} < :mhi"
        params |= {"mlo": first, "mhi": after}
    return where, params


async def _scalar(session: AsyncSession, sql: str, params: dict[str, Any]) -> int:
    return int(await session.scalar(text(sql), params) or 0)


async def _figures(
    session: AsyncSession,
    c: Category,
    lo: dt.datetime | None,
    hi: dt.datetime | None,
    include_test: bool,
) -> dict[str, Any]:
    where, params = _where(c, lo, hi, include_test)
    total = await _scalar(session, f"SELECT count(*) FROM {c.source} WHERE {where}", params)
    parties = None
    if c.parties:
        union = " UNION ALL ".join(
            f"SELECT {p} AS party FROM {c.source} WHERE {where}" for p in c.parties
        )
        parties = await _scalar(
            session,
            f"SELECT count(DISTINCT party) FROM ({union}) x WHERE party IS NOT NULL",
            params,
        )
    active = None
    if c.active and lo is not None and hi is not None:
        # every one of them (not only those added in the period) active in it
        base, base_params = _where(c, None, None, include_test)
        active = await _scalar(
            session,
            f"SELECT count(*) FROM {c.source} WHERE {base} AND {_active(c, include_test)}",
            {**base_params, "lo": lo, "hi": hi},
        )
    return {"total": total, "parties": parties, "active": active}


def _head(c: Category) -> dict[str, Any]:
    return {
        "key": c.key,
        "title": c.title,
        "group": c.group,
        "area": c.area,
        "words": c.words,
        "dated": c.at is not None,
        "by": [b for b, e in (("state", c.state), ("country", c.country), ("month", c.at)) if e],
        "party_kind": c.party_kind if c.parties else None,
        "active_words": c.active_words or None,
        "screen": c.screen or None,
    }


async def overview(
    session: AsyncSession,
    staff: Staff,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
    include_test: bool = False,
) -> dict[str, Any]:
    """Every category the role opens, with its count, its parties and, where it has one, how
    many were active in the period."""
    lo, hi = _period(start, end)
    out = []
    for c in CATEGORIES:
        if not staff.can_view(c.area):
            continue
        out.append({**_head(c), **(await _figures(session, c, lo, hi, include_test))})
    return {"categories": out, "test_excluded": not include_test}


def _month(v: Any) -> str | None:
    return v.strftime("%Y-%m") if v else None


async def category(
    session: AsyncSession,
    staff: Staff,
    key: str,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
    include_test: bool = False,
    state: str | None = None,
    country: str | None = None,
    month: str | None = None,
) -> dict[str, Any]:
    """One category: its figures and its counts by state, by country and by month. Each
    breakdown is of the records with the other values chosen, so a count beside a value is
    the number of records clicking it lists."""
    c = _category(staff, key)
    lo, hi = _period(start, end)
    where, params = _where(c, lo, hi, include_test)
    chosen = {"state": state, "country": country, "month": month}
    _narrow(c, where, params, chosen)  # refuses a value the category cannot have
    by: dict[str, list[dict[str, Any]]] = {}
    cut: list[str] = []
    for name in ("state", "country", "month"):
        expr = _dim(c, name)
        if not expr:
            continue
        w, p = _narrow(c, where, params, chosen, skip=name)
        order = "1 DESC NULLS LAST" if name == "month" else "2 DESC, 1"
        found = (
            await session.execute(
                text(
                    f"SELECT {expr} AS k, count(*) FROM {c.source} WHERE {w}"
                    f" GROUP BY 1 ORDER BY {order} LIMIT {GROUPS_MAX + 1}"
                ),
                p,
            )
        ).all()
        if len(found) > GROUPS_MAX:
            cut.append(name)
        by[name] = [
            {"value": _month(k) if name == "month" else k, "count": int(n)}
            for k, n in found[:GROUPS_MAX]
        ]
    return {
        **_head(c),
        **(await _figures(session, c, lo, hi, include_test)),
        "breakdown": by,
        "cut": cut,
        "test_excluded": not include_test,
    }


async def rows(
    session: AsyncSession,
    staff: Staff,
    key: str,
    *,
    state: str | None = None,
    country: str | None = None,
    month: str | None = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    include_test: bool = False,
    offset: int = 0,
) -> dict[str, Any]:
    """The records behind a count (the same query, narrowed by the value clicked), each with
    the party and the listing it is about. ``"-"`` picks the records with no value."""
    c = _category(staff, key)
    if offset < 0 or offset > OFFSET_MAX:
        raise AppError("CC_BAD_FILTER", "Page out of range.", status_code=422)
    lo, hi = _period(start, end)
    where, params = _where(c, lo, hi, include_test)
    where, params = _narrow(c, where, params, {"state": state, "country": country, "month": month})
    total = await _scalar(session, f"SELECT count(*) FROM {c.source} WHERE {where}", params)
    order = f"{c.at} DESC NULLS LAST, " if c.at else ""
    found = (
        await session.execute(
            text(
                f"SELECT {c.rid} AS rid, {c.label} AS label,"
                f" {c.parties[0] if c.parties else 'NULL'} AS party,"
                f" {_dim(c, 'state') or 'NULL'} AS state,"
                f" {_dim(c, 'country') or 'NULL'} AS country,"
                f" {c.at or 'NULL'} AS at, {c.prop or 'NULL'} AS prop"
                f" FROM {c.source} WHERE {where} ORDER BY {order}1 LIMIT {PAGE} OFFSET :off"
            ),
            {**params, "off": offset},
        )
    ).all()
    people = {r.party for r in found if r.party}
    names: dict[uuid.UUID, tuple[str | None, str | None]] = {}
    if people:
        names = {
            uid: (name, email)
            for uid, name, email in (
                await session.execute(
                    text("SELECT id, full_name, email FROM users WHERE id = ANY(:ids)"),
                    {"ids": list(people)},
                )
            ).all()
        }
    props = {r.prop for r in found if r.prop}
    titles: dict[uuid.UUID, str] = {}
    if props:
        titles = dict(
            (
                await session.execute(
                    text("SELECT id, title FROM properties WHERE id = ANY(:ids)"),
                    {"ids": list(props)},
                )
            ).all()
        )
    personal_label = c.record_kind in ("investor", "owner", "broker", "provider")
    return {
        **_head(c),
        "total": total,
        "offset": offset,
        "rows": [
            {
                "id": str(r.rid),
                "label": staff.show(r.label, PERSONAL) if personal_label else r.label,
                "record_kind": c.record_kind or None,
                "party": None
                if not r.party
                else {
                    "id": str(r.party),
                    "name": staff.show(names.get(r.party, (None, None))[0], PERSONAL),
                    "email": staff.show(names.get(r.party, (None, None))[1], PERSONAL, "email"),
                },
                "state": r.state,
                "country": r.country,
                "at": r.at.isoformat() if r.at else None,
                "property": None
                if not r.prop
                else {"id": str(r.prop), "title": titles.get(r.prop)},
            }
            for r in found
        ],
    }
