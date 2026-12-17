"""P6-1: the indicator engine of the executive dashboard (K-01 … K-27; REQ-095 … REQ-099,
REQ-021, REQ-024, AC-07).

Every figure is defined once, as the SQL of the records it is made of. The figure is worked out
over that very SQL (a count, a sum, a count of different people, an average), its breakdowns
group that SQL, and "show the records" lists it: so a number and the records it opens can never
disagree (AC-07), and its definition in words sits beside it (the data dictionary's, S-50).

* A figure measured over the period (``flow``) is compared with the period just before it, of
  the same length (REQ-096). A figure of what stands now (``flow`` false: registered investors,
  installments due, client money) is read live and has no comparison: the platform keeps no
  history of states apart from the month-end snapshots (R-29).
* The definitions are the screens' own: the investors' (``investors``), the listings'
  (``properties``), the parties' and their activity (``stats.CATEGORIES``), sales and money
  collected (``listers._sales_by_listing``), late installments (``after_sales``), the markets'
  (``markets``) and the revenue's (``money``); tests hold each figure to the screen that already
  shows it.
* Sales follow the property cards' rule: a purchase that went through, or an installment plan
  started. A part of a plan taken out of it (sold, handed on) is a plan of its own with its share
  of the price, the plan it came from keeps the rest: both count, dated when the first plan
  started, so a sale is counted once, in the month it was made.
* Test data (DF-02: test accounts and test listings) is left out unless asked for. Names and
  emails are shown as the person's role sees them (``Staff.show``); no bank detail is read.

Amounts are in the listing's currency for sales, values and installments (never added across
currencies) and in USD for the markets, wallets and revenue (Q-06).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import decimal
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.countries import ISO_ALPHA2
from app.core.errors import AppError
from app.services.control import dictionary, money, sales_rule, stats
from app.services.control.access import PERSONAL, Staff
from app.services.control.dates import day_after, day_start
from app.services.control.export import CURRENCY, check_size, csv_download
from app.services.control.properties import CONSTRUCTION_LABEL
from app.services.revenue_service import EARNED, GIVEN_AWAY, PROMOTIONS

AREA = "overview"
PERIOD_MAX_DAYS = 3660
DEFAULT_DAYS = 30
PAGE_MAX = 200
OFFSET_MAX = 100_000
GROUPS_MAX = 200
_CENT = decimal.Decimal("0.01")


@dataclass(frozen=True)
class Col:
    key: str
    label: str
    # account / property / developer / broker / owner / provider: an id that opens a file;
    # person / email: masked for a role that does not see personal data; money, int, hours,
    # when (a moment), date, month, country, text
    kind: str = "text"


@dataclass(frozen=True)
class Dim:
    """What a breakdown groups by: a column, and the column that names its value."""

    key: str
    col: str
    label_col: str | None = None
    person: bool = False  # the name is a person's (masked as personal data)


@dataclass(frozen=True)
class Figure:
    key: str
    kpi: str
    label: str
    words: str  # what this number counts
    sql: Callable[[bool], str]  # the records, with or without test data
    columns: tuple[Col, ...]
    measure: str = "count"  # count | sum | distinct | avg | per (records per different ``of``)
    of: str = ""  # the column summed, counted once each, or averaged
    flow: bool = False  # measured over the period, and compared with the one before
    order: str = ""
    dims: tuple[Dim, ...] = ()
    unit: str = "count"  # count | money (per currency) | units | hours | ratio
    # a figure of the records sections is read only by who sees that section (costs, tech)
    area: str = ""


# ----------------------------------------------------------------------- test data (DF-02)
_MARK = re.compile(r"\[\[(u|p|nu|np|line)(?::([^\]]+))?\]\]")
_SAMPLE = "'{\"sample\": true}'::jsonb"


def _tests(sql: str, include_test: bool) -> str:
    """The test-data marks of a records SQL, made conditions (or TRUE when test data is asked
    for): [[u:col]] a user id that is not a test account (NULL passes), [[p:col]] a listing id
    that is not a test listing, [[nu:alias]] / [[np:alias]] the row of a user / a listing, and
    [[line]] a revenue line (``money``'s rule)."""

    def one(m: re.Match[str]) -> str:
        if include_test:
            return "TRUE"
        kind, arg = m.group(1), m.group(2) or ""
        if kind == "u":
            return stats._real_user(arg)
        if kind == "p":
            return stats._real_prop(arg)
        if kind == "nu":
            return f"NOT {arg}.is_test"
        if kind == "np":
            return "NOT (" + arg + ".is_test OR " + arg + ".content @> " + _SAMPLE + ")"
        return money._real_line(False)

    return _MARK.sub(one, sql)


def _q(template: str) -> Callable[[bool], str]:
    return lambda include_test: _tests(template, include_test)


def _month(col: str) -> str:
    return f"to_char({col} AT TIME ZONE 'UTC', 'YYYY-MM')"


# --------------------------------------------------------------------------- shared parts
_TODAY = "(now() AT TIME ZONE 'UTC')::date"
_BOUGHT = stats._BOUGHT  # a purchase that went through
_STARTED = "('active', 'completed')"  # an installment plan started

PERSON = (Col("account", "Account id", "account"), Col("name", "Name", "person"))
EMAIL = Col("email", "Email", "email")
WHEN = Col("at", "When (UTC)", "when")
MONTH = Col("month", "Month", "month")

# -- investors (K-01 … K-04): the investors screen's rules (``investors``)
_INV_COLS = (
    "u.id AS account, u.full_name AS name, u.email AS email,"
    " u.country_of_residence AS country, u.signup_source AS source, u.created_at AS joined, "
    + _month("u.created_at")
    + " AS month"
)
_INV = "SELECT " + _INV_COLS + " FROM users u WHERE " + stats._INVESTOR + " AND [[nu:u]]"
_INV_COLUMNS = (
    *PERSON,
    EMAIL,
    Col("country", "Country of residence", "country"),
    Col("source", "Signed up through"),
    Col("joined", "Signed up (UTC)", "when"),
    Col("month", "Month signed up", "month"),
)
_INV_DIMS = (Dim("country", "country"), Dim("source", "source"), Dim("month", "month"))
_VERIFIED = (
    "EXISTS (SELECT 1 FROM kyc_verifications k WHERE k.user_id = u.id"
    " AND k.status::text = 'verified')"
)
_BOUGHT_U = (
    "(EXISTS (SELECT 1 FROM investments bi WHERE bi.user_id = u.id"
    " AND bi.status::text IN " + _BOUGHT + ")"
    " OR EXISTS (SELECT 1 FROM installment_plans bp WHERE "
    + sales_rule.own_plan_sql("bp", "u.id")
    + ")"
    " OR EXISTS (SELECT 1 FROM ownership_ledger bl WHERE bl.user_id = u.id"
    " AND bl.reason IN ('reinvest', 'family_reinvest')))"
)
_HOLDING_U = (
    "EXISTS (SELECT 1 FROM ownership_ledger hl WHERE hl.user_id = u.id"
    " GROUP BY hl.property_id HAVING sum(hl.units) > 0)"
)
_SIGNED_UP = " AND u.created_at >= :lo AND u.created_at < :hi"
_MONEY_IN = (
    "(EXISTS (SELECT 1 FROM transactions dt WHERE dt.user_id = u.id"
    " AND dt.type::text = 'deposit' AND dt.status = 'completed') OR " + _BOUGHT_U + ")"
)
_REPEAT = (
    "((SELECT count(*) FROM investments ri WHERE ri.user_id = u.id"
    " AND ri.status::text IN " + _BOUGHT + ")"
    " + (SELECT count(*) FROM installment_plans rp WHERE "
    + sales_rule.own_plan_sql("rp", "u.id")
    + ")) >= 2"
)

# -- the property's country is typed in the listing editor: the usual ways of writing a country
# are read as its ISO code, so "UAE" and "United Arab Emirates" are one country (S-07, REQ-096);
# anything else is kept as typed, never dropped
_COUNTRY_NAMES: dict[str, tuple[str, ...]] = {
    "AE": (
        "UAE",
        "U.A.E",
        "U.A.E.",
        "UNITED ARAB EMIRATES",
        "THE UNITED ARAB EMIRATES",
        "EMIRATES",
        "الإمارات",
        "الامارات",
        "الإمارات العربية المتحدة",
        "الامارات العربية المتحدة",
    ),
    "SA": (
        "KSA",
        "K.S.A",
        "K.S.A.",
        "SAUDI ARABIA",
        "KINGDOM OF SAUDI ARABIA",
        "SAUDI",
        "السعودية",
        "المملكة العربية السعودية",
    ),
    "QA": ("QATAR", "قطر"),
    "KW": ("KUWAIT", "الكويت"),
    "BH": ("BAHRAIN", "البحرين"),
    "OM": ("OMAN", "SULTANATE OF OMAN", "عمان", "عُمان"),
    "EG": ("EGYPT", "مصر"),
    "JO": ("JORDAN", "الأردن", "الاردن"),
    "LB": ("LEBANON", "لبنان"),
    "MA": ("MOROCCO", "المغرب"),
    "TR": ("TURKEY", "TÜRKIYE", "TURKIYE", "تركيا"),
    "GR": ("GREECE", "اليونان"),
    "CY": ("CYPRUS", "قبرص"),
    "GB": (
        "UK",
        "U.K.",
        "UNITED KINGDOM",
        "GREAT BRITAIN",
        "BRITAIN",
        "ENGLAND",
        "المملكة المتحدة",
        "بريطانيا",
    ),
    "US": (
        "USA",
        "U.S.A.",
        "U.S.",
        "UNITED STATES",
        "UNITED STATES OF AMERICA",
        "AMERICA",
        "الولايات المتحدة",
    ),
    "ES": ("SPAIN", "إسبانيا", "اسبانيا"),
    "PT": ("PORTUGAL", "البرتغال"),
    "FR": ("FRANCE", "فرنسا"),
    "DE": ("GERMANY", "ألمانيا", "المانيا"),
    "IT": ("ITALY", "إيطاليا", "ايطاليا"),
    "ME": ("MONTENEGRO", "الجبل الأسود"),
    "GE": ("GEORGIA", "جورجيا"),
}


def _sql_text(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def _country(col: str) -> str:
    """``col`` (a country as typed) as an ISO code when it is one of the usual ways of writing
    one, as typed otherwise; empty is no country."""
    t = f"upper(btrim({col}))"
    names = " ".join(
        f"WHEN {t} IN ({', '.join(_sql_text(n) for n in (code, *alias))}) THEN '{code}'"
        for code, alias in _COUNTRY_NAMES.items()
    )
    codes = ", ".join(_sql_text(c) for c in sorted(ISO_ALPHA2))
    return (
        f"(CASE WHEN nullif(btrim({col}), '') IS NULL THEN NULL {names}"
        f" WHEN {t} IN ({codes}) THEN {t} ELSE btrim({col}) END)"
    )


_P_COUNTRY = _country("p.country")

# -- listings (K-05 … K-08, K-11): the property list's rules (``properties``)
_PROP_COLS = (
    "p.id AS property, p.title AS title, " + _P_COUNTRY + " AS property_country,"
    " p.status::text AS state, p.construction_status AS build, p.developer_id AS developer,"
    " d.name AS developer_name, p.currency AS currency, p.total_value AS value,"
    " p.total_units AS units, p.available_units AS units_left"
)
_PROP = (
    "SELECT " + _PROP_COLS + " FROM properties p"
    " LEFT JOIN saved_developers d ON d.id = p.developer_id"
    " WHERE " + stats._LISTED + " AND [[np:p]]"
)
_PROP_COLUMNS = (
    Col("property", "Listing id", "property"),
    Col("title", "Listing"),
    Col("property_country", "Country of the property", "country"),
    Col("state", "Listing state"),
    Col("build", "Construction state"),
    Col("developer", "Developer id", "developer"),
    Col("developer_name", "Developer"),
    Col("currency", "Currency"),
    Col("value", "Total value", "money"),
    Col("units", "Units offered", "int"),
    Col("units_left", "Units for sale", "int"),
)
_PROP_DIMS = (
    Dim("state", "state"),
    Dim("build", "build"),
    Dim("property_country", "property_country"),
    Dim("developer", "developer", "developer_name"),
)
_PUBLISHED = " AND p.status::text IN ('active', 'funded', 'closed')"
_SPV = " AND EXISTS (SELECT 1 FROM documents sd WHERE sd.property_id = p.id AND sd.type = 'spv')"


# -- parties (K-09, K-10): the statistics' categories and their activity (``stats``)
def _party(key: str, active: bool) -> Callable[[bool], str]:
    c = stats.BY_KEY[key]

    def build(include_test: bool) -> str:
        where, _ = stats._where(c, None, None, include_test)
        if active:
            where += " AND (" + stats._active(c, include_test) + ")"
        if key == "developers":
            cols = c.rid + " AS party, t.name AS name, t.created_at AS joined"
        else:
            cols = (
                c.rid + " AS party, u.full_name AS name, u.email AS email, u.created_at AS joined"
            )
        return "SELECT " + cols + " FROM " + c.source + " WHERE " + where

    return build


def _party_columns(kind: str) -> tuple[Col, ...]:
    if kind == "developer":
        return (
            Col("party", "Developer id", "developer"),
            Col("name", "Developer"),
            Col("joined", "Saved (UTC)", "when"),
        )
    return (
        Col("party", "Account id", kind),
        Col("name", "Name", "person"),
        EMAIL,
        Col("joined", "Signed up (UTC)", "when"),
    )


# -- sales and money collected (K-12, K-13): ``listers._sales_by_listing``'s rule
_SOLD_AT = sales_rule.sold_at_sql("i")
_SALES = (
    sales_rule.PLAN_FAMILY_SQL + ", s AS ("
    " SELECT " + _SOLD_AT + " AS at, 'purchase' AS kind, i.id AS record, i.user_id AS account,"
    " i.property_id AS pid, i.units AS units, i.amount AS amount"
    " FROM investments i WHERE i.status::text IN " + _BOUGHT + ""
    " AND " + _SOLD_AT + " >= :lo AND " + _SOLD_AT + " < :hi"
    " UNION ALL"
    " SELECT pr.started, 'plan', rp.id, rp.first_investor_id, rp.property_id,"
    " sum(ip.units_total), sum(ip.unit_price * ip.units_total)"
    " FROM pr JOIN installment_plans ip ON ip.id = pr.id"
    " JOIN installment_plans rp ON rp.id = pr.root"
    " WHERE ip.status IN " + _STARTED + " AND pr.started >= :lo AND pr.started < :hi"
    " GROUP BY pr.started, rp.id, rp.first_investor_id, rp.property_id)"
    " SELECT s.at, " + _month("s.at") + " AS month, s.kind, s.record, s.account,"
    " u.full_name AS name, u.email AS email, u.country_of_residence AS investor_country,"
    " u.signup_source AS source, br.broker_id AS broker, bu.full_name AS broker_name,"
    " s.pid AS property, p.title AS title, " + _P_COUNTRY + " AS property_country,"
    " p.developer_id AS developer, d.name AS developer_name, p.owner_id AS owner,"
    " ou.full_name AS owner_name, p.currency AS currency, s.units, s.amount"
    " FROM s JOIN properties p ON p.id = s.pid"
    " LEFT JOIN users u ON u.id = s.account"
    " LEFT JOIN broker_referrals br ON br.client_id = s.account"
    " LEFT JOIN users bu ON bu.id = br.broker_id"
    " LEFT JOIN saved_developers d ON d.id = p.developer_id"
    " LEFT JOIN users ou ON ou.id = p.owner_id"
    " WHERE [[np:p]] AND [[u:s.account]]"
)
_SALES_COLUMNS = (
    WHEN,
    MONTH,
    Col("kind", "Kind"),
    Col("record", "Purchase or plan id"),
    *PERSON,
    EMAIL,
    Col("investor_country", "Investor's country of residence", "country"),
    Col("source", "Signed up through"),
    Col("broker", "Broker id", "broker"),
    Col("broker_name", "Broker", "person"),
    Col("property", "Listing id", "property"),
    Col("title", "Listing"),
    Col("property_country", "Country of the property", "country"),
    Col("developer", "Developer id", "developer"),
    Col("developer_name", "Developer"),
    Col("owner", "Owner id", "owner"),
    Col("owner_name", "Owner", "person"),
    Col("currency", "Currency"),
    Col("units", "Units", "int"),
    Col("amount", "Amount", "money"),
)
_SALES_DIMS = (
    Dim("kind", "kind"),
    Dim("month", "month"),
    Dim("property", "property", "title"),
    Dim("property_country", "property_country"),
    Dim("investor_country", "investor_country"),
    Dim("developer", "developer", "developer_name"),
    Dim("owner", "owner", "owner_name", person=True),
    Dim("source", "source"),
    Dim("broker", "broker", "broker_name", person=True),
)
_COLLECTED = (
    sales_rule.PLAN_FAMILY_SQL + "SELECT x.at, " + _month("x.at") + " AS month,"
    " x.kind, x.method, x.record, x.account,"
    " u.full_name AS name, u.email AS email, u.country_of_residence AS investor_country,"
    " x.pid AS property, p.title AS title,"
    " " + _P_COUNTRY + " AS property_country, p.currency AS currency, x.amount"
    " FROM ("
    " SELECT " + _SOLD_AT + " AS at, 'purchase' AS kind,"
    " coalesce(i.confirmed_via, i.payment_method::text) AS method,"
    " i.id AS record, i.user_id AS account, i.property_id AS pid, i.amount AS amount"
    " FROM investments i WHERE i.status::text IN " + _BOUGHT + ""
    " AND " + _SOLD_AT + " >= :lo AND " + _SOLD_AT + " < :hi"
    " UNION ALL"
    " SELECT coalesce(pp.paid_at, pp.created_at), 'installment', 'installments', pp.id,"
    " coalesce((SELECT t.user_id FROM transactions t"
    " WHERE t.source_type = 'installment_payment' AND t.source_id = pp.id"
    " ORDER BY t.created_at LIMIT 1),"
    " (SELECT l.user_id FROM ownership_ledger l"
    " WHERE l.source_type = 'installment_payment' AND l.source_id = pp.id"
    " ORDER BY l.created_at LIMIT 1),"
    " CASE WHEN ip.holder_since IS NOT NULL"
    " AND coalesce(pp.paid_at, pp.created_at) < ip.holder_since"
    " THEN rp.first_investor_id ELSE ip.investor_id END),"
    " ip.property_id, pp.base_amount"
    " FROM installment_payments pp JOIN installment_plans ip ON ip.id = pp.plan_id"
    " JOIN pr ON pr.id = ip.id JOIN installment_plans rp ON rp.id = pr.root"
    " WHERE ip.status IN " + _STARTED + " AND pp.status = 'paid'"
    " AND coalesce(pp.paid_at, pp.created_at) >= :lo"
    " AND coalesce(pp.paid_at, pp.created_at) < :hi) x"
    " JOIN properties p ON p.id = x.pid LEFT JOIN users u ON u.id = x.account"
    " WHERE [[np:p]] AND [[u:x.account]]"
)
_COLLECTED_COLUMNS = (
    WHEN,
    MONTH,
    Col("kind", "Kind"),
    Col("method", "Paid by"),
    Col("record", "Purchase or installment id"),
    *PERSON,
    EMAIL,
    Col("investor_country", "Investor's country of residence", "country"),
    Col("property", "Listing id", "property"),
    Col("title", "Listing"),
    Col("property_country", "Country of the property", "country"),
    Col("currency", "Currency"),
    Col("amount", "Amount", "money"),
)

# -- installments (K-14, K-15): late as the after-sales screen reads it (``after_sales``)
_INSTALLMENTS = (
    "SELECT pp.id AS installment, ip.id AS plan, pp.seq AS seq, ip.investor_id AS account,"
    " u.full_name AS name, u.email AS email, u.country_of_residence AS investor_country,"
    " ip.property_id AS property, p.title AS title, " + _P_COUNTRY + " AS property_country,"
    " p.currency AS currency, pp.due_date AS due, " + "to_char(pp.due_date, 'YYYY-MM') AS month,"
    " CASE WHEN pp.status = 'paid' THEN 'paid' WHEN ip.status = 'active'"
    " AND pp.due_date < " + _TODAY + " THEN 'overdue' ELSE 'scheduled' END AS state,"
    " CASE WHEN pp.status <> 'paid' AND ip.status = 'active' AND pp.due_date < " + _TODAY + ""
    " THEN " + _TODAY + " - pp.due_date ELSE 0 END AS days_late,"
    " CASE WHEN pp.status = 'paid' OR pp.due_date >= " + _TODAY + " THEN 'not late'"
    " WHEN " + _TODAY + " - pp.due_date <= 30 THEN '1-30'"
    " WHEN " + _TODAY + " - pp.due_date <= 60 THEN '31-60'"
    " WHEN " + _TODAY + " - pp.due_date <= 90 THEN '61-90' ELSE 'over 90' END AS age,"
    " pp.paid_at AS paid_at, pp.total_amount AS amount"
    " FROM installment_payments pp JOIN installment_plans ip ON ip.id = pp.plan_id"
    " JOIN properties p ON p.id = ip.property_id LEFT JOIN users u ON u.id = ip.investor_id"
    " WHERE [[np:p]] AND [[u:ip.investor_id]]"
)
_UNPAID = " AND ip.status = 'active' AND pp.status IN ('scheduled', 'overdue')"
_LATE = _UNPAID + " AND pp.due_date < " + _TODAY
_INST_COLUMNS = (
    Col("installment", "Installment id"),
    Col("plan", "Plan id"),
    Col("seq", "Installment", "int"),
    *PERSON,
    EMAIL,
    Col("investor_country", "Investor's country of residence", "country"),
    Col("property", "Listing id", "property"),
    Col("title", "Listing"),
    Col("property_country", "Country of the property", "country"),
    Col("currency", "Currency"),
    Col("due", "Due", "date"),
    Col("month", "Month due", "month"),
    Col("state", "State"),
    Col("days_late", "Days late", "int"),
    Col("age", "How late"),
    Col("paid_at", "Paid (UTC)", "when"),
    Col("amount", "Amount", "money"),
)
_INST_DIMS = (
    Dim("age", "age"),
    Dim("state", "state"),
    Dim("month", "month"),
    Dim("property", "property", "title"),
)

# -- the markets (K-16 … K-18): ``markets``' rules
_TRADES = (
    "SELECT t.created_at AS at, " + _month("t.created_at") + " AS month, t.id AS trade,"
    " CASE WHEN t.plan_id IS NULL THEN 'units' ELSE 'plan part' END AS kind,"
    " t.property_id AS property, p.title AS title, " + _P_COUNTRY + " AS property_country,"
    " t.seller_id AS seller,"
    " su.full_name AS seller_name, t.buyer_id AS buyer, bu.full_name AS buyer_name,"
    " t.units AS units, t.gross AS amount, 'USD' AS currency,"
    " t.resale_fee + coalesce(t.seller_fee, 0) AS fees,"
    " round(CAST(extract(epoch FROM (t.created_at - l.created_at)) / 3600.0 AS numeric), 2)"
    " AS hours"
    " FROM secondary_trades t LEFT JOIN secondary_listings l ON l.id = t.listing_id"
    " LEFT JOIN properties p ON p.id = t.property_id"
    " LEFT JOIN users su ON su.id = t.seller_id LEFT JOIN users bu ON bu.id = t.buyer_id"
    " WHERE t.created_at >= :lo AND t.created_at < :hi"
    " AND [[u:t.seller_id]] AND [[u:t.buyer_id]] AND [[p:t.property_id]]"
)
_TRADE_COLUMNS = (
    WHEN,
    MONTH,
    Col("trade", "Trade id"),
    Col("kind", "Kind"),
    Col("property", "Listing id", "property"),
    Col("title", "Listing"),
    Col("property_country", "Country of the property", "country"),
    Col("seller", "Seller id", "account"),
    Col("seller_name", "Seller", "person"),
    Col("buyer", "Buyer id", "account"),
    Col("buyer_name", "Buyer", "person"),
    Col("units", "Units", "int"),
    Col("amount", "Value", "money"),
    Col("currency", "Currency"),
    Col("fees", "Fees", "money"),
    Col("hours", "Hours from offer to trade", "hours"),
)
_TRADE_DIMS = (Dim("kind", "kind"), Dim("month", "month"), Dim("property", "property", "title"))
_LP_STATE = "CASE WHEN r.status = 'open' AND r.expires_at <= now() THEN 'expired' ELSE r.status END"
_LP_REQUESTS = (
    "SELECT r.created_at AS at, " + _month("r.created_at") + " AS month, r.id AS request,"
    " " + _LP_STATE + " AS state, r.seller_id AS account, u.full_name AS name,"
    " u.email AS email, u.country_of_residence AS investor_country,"
    " r.property_id AS property, p.title AS title, " + _P_COUNTRY + " AS property_country,"
    " r.units AS units,"
    " r.gross AS amount, 'USD' AS currency, r.filled_at AS filled_at"
    " FROM lp_exit_requests r LEFT JOIN properties p ON p.id = r.property_id"
    " LEFT JOIN users u ON u.id = r.seller_id"
    " WHERE [[u:r.seller_id]] AND [[p:r.property_id]]"
)
_LP_REQUEST_COLUMNS = (
    WHEN,
    MONTH,
    Col("request", "Request id"),
    Col("state", "State"),
    *PERSON,
    EMAIL,
    Col("investor_country", "Investor's country of residence", "country"),
    Col("property", "Listing id", "property"),
    Col("title", "Listing"),
    Col("property_country", "Country of the property", "country"),
    Col("units", "Units", "int"),
    Col("amount", "Value", "money"),
    Col("currency", "Currency"),
    Col("filled_at", "Filled (UTC)", "when"),
)
_LP_FILLS = (
    "SELECT x.created_at AS at, " + _month("x.created_at") + " AS month, x.id AS position,"
    " x.lp_user_id AS provider, pu.full_name AS provider_name, pu.email AS provider_email,"
    " x.property_id AS property, p.title AS title, " + _P_COUNTRY + " AS property_country,"
    " x.units AS units, x.principal_amount AS amount, 'USD' AS currency"
    " FROM lp_positions x LEFT JOIN lp_exit_requests r ON r.id = x.exit_request_id"
    " LEFT JOIN properties p ON p.id = x.property_id LEFT JOIN users pu ON pu.id = x.lp_user_id"
    " WHERE x.classification = 'active' AND x.created_at >= :lo AND x.created_at < :hi"
    " AND [[u:x.lp_user_id]] AND [[u:r.seller_id]] AND [[p:x.property_id]]"
)
_LP_FILL_COLUMNS = (
    WHEN,
    MONTH,
    Col("position", "Position id"),
    Col("provider", "Provider id", "provider"),
    Col("provider_name", "Provider", "person"),
    Col("provider_email", "Provider email", "email"),
    Col("property", "Listing id", "property"),
    Col("title", "Listing"),
    Col("property_country", "Country of the property", "country"),
    Col("units", "Units", "int"),
    Col("amount", "Paid", "money"),
    Col("currency", "Currency"),
)

# -- client money, liquidity and revenue (K-19, K-20, K-24): ``money``'s rules
_WALLETS = (
    "SELECT w.user_id AS account, u.full_name AS name, u.email AS email,"
    " u.country_of_residence AS country, w.balance AS available,"
    " w.pending_balance AS held, {amount} AS amount, 'USD' AS currency"
    " FROM wallets w LEFT JOIN users u ON u.id = w.user_id WHERE [[u:w.user_id]]"
)
_PROVIDER_W = (
    "(EXISTS (SELECT 1 FROM user_roles pr WHERE pr.user_id = w.user_id"
    " AND pr.role::text = 'liquidity_provider')"
    " OR EXISTS (SELECT 1 FROM lp_positions px WHERE px.lp_user_id = w.user_id))"
)
_WALLET_COLUMNS = (
    *PERSON,
    EMAIL,
    Col("country", "Country of residence", "country"),
    Col("available", "Available", "money"),
    Col("held", "Held for withdrawals", "money"),
    Col("amount", "Counted", "money"),
    Col("currency", "Currency"),
)


def _kinds(kinds: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{k}'" for k in kinds) + ")"


_GROUP = (
    "CASE WHEN e.fee_kind IN " + _kinds(EARNED) + " THEN 'earned'"
    " WHEN e.fee_kind IN " + _kinds(GIVEN_AWAY) + " THEN 'given away'"
    " WHEN e.fee_kind IN " + _kinds(PROMOTIONS) + " THEN 'promotion' ELSE 'other' END"
)
_REVENUE = (
    "SELECT e.occurred_at AS at, " + _month("e.occurred_at") + " AS month,"
    " e.fee_kind AS kind, " + _GROUP + " AS revenue_group, e.amount AS amount,"
    " 'USD' AS currency, e.source_type AS source, e.property_id AS property,"
    " p.title AS title, " + _P_COUNTRY + " AS property_country, e.user_id AS account,"
    " u.full_name AS name, u.email AS email,"
    " u.country_of_residence AS account_country, CAST(e.entry_key AS text) AS entry"
    " FROM platform_revenue_entries e LEFT JOIN properties p ON p.id = e.property_id"
    " LEFT JOIN users u ON u.id = e.user_id"
    " WHERE e.occurred_at >= :lo AND e.occurred_at < :hi AND [[line]] AND {kinds}"
)
_REVENUE_COLUMNS = (
    WHEN,
    MONTH,
    Col("kind", "Kind"),
    Col("revenue_group", "Group"),
    Col("amount", "Amount", "money"),
    Col("currency", "Currency"),
    Col("source", "Source"),
    Col("property", "Listing id", "property"),
    Col("title", "Listing"),
    Col("property_country", "Country of the property", "country"),
    *PERSON,
    EMAIL,
    # the account's own country: the broker's on a commission, the provider's on a fee
    # share, so never read as the investor's (an R-27 residence filter leaves it out)
    Col("account_country", "Country of residence of the account", "country"),
)
_REVENUE_DIMS = (
    Dim("kind", "kind"),
    Dim("revenue_group", "revenue_group"),
    Dim("month", "month"),
    Dim("property", "property", "title"),
)
_KNOWN = _kinds(EARNED + GIVEN_AWAY + PROMOTIONS)
_KNOWN_NET = "e.fee_kind IN " + _kinds(EARNED + GIVEN_AWAY)

# -- holdings (K-22): units held today, however they came (``stats``' holdings)
_HOLDINGS = (
    "SELECT h.account, u.full_name AS name, u.email AS email,"
    " u.country_of_residence AS investor_country, h.property,"
    " p.title AS title, " + _P_COUNTRY + " AS property_country, p.developer_id AS developer,"
    " d.name AS developer_name, p.owner_id AS owner, ou.full_name AS owner_name, h.units"
    " FROM (SELECT l.user_id AS account, l.property_id AS property, sum(l.units) AS units"
    " FROM ownership_ledger l GROUP BY l.user_id, l.property_id HAVING sum(l.units) > 0) h"
    " LEFT JOIN users u ON u.id = h.account LEFT JOIN properties p ON p.id = h.property"
    " LEFT JOIN saved_developers d ON d.id = p.developer_id"
    " LEFT JOIN users ou ON ou.id = p.owner_id"
    " WHERE [[u:h.account]] AND [[p:h.property]]"
)

# -- settlement time (K-25): from the request to its completion
_HOURS = "round(CAST(extract(epoch FROM ({done} - {began})) / 3600.0 AS numeric), 2)"
_SETTLE_WD = (
    "SELECT wd.completed_at AS at, " + _month("wd.completed_at") + " AS month,"
    " wd.id AS record, wd.reference AS reference, wd.user_id AS account,"
    " u.full_name AS name, u.email AS email, u.country_of_residence AS country,"
    " wd.method AS kind, wd.amount AS amount,"
    " 'USD' AS currency,"
    " " + _HOURS.format(done="wd.completed_at", began="wd.created_at") + " AS hours"
    " FROM withdrawals wd LEFT JOIN users u ON u.id = wd.user_id"
    " WHERE wd.status = 'completed' AND wd.completed_at >= :lo AND wd.completed_at < :hi"
    " AND [[u:wd.user_id]]"
)
# a transfer is due from the later of its request and the day the sender chose
_DUE_FROM = "greatest(tr.created_at, tr.deliver_on::timestamp AT TIME ZONE 'UTC')"
_SETTLE_TR = (
    "SELECT tr.delivered_at AS at, " + _month("tr.delivered_at") + " AS month,"
    " tr.id AS record, tr.reference AS reference, tr.sender_id AS account,"
    " u.full_name AS name, u.email AS email, u.country_of_residence AS country,"
    " tr.asset AS kind, tr.amount AS amount,"
    " 'USD' AS currency,"
    " greatest(" + _HOURS.format(done="tr.delivered_at", began=_DUE_FROM) + ", 0) AS hours"
    " FROM transfers tr LEFT JOIN users u ON u.id = tr.sender_id"
    " WHERE tr.status = 'delivered' AND tr.delivered_at >= :lo AND tr.delivered_at < :hi"
    " AND [[u:tr.sender_id]] AND [[u:tr.recipient_id]] AND [[p:tr.property_id]]"
)
_SETTLE_LP = (
    "SELECT r.filled_at AS at, " + _month("r.filled_at") + " AS month, r.id AS record,"
    " NULL AS reference, r.seller_id AS account, u.full_name AS name, u.email AS email,"
    " u.country_of_residence AS country, 'liquidity request' AS kind, r.gross AS amount,"
    " 'USD' AS currency,"
    " " + _HOURS.format(done="r.filled_at", began="r.created_at") + " AS hours"
    " FROM lp_exit_requests r LEFT JOIN users u ON u.id = r.seller_id"
    " WHERE r.status = 'filled' AND r.filled_at >= :lo AND r.filled_at < :hi"
    " AND [[u:r.seller_id]] AND [[p:r.property_id]]"
)
_SETTLE_PAY = (
    "SELECT x.at, " + _month("x.at") + " AS month, x.record, NULL AS reference, x.account,"
    " u.full_name AS name, u.email AS email, u.country_of_residence AS country, x.kind,"
    " x.amount, x.currency, x.hours FROM ("
    " SELECT dep.at AS at, pay.id AS record, pay.user_id AS account, NULL::uuid AS pid,"
    " pay.provider || ' deposit' AS kind, pay.amount AS amount,"
    " upper(coalesce(pay.currency, 'USD')) AS currency,"
    " " + _HOURS.format(done="dep.at", began="pay.created_at") + " AS hours"
    " FROM payments pay JOIN LATERAL (SELECT min(t.created_at) AS at FROM transactions t"
    " WHERE t.source_type = 'payment' AND t.source_id = pay.id AND t.type::text = 'deposit')"
    " dep ON dep.at IS NOT NULL"
    " WHERE pay.purpose = 'deposit' AND pay.status = 'succeeded'"
    " UNION ALL"
    " SELECT i.confirmed_at, pay.id, pay.user_id, i.property_id,"
    " pay.provider || ' purchase', pay.amount,"
    " upper(coalesce(pay.currency, 'USD')),"
    " " + _HOURS.format(done="i.confirmed_at", began="pay.created_at") + ""
    " FROM payments pay JOIN investments i ON i.id = pay.related_investment_id"
    " WHERE pay.purpose = 'investment' AND pay.status = 'succeeded'"
    " AND i.confirmed_at IS NOT NULL) x"
    " LEFT JOIN users u ON u.id = x.account"
    " WHERE x.at >= :lo AND x.at < :hi AND [[u:x.account]] AND [[p:x.pid]]"
)
_SETTLE_COLUMNS = (
    Col("at", "Completed (UTC)", "when"),
    MONTH,
    Col("record", "Record id"),
    Col("reference", "Reference"),
    *PERSON,
    EMAIL,
    Col("country", "Country of residence", "country"),
    Col("kind", "Kind"),
    Col("amount", "Amount", "money"),
    Col("currency", "Currency"),
    Col("hours", "Hours", "hours"),
)

# -- transactions per party (K-26, REQ-024)
_TRANSACTIONS = (
    "SELECT t.created_at AS at, " + _month("t.created_at") + " AS month, t.id AS record,"
    " t.type::text AS kind, t.user_id AS account, u.full_name AS name, u.email AS email,"
    " u.country_of_residence AS country, t.amount AS amount"
    " FROM transactions t LEFT JOIN users u ON u.id = t.user_id"
    " WHERE t.status = 'completed' AND t.created_at >= :lo AND t.created_at < :hi"
    " AND [[u:t.user_id]]"
)
_TX_COLUMNS = (
    WHEN,
    MONTH,
    Col("record", "Entry id"),
    Col("kind", "Kind"),
    *PERSON,
    EMAIL,
    Col("country", "Country of residence", "country"),
    Col("amount", "Amount (USD)", "money"),
)

# -- referral channels (K-23): a member a broker referred, when the referral was made
_REFERRED = (
    "SELECT br.created_at AS at, " + _month("br.created_at") + " AS month,"
    " br.client_id AS account, u.full_name AS name, u.email AS email,"
    " u.country_of_residence AS country, br.broker_id AS broker, bu.full_name AS broker_name"
    " FROM broker_referrals br LEFT JOIN users u ON u.id = br.client_id"
    " LEFT JOIN users bu ON bu.id = br.broker_id"
    " WHERE br.created_at >= :lo AND br.created_at < :hi"
    " AND [[u:br.client_id]] AND [[u:br.broker_id]]"
)
_REFERRED_COLUMNS = (
    Col("at", "Referred (UTC)", "when"),
    MONTH,
    *PERSON,
    EMAIL,
    Col("country", "Country of residence", "country"),
    Col("broker", "Broker id", "broker"),
    Col("broker_name", "Broker", "person"),
)


# ------------------------------------------------------------------------------- figures
def _inv(key: str, kpi: str, label: str, words: str, extra: str = "", flow: bool = False):
    return Figure(
        key,
        kpi,
        label,
        words,
        _q(_INV + extra),
        _INV_COLUMNS,
        flow=flow,
        order="r.joined DESC, r.account",
        dims=_INV_DIMS,
    )


def _prop(key: str, kpi: str, label: str, words: str, extra: str = "", **kw: Any) -> Figure:
    return Figure(
        key,
        kpi,
        label,
        words,
        _q(_PROP + extra),
        _PROP_COLUMNS,
        order="r.title, r.property",
        dims=_PROP_DIMS,
        **kw,
    )


def _parties(
    key: str, kind: str, label: str, words: str, active_label: str, active_words: str
) -> tuple[Figure, Figure]:
    """K-09 and K-10 for one kind of party: the statistics' category and its activity."""
    cols = _party_columns(kind)
    return (
        Figure(key, "K-09", label, words, _party(key, False), cols, order="r.joined DESC, r.party"),
        Figure(
            "active_" + key,
            "K-10",
            active_label,
            active_words,
            _party(key, True),
            cols,
            flow=True,
            order="r.joined DESC, r.party",
        ),
    )


_SALES_F = Figure(
    "sales",
    "K-12",
    "Primary sales",
    "Purchases from the listings that went through, and installment plans started, at their"
    " full price (fees apart), in the period.",
    _q(_SALES),
    _SALES_COLUMNS,
    measure="sum",
    of="amount",
    flow=True,
    order="r.at DESC, r.record",
    dims=_SALES_DIMS,
    unit="money",
)
_DUE_F = Figure(
    "due",
    "K-14",
    "Installments due",
    "Installments of running plans not paid yet, late or not, with their fees.",
    _q(_INSTALLMENTS + _UNPAID),
    _INST_COLUMNS,
    measure="sum",
    of="amount",
    order="r.due, r.installment",
    dims=_INST_DIMS,
    unit="money",
)
_OVERDUE_F = dataclasses.replace(
    _DUE_F,
    key="overdue",
    kpi="K-15",
    label="Amount overdue",
    words="Installments of running plans past their due date and not paid, with their fees.",
    sql=_q(_INSTALLMENTS + _LATE),
)
_TRADES_F = Figure(
    "trades",
    "K-16",
    "Secondary trades",
    "Trades between investors on the secondary market in the period.",
    _q(_TRADES),
    _TRADE_COLUMNS,
    flow=True,
    order="r.at DESC, r.trade",
    dims=_TRADE_DIMS,
)
_REVENUE_F = Figure(
    "revenue",
    "K-19",
    "Platform revenue",
    "The fees the platform earned in the period, less the parts given away (broker commissions,"
    " the liquidity providers' share, fees given back). Promotions are shown apart.",
    lambda inc: _tests(_REVENUE.replace("{kinds}", _KNOWN_NET), inc),
    _REVENUE_COLUMNS,
    measure="sum",
    of="amount",
    flow=True,
    order="r.at DESC, r.kind, r.entry",
    dims=_REVENUE_DIMS,
    unit="money",
)
_SETTLE_DIMS = (Dim("kind", "kind"), Dim("month", "month"))
# the words of "active" are the statistics' own (``stats.CATEGORIES``' active_words)
_BROKERS, _ACTIVE_BROKERS = _parties(
    "brokers",
    "broker",
    "Brokers",
    "Everyone with the broker role, a broker code, a referral, a lead or a commission.",
    "Active brokers",
    "A referral or a commission in the period.",
)
_OWNERS, _ACTIVE_OWNERS = _parties(
    "owners",
    "owner",
    "Property owners",
    "Everyone with the owner role or a listing they created.",
    "Active property owners",
    "A listing of theirs sold units in the period.",
)
_PROVIDERS, _ACTIVE_PROVIDERS = _parties(
    "providers",
    "provider",
    "Liquidity providers",
    "Everyone with the liquidity provider role or a position.",
    "Active liquidity providers",
    "Took a position in the period.",
)
_DEVELOPERS, _ACTIVE_DEVELOPERS = _parties(
    "developers",
    "developer",
    "Developers",
    "Every saved developer.",
    "Active developers",
    "A listing of theirs sold units in the period (a purchase or a plan started).",
)

FIGURES_LIST: tuple[Figure, ...] = (
    # ---- listings
    _prop("listings", "K-05", "All listings", "Every listing, whatever its state."),
    _prop(
        "published",
        "K-05",
        "Published listings",
        "Listings shown on the site: active, funded or closed.",
        _PUBLISHED,
    ),
    _prop(
        "contracted",
        "K-07",
        "Contracted properties",
        "Published, funded or closed listings with the SPV document on file.",
        _PUBLISHED + _SPV,
    ),
    _prop(
        "contracted_value",
        "K-07",
        "Value of the contracted properties",
        "The total value of the contracted properties, per currency.",
        _PUBLISHED + _SPV,
        measure="sum",
        of="value",
        unit="money",
    ),
    _prop(
        "open",
        "K-08",
        "Open for purchase",
        "Active listings with units still for sale.",
        " AND p.status::text = 'active' AND p.available_units > 0",
    ),
    _prop(
        "sold_out",
        "K-08",
        "Sales complete",
        "Funded listings: every unit sold.",
        " AND p.status::text = 'funded'",
    ),
    _prop(
        "offered",
        "K-11",
        "Value offered",
        "The total value of the published listings, per currency.",
        _PUBLISHED,
        measure="sum",
        of="value",
        unit="money",
    ),
    # ---- investors
    _inv(
        "investors",
        "K-01",
        "Registered investors",
        "Open accounts with the investor role, staff accounts left out.",
    ),
    _inv(
        "new_investors",
        "K-01",
        "New investors",
        "Investors who signed up in the period (open accounts, staff left out).",
        _SIGNED_UP,
        flow=True,
    ),
    _inv(
        "verified",
        "K-02",
        "Verified investors",
        "Registered investors whose identity check is verified.",
        " AND " + _VERIFIED,
    ),
    _inv(
        "buyers",
        "K-03",
        "Investors who bought",
        "Registered investors with a purchase that went through, an installment plan they"
        " started, or units bought with reinvested returns.",
        " AND " + _BOUGHT_U,
    ),
    _inv(
        "holders",
        "K-04",
        "Investors holding units",
        "Registered investors who hold more than zero units of at least one property today.",
        " AND " + _HOLDING_U,
    ),
    # ---- parties
    _BROKERS,
    _OWNERS,
    _PROVIDERS,
    _DEVELOPERS,
    _ACTIVE_BROKERS,
    _ACTIVE_OWNERS,
    _ACTIVE_PROVIDERS,
    _ACTIVE_DEVELOPERS,
    # ---- sales and collection
    _SALES_F,
    dataclasses.replace(
        _SALES_F,
        key="sales_count",
        label="Sales made",
        words="The purchases and the plans started in the period, each once.",
        measure="count",
        of="",
        unit="count",
    ),
    dataclasses.replace(
        _SALES_F,
        key="sales_buyers",
        label="Investors who bought in the period",
        words="Different investors with a purchase or a plan started in the period.",
        measure="distinct",
        of="account",
        unit="count",
    ),
    Figure(
        "collected",
        "K-13",
        "Money collected",
        "Money received for the listings in the period: the purchases made, and the plans'"
        " installments paid (their principal, fees apart).",
        _q(_COLLECTED),
        _COLLECTED_COLUMNS,
        measure="sum",
        of="amount",
        flow=True,
        order="r.at DESC, r.record",
        dims=(
            Dim("kind", "kind"),
            Dim("method", "method"),
            Dim("month", "month"),
            Dim("property", "property", "title"),
        ),
        unit="money",
    ),
    # ---- installments
    _DUE_F,
    _OVERDUE_F,
    dataclasses.replace(
        _OVERDUE_F,
        key="overdue_count",
        label="Number of overdue installments",
        words="How many installments are past their due date and not paid.",
        measure="count",
        of="",
        unit="count",
    ),
    dataclasses.replace(
        _OVERDUE_F,
        key="overdue_investors",
        label="Investors with an overdue installment",
        words="Different investors who owe at least one overdue installment.",
        measure="distinct",
        of="account",
        unit="count",
    ),
    dataclasses.replace(
        _DUE_F,
        key="due_in_period",
        label="Installments falling due in the period",
        words="Installments of started plans whose due date is in the period, paid or not.",
        sql=_q(
            _INSTALLMENTS + " AND ip.status IN " + _STARTED + ""
            " AND pp.status IN ('scheduled', 'overdue', 'paid')"
            " AND pp.due_date >= CAST(:lod AS date) AND pp.due_date < CAST(:hid AS date)"
        ),
        flow=True,
    ),
    dataclasses.replace(
        _DUE_F,
        key="paid_in_period",
        label="Installments paid in the period",
        words="Installments of started plans paid in the period, with their fees.",
        sql=_q(
            _INSTALLMENTS + " AND ip.status IN " + _STARTED + " AND pp.status = 'paid'"
            " AND coalesce(pp.paid_at, pp.created_at) >= :lo"
            " AND coalesce(pp.paid_at, pp.created_at) < :hi"
        ),
        flow=True,
        order="r.paid_at DESC, r.installment",
    ),
    # ---- markets
    _TRADES_F,
    dataclasses.replace(
        _TRADES_F,
        key="trade_value",
        label="Value traded",
        words="The value of the units traded between investors in the period, at the trade"
        " price (parts of installment plans are shown apart).",
        sql=_q(_TRADES + " AND t.plan_id IS NULL"),
        measure="sum",
        of="amount",
        unit="money",
    ),
    dataclasses.replace(
        _TRADES_F,
        key="trade_plan_cash",
        label="Cash paid for parts of plans",
        words="What buyers paid in the period for parts of running installment plans: the"
        " seller's paid share; the rest of the plan is taken over, not paid.",
        sql=_q(_TRADES + " AND t.plan_id IS NOT NULL"),
        measure="sum",
        of="amount",
        unit="money",
    ),
    dataclasses.replace(
        _TRADES_F,
        key="trade_units",
        label="Units traded",
        words="The units that changed hands on the secondary market in the period.",
        measure="sum",
        of="units",
        unit="units",
    ),
    dataclasses.replace(
        _TRADES_F,
        key="trade_sellers",
        label="Different sellers",
        words="Different investors who sold on the secondary market in the period.",
        measure="distinct",
        of="seller",
    ),
    dataclasses.replace(
        _TRADES_F,
        key="trade_buyers",
        label="Different buyers",
        words="Different investors who bought on the secondary market in the period.",
        measure="distinct",
        of="buyer",
    ),
    dataclasses.replace(
        _TRADES_F,
        key="offer_hours",
        kpi="K-17",
        label="Time for an offer to sell",
        words="Average hours from an offer put on the secondary market to its trade, over the"
        " period's trades.",
        sql=_q(_TRADES + " AND l.id IS NOT NULL"),
        measure="avg",
        of="hours",
        unit="hours",
    ),
    Figure(
        "lp_received",
        "K-18",
        "Requests to the liquidity providers",
        "Requests to sell to the liquidity providers made in the period, in every state.",
        _q(_LP_REQUESTS + " AND r.created_at >= :lo AND r.created_at < :hi"),
        _LP_REQUEST_COLUMNS,
        flow=True,
        order="r.at DESC, r.request",
        dims=(Dim("state", "state"), Dim("month", "month"), Dim("property", "property", "title")),
    ),
    Figure(
        "lp_open",
        "K-18",
        "Requests waiting for a provider",
        "Requests to the liquidity providers open now and not past their time.",
        _q(_LP_REQUESTS + " AND r.status = 'open' AND r.expires_at > now()"),
        _LP_REQUEST_COLUMNS,
        order="r.at, r.request",
        dims=(Dim("property", "property", "title"),),
    ),
    Figure(
        "lp_bought",
        "K-18",
        "Bought by the liquidity providers",
        "What the providers bought in the period: their fills, partial ones included.",
        _q(_LP_FILLS),
        _LP_FILL_COLUMNS,
        flow=True,
        order="r.at DESC, r.position",
        dims=(Dim("month", "month"), Dim("property", "property", "title")),
    ),
    Figure(
        "lp_bought_value",
        "K-18",
        "Paid by the liquidity providers",
        "What the providers paid for their fills in the period.",
        _q(_LP_FILLS),
        _LP_FILL_COLUMNS,
        measure="sum",
        of="amount",
        flow=True,
        order="r.at DESC, r.position",
        dims=(Dim("month", "month"), Dim("property", "property", "title")),
        unit="money",
    ),
    Figure(
        "lp_active_providers",
        "K-18",
        "Active liquidity providers",
        "Different providers who bought in the period.",
        _q(_LP_FILLS),
        _LP_FILL_COLUMNS,
        measure="distinct",
        of="provider",
        flow=True,
        order="r.at DESC, r.position",
        dims=(Dim("month", "month"), Dim("property", "property", "title")),
    ),
    # ---- money
    _REVENUE_F,
    dataclasses.replace(
        _REVENUE_F,
        key="revenue_earned",
        label="Fees earned",
        words="The fees the platform earned in the period, before the parts given away.",
        sql=lambda inc: _tests(_REVENUE.replace("{kinds}", "e.fee_kind IN " + _kinds(EARNED)), inc),
    ),
    dataclasses.replace(
        _REVENUE_F,
        key="revenue_given",
        label="Given away",
        words="Broker commissions, the liquidity providers' share and fees given back, in the"
        " period (negative amounts).",
        sql=lambda inc: _tests(
            _REVENUE.replace("{kinds}", "e.fee_kind IN " + _kinds(GIVEN_AWAY)), inc
        ),
    ),
    dataclasses.replace(
        _REVENUE_F,
        key="promotions",
        label="Promotions the platform bore",
        words="Discounts and shortfalls the platform bore in the period, shown apart: whether"
        " they come out of revenue is a business decision.",
        sql=lambda inc: _tests(
            _REVENUE.replace("{kinds}", "e.fee_kind IN " + _kinds(PROMOTIONS)), inc
        ),
    ),
    dataclasses.replace(
        _REVENUE_F,
        key="revenue_other",
        label="Other revenue lines",
        words="Revenue lines of a kind the lists above do not name yet: shown, never dropped.",
        sql=lambda inc: _tests(_REVENUE.replace("{kinds}", "e.fee_kind NOT IN " + _KNOWN), inc),
    ),
    Figure(
        "client_money",
        "K-20",
        "Client money",
        "What the members hold on the platform now, including what is held for withdrawals.",
        _q(_WALLETS.replace("{amount}", "w.balance + w.pending_balance")),
        _WALLET_COLUMNS,
        measure="sum",
        of="amount",
        order="r.amount DESC, r.account",
        unit="money",
    ),
    Figure(
        "provider_balances",
        "K-24",
        "Liquidity providers' balances",
        "What the liquidity providers have in their wallets now, ready to buy.",
        _q(_WALLETS.replace("{amount}", "w.balance") + " AND " + _PROVIDER_W),
        _WALLET_COLUMNS,
        measure="sum",
        of="amount",
        order="r.amount DESC, r.account",
        unit="money",
    ),
    Figure(
        "client_available",
        "K-24",
        "Money the clients can use",
        "What the other members can use now: their wallet balances, less what is held for"
        " withdrawals.",
        _q(_WALLETS.replace("{amount}", "w.balance") + " AND NOT " + _PROVIDER_W),
        _WALLET_COLUMNS,
        measure="sum",
        of="amount",
        order="r.amount DESC, r.account",
        unit="money",
    ),
    # ---- the investor's journey (K-21): those who signed up in the period, and how far they
    # have got now; each step includes the ones before it
    _inv(
        "funnel_signed_up",
        "K-21",
        "Signed up in the period",
        "Investors who signed up in the period.",
        _SIGNED_UP,
        flow=True,
    ),
    _inv(
        "funnel_verified",
        "K-21",
        "Verified their identity",
        "Of those, the ones whose identity is verified.",
        _SIGNED_UP + " AND " + _VERIFIED,
        flow=True,
    ),
    _inv(
        "funnel_money_in",
        "K-21",
        "Put money in",
        "Of those, the ones who deposited to their wallet or paid for a purchase.",
        _SIGNED_UP + " AND " + _VERIFIED + " AND " + _MONEY_IN,
        flow=True,
    ),
    _inv(
        "funnel_bought",
        "K-21",
        "Made a first purchase",
        "Of those, the ones who bought from a listing.",
        _SIGNED_UP + " AND " + _VERIFIED + " AND " + _MONEY_IN + " AND " + _BOUGHT_U,
        flow=True,
    ),
    _inv(
        "funnel_repeat",
        "K-21",
        "Bought again",
        "Of those, the ones with two purchases or plans or more.",
        _SIGNED_UP + " AND " + _VERIFIED + " AND " + _MONEY_IN + " AND " + _BOUGHT_U + ""
        " AND " + _REPEAT,
        flow=True,
    ),
    # ---- holdings (K-22)
    Figure(
        "holdings",
        "K-22",
        "Units held",
        "Units of each property held by each person today, however they came to them.",
        _q(_HOLDINGS),
        (
            *PERSON,
            EMAIL,
            Col("investor_country", "Investor's country of residence", "country"),
            Col("property", "Listing id", "property"),
            Col("title", "Listing"),
            Col("property_country", "Country of the property", "country"),
            Col("developer", "Developer id", "developer"),
            Col("developer_name", "Developer"),
            Col("owner", "Owner id", "owner"),
            Col("owner_name", "Owner", "person"),
            Col("units", "Units", "int"),
        ),
        measure="sum",
        of="units",
        order="r.units DESC, r.account, r.property",
        dims=(
            Dim("property", "property", "title"),
            Dim("developer", "developer", "developer_name"),
            Dim("owner", "owner", "owner_name", person=True),
            Dim("property_country", "property_country"),
        ),
        unit="units",
    ),
    # ---- settlement time (K-25)
    Figure(
        "settle_withdrawals",
        "K-25",
        "Withdrawals",
        "Average hours from asking for a withdrawal to its completion, over the withdrawals"
        " completed in the period.",
        _q(_SETTLE_WD),
        _SETTLE_COLUMNS,
        measure="avg",
        of="hours",
        flow=True,
        order="r.at DESC, r.record",
        dims=_SETTLE_DIMS,
        unit="hours",
    ),
    Figure(
        "settle_transfers",
        "K-25",
        "Transfers",
        "Average hours from a transfer being due (its request, or the day its sender chose) to"
        " its delivery, over the transfers delivered in the period.",
        _q(_SETTLE_TR),
        _SETTLE_COLUMNS,
        measure="avg",
        of="hours",
        flow=True,
        order="r.at DESC, r.record",
        dims=_SETTLE_DIMS,
        unit="hours",
    ),
    Figure(
        "settle_lp",
        "K-25",
        "Liquidity requests",
        "Average hours from a request to the liquidity providers to its fill, over the requests"
        " filled in the period.",
        _q(_SETTLE_LP),
        _SETTLE_COLUMNS,
        measure="avg",
        of="hours",
        flow=True,
        order="r.at DESC, r.record",
        dims=_SETTLE_DIMS,
        unit="hours",
    ),
    Figure(
        "settle_payments",
        "K-25",
        "Card and crypto payments",
        "Average hours from a card or crypto checkout to the money landing: the deposit in the"
        " wallet, or the purchase confirmed, over the payments settled in the period.",
        _q(_SETTLE_PAY),
        _SETTLE_COLUMNS,
        measure="avg",
        of="hours",
        flow=True,
        order="r.at DESC, r.record",
        dims=_SETTLE_DIMS,
        unit="hours",
    ),
    # ---- transactions per party (K-26)
    Figure(
        "transactions",
        "K-26",
        "Wallet transactions",
        "Completed entries in the members' wallets in the period, each once.",
        _q(_TRANSACTIONS),
        _TX_COLUMNS,
        flow=True,
        order="r.at DESC, r.record",
        dims=(Dim("kind", "kind"), Dim("month", "month")),
    ),
    Figure(
        "transacting",
        "K-26",
        "Members with a transaction",
        "Different members with at least one completed wallet entry in the period.",
        _q(_TRANSACTIONS),
        _TX_COLUMNS,
        measure="distinct",
        of="account",
        flow=True,
        order="r.at DESC, r.record",
        dims=(Dim("kind", "kind"), Dim("month", "month")),
    ),
    Figure(
        "transactions_per_member",
        "K-26",
        "Transactions per member",
        "The completed wallet entries of the period divided by the different members who"
        " made them.",
        _q(_TRANSACTIONS),
        _TX_COLUMNS,
        measure="per",
        of="account",
        flow=True,
        order="r.at DESC, r.record",
        dims=(Dim("kind", "kind"), Dim("month", "month")),
        unit="ratio",
    ),
    # ---- referral channels (K-23)
    Figure(
        "referred",
        "K-23",
        "Clients referred by brokers",
        "Members who joined through a broker's referral in the period.",
        _q(_REFERRED),
        _REFERRED_COLUMNS,
        flow=True,
        order="r.at DESC, r.account",
        dims=(Dim("broker", "broker", "broker_name", person=True), Dim("month", "month")),
    ),
)


# ------------------------------------------------- the records sections (letter 2026-12-15)
# Expenses, providers' fees and technical commitments in USD at the rate kept on each record
# (one without a rate is left out of the sum and listed on the operating result as incomplete).
def _day(col: str) -> str:
    return f"({col}::timestamp AT TIME ZONE 'UTC')"


_IN_PERIOD = (
    "{col} >= CAST(CAST(:lo AS timestamptz) AT TIME ZONE 'UTC' AS date)"
    " AND {col} < CAST(CAST(:hi AS timestamptz) AT TIME ZONE 'UTC' AS date)"
)
_EXP_FROM = (
    " FROM expenses e LEFT JOIN cc_lists c ON c.id = e.category_id"
    " LEFT JOIN cc_lists pl ON pl.id = e.platform_id"
)
_EXP_DUE = (
    "SELECT " + _day("e.expense_date") + " AS at, to_char(e.expense_date, 'YYYY-MM') AS month,"
    " e.id AS record, e.ref AS reference, e.description AS description, c.name AS category,"
    " pl.name AS platform, e.status AS state, e.total AS original_amount,"
    " e.currency AS original_currency, e.fx_rate AS rate, e.total_usd AS amount,"
    " 'USD' AS currency" + _EXP_FROM + " WHERE e.status IN ('approved', 'partly_paid', 'paid')"
    " AND e.total_usd IS NOT NULL AND " + _IN_PERIOD.format(col="e.expense_date")
)
_EXP_PAID = (
    "SELECT " + _day("p.paid_on") + " AS at, to_char(p.paid_on, 'YYYY-MM') AS month,"
    " e.id AS record, e.ref AS reference, e.description AS description, c.name AS category,"
    " pl.name AS platform, e.status AS state, p.amount AS original_amount,"
    " e.currency AS original_currency, e.fx_rate AS rate,"
    " round(p.amount * e.fx_rate, 2) AS amount, 'USD' AS currency"
    " FROM expense_payments p JOIN expenses e ON e.id = p.expense_id"
    " LEFT JOIN cc_lists c ON c.id = e.category_id LEFT JOIN cc_lists pl ON pl.id = e.platform_id"
    " WHERE e.fx_rate IS NOT NULL AND " + _IN_PERIOD.format(col="p.paid_on")
)
_EXP_LEFT = (
    "SELECT " + _day("e.expense_date") + " AS at, to_char(e.expense_date, 'YYYY-MM') AS month,"
    " e.id AS record, e.ref AS reference, e.description AS description, c.name AS category,"
    " pl.name AS platform, e.status AS state, e.due_date AS due,"
    " e.total - coalesce(pd.paid, 0) AS original_amount, e.currency AS original_currency,"
    " e.fx_rate AS rate, round((e.total - coalesce(pd.paid, 0)) * e.fx_rate, 2) AS amount,"
    " 'USD' AS currency" + _EXP_FROM + " LEFT JOIN (SELECT expense_id, sum(amount) AS paid"
    " FROM expense_payments GROUP BY expense_id) pd ON pd.expense_id = e.id"
    " WHERE e.status IN ('approved', 'partly_paid') AND e.fx_rate IS NOT NULL"
)
_EXP_COLUMNS = (
    WHEN,
    MONTH,
    Col("reference", "Expense"),
    Col("description", "Description"),
    Col("category", "Category"),
    Col("platform", "Platform"),
    Col("state", "State"),
    Col("original_amount", "Amount in its currency", "money"),
    Col("original_currency", "Its currency"),
    Col("rate", "Rate to USD"),
    Col("amount", "Amount (USD)", "money"),
    Col("currency", "Currency"),
)
_EXP_DIMS = (
    Dim("category", "category"),
    Dim("platform", "platform"),
    Dim("month", "month"),
    Dim("state", "state"),
)
_SIGNED_FEE = "CASE WHEN f.kind IN ('refund', 'reversal') THEN -f.total_usd ELSE f.total_usd END"
_FEES = (
    "SELECT " + _day("f.fee_date") + " AS at, to_char(f.fee_date, 'YYYY-MM') AS month,"
    " f.id AS record, f.ref AS reference, pr.name AS provider, f.service AS service,"
    " f.kind AS kind, f.borne_by AS borne_by,"
    " CASE WHEN f.estimated THEN 'estimate' ELSE 'actual' END AS basis,"
    " f.total AS original_amount, f.currency AS original_currency, f.fx_rate AS rate,"
    " " + _SIGNED_FEE + " AS amount, 'USD' AS currency"
    " FROM provider_fees f JOIN providers pr ON pr.id = f.provider_id"
    " WHERE f.void_reason IS NULL AND f.total_usd IS NOT NULL AND "
    + _IN_PERIOD.format(col="f.fee_date")
)
_FEE_COLUMNS = (
    WHEN,
    MONTH,
    Col("reference", "Fee"),
    Col("provider", "Provider"),
    Col("service", "Service"),
    Col("kind", "Kind"),
    Col("borne_by", "Borne by"),
    Col("basis", "Actual or estimate"),
    Col("original_amount", "Amount in its currency", "money"),
    Col("original_currency", "Its currency"),
    Col("rate", "Rate to USD"),
    Col("amount", "Cost (USD)", "money"),
    Col("currency", "Currency"),
)
_RENEWALS = (
    "SELECT " + _day("r.due_date") + " AS at, to_char(r.due_date, 'YYYY-MM') AS month,"
    " r.id AS record, r.ref AS reference, a.ref AS asset_ref, a.name AS asset,"
    " a.criticality AS importance,"
    " CASE WHEN r.due_date < current_date THEN 'overdue' ELSE 'upcoming' END AS state,"
    " r.due_date - current_date AS days_left, r.amount AS amount, r.currency AS currency"
    " FROM tech_renewals r JOIN tech_assets a ON a.id = r.asset_id"
    " WHERE r.status = 'upcoming' AND a.status <> 'cancelled'"
    " AND r.due_date <= current_date + 90"
)
_RENEWAL_COLUMNS = (
    WHEN,
    MONTH,
    Col("reference", "Renewal"),
    Col("asset_ref", "Asset"),
    Col("asset", "Name"),
    Col("importance", "Importance"),
    Col("state", "State"),
    Col("days_left", "Days left", "int"),
    Col("amount", "Amount", "money"),
    Col("currency", "Currency"),
)
_COMMITMENTS = (
    "SELECT a.id AS record, a.ref AS reference, a.name AS asset, cat.name AS category,"
    " a.billing_cycle AS cycle, a.cost AS original_amount, a.currency AS original_currency,"
    " rt.rate AS rate, round(a.cost * CASE a.billing_cycle WHEN 'monthly' THEN 12"
    " WHEN 'quarterly' THEN 4 ELSE 1 END * rt.rate, 2) AS amount, 'USD' AS currency"
    " FROM tech_assets a LEFT JOIN cc_lists cat ON cat.id = a.category_id"
    " CROSS JOIN LATERAL (SELECT CASE WHEN a.currency = 'USD' THEN 1 ELSE"
    " (SELECT x.rate_to_usd FROM fx_rates x WHERE x.currency = a.currency"
    " AND x.rate_date <= current_date ORDER BY x.rate_date DESC LIMIT 1) END AS rate) rt"
    " WHERE a.status = 'active' AND a.billing_cycle IN ('monthly', 'quarterly', 'yearly')"
    " AND rt.rate IS NOT NULL"
)
_COMMITMENT_COLUMNS = (
    Col("reference", "Asset"),
    Col("asset", "Name"),
    Col("category", "Category"),
    Col("cycle", "Billing cycle"),
    Col("original_amount", "Cost in its currency", "money"),
    Col("original_currency", "Its currency"),
    Col("rate", "Rate to USD"),
    Col("amount", "A year (USD)", "money"),
    Col("currency", "Currency"),
)
# the operating result (accrual): net revenue (K-19) less the approved expenses and the fees the
# platform bore that are not already in an expense
_RESULT = (
    "SELECT e.occurred_at AS at, " + _month("e.occurred_at") + " AS month, 'revenue' AS side,"
    " e.fee_kind AS kind, CAST(e.entry_key AS text) AS reference, e.amount AS amount,"
    " 'USD' AS currency FROM platform_revenue_entries e"
    " WHERE e.occurred_at >= :lo AND e.occurred_at < :hi AND [[line]] AND "
    + _KNOWN_NET
    + " UNION ALL SELECT "
    + _day("x.expense_date")
    + ", to_char(x.expense_date, 'YYYY-MM'),"
    " 'expense', coalesce(c.name, 'Not set'), x.ref, -x.total_usd, 'USD'"
    " FROM expenses x LEFT JOIN cc_lists c ON c.id = x.category_id"
    " WHERE x.status IN ('approved', 'partly_paid', 'paid') AND x.total_usd IS NOT NULL AND "
    + _IN_PERIOD.format(col="x.expense_date")
    + " UNION ALL SELECT "
    + _day("f.fee_date")
    + ", to_char(f.fee_date, 'YYYY-MM'),"
    " 'provider fee', pr.name, f.ref, -(" + _SIGNED_FEE + "), 'USD'"
    " FROM provider_fees f JOIN providers pr ON pr.id = f.provider_id"
    " WHERE f.void_reason IS NULL AND f.total_usd IS NOT NULL AND f.expense_id IS NULL"
    " AND f.borne_by = 'platform' AND " + _IN_PERIOD.format(col="f.fee_date")
)
_RESULT_COLUMNS = (
    WHEN,
    MONTH,
    Col("side", "Side"),
    Col("kind", "Kind"),
    Col("reference", "Record"),
    Col("amount", "Amount (USD)", "money"),
    Col("currency", "Currency"),
)
_RECORD_FIGURES: tuple[Figure, ...] = (
    Figure(
        "expenses_due",
        "K-31",
        "Expenses due",
        "Approved expenses (approved, partly paid or paid) dated in the period, in USD at the rate"
        " kept on each.",
        _q(_EXP_DUE),
        _EXP_COLUMNS,
        measure="sum",
        of="amount",
        flow=True,
        order="r.at DESC, r.reference",
        dims=_EXP_DIMS,
        unit="money",
        area="costs",
    ),
    Figure(
        "expenses_paid",
        "K-32",
        "Expenses paid",
        "Payments made on expenses in the period, in USD at the expense's rate.",
        _q(_EXP_PAID),
        _EXP_COLUMNS,
        measure="sum",
        of="amount",
        flow=True,
        order="r.at DESC, r.reference",
        dims=_EXP_DIMS,
        unit="money",
        area="costs",
    ),
    Figure(
        "expenses_left",
        "K-33",
        "Expenses still to pay",
        "What is left to pay on the approved expenses, now, in USD.",
        _q(_EXP_LEFT),
        _EXP_COLUMNS,
        measure="sum",
        of="amount",
        order="r.at DESC, r.reference",
        dims=_EXP_DIMS,
        unit="money",
        area="costs",
    ),
    Figure(
        "provider_costs",
        "K-34",
        "Service providers' costs",
        "Fees charged by the service providers in the period, less their refunds and reversals,"
        " in USD; voided fees left out.",
        _q(_FEES),
        _FEE_COLUMNS,
        measure="sum",
        of="amount",
        flow=True,
        order="r.at DESC, r.reference",
        dims=(
            Dim("provider", "provider"),
            Dim("kind", "kind"),
            Dim("basis", "basis"),
            Dim("month", "month"),
        ),
        unit="money",
        area="costs",
    ),
    Figure(
        "renewals_due",
        "K-35",
        "Renewals due or overdue",
        "Open renewals of the technical assets due within 90 days, and those already overdue.",
        _q(_RENEWALS),
        _RENEWAL_COLUMNS,
        order="r.at, r.reference",
        dims=(Dim("state", "state"), Dim("importance", "importance"), Dim("month", "month")),
        area="tech",
    ),
    Figure(
        "tech_commitments",
        "K-36",
        "Technical commitments a year",
        "What the active assets paid monthly, quarterly or yearly cost in a year, in USD at the"
        " latest rate; usage-based and one-off costs are not in it.",
        _q(_COMMITMENTS),
        _COMMITMENT_COLUMNS,
        measure="sum",
        of="amount",
        order="r.reference",
        dims=(Dim("category", "category"), Dim("cycle", "cycle")),
        unit="money",
        area="tech",
    ),
    Figure(
        "operating_result",
        "K-37",
        "Operating result",
        "Platform revenue (K-19) less the approved expenses and the providers' fees the platform"
        " bore that are not in an expense, in the period, in USD (accrual basis).",
        _q(_RESULT),
        _RESULT_COLUMNS,
        measure="sum",
        of="amount",
        flow=True,
        order="r.at DESC, r.reference",
        dims=(Dim("side", "side"), Dim("kind", "kind"), Dim("month", "month")),
        unit="money",
        area="costs",
    ),
)
FIGURES_LIST = FIGURES_LIST + _RECORD_FIGURES
FIGURES = {f.key: f for f in FIGURES_LIST}


# ------------------------------------------------------------------------------- screens
@dataclass(frozen=True)
class Table:
    key: str
    title: str
    figure: str
    dim: str
    top: int = 0  # the share of the top N of the whole (concentration, K-22)
    kpi: str = ""  # when the table is an indicator of its own (K-22, K-23)


@dataclass(frozen=True)
class Screen:
    key: str
    code: str
    title: str
    cards: tuple[str, ...]
    tables: tuple[Table, ...] = ()
    area: str = ""  # a screen of a records section: shown to who sees it


SCREENS_LIST: tuple[Screen, ...] = (
    Screen(
        "summary",
        "S-01",
        "Executive summary",
        (
            "published",
            "contracted",
            "contracted_value",
            "offered",
            "open",
            "sold_out",
            "investors",
            "new_investors",
            "brokers",
            "owners",
            "providers",
            "developers",
            "sales",
            "collected",
            "trade_value",
            "revenue",
            "due",
            "overdue",
        ),
    ),
    Screen(
        "sales",
        "S-02",
        "Sales and collection",
        ("sales", "sales_count", "sales_buyers", "collected"),
        (
            Table("sales_kind", "Sales by kind", "sales", "kind"),
            Table("sales_month", "Sales by month", "sales", "month"),
            Table("sales_property", "Sales by listing", "sales", "property"),
            Table("collected_kind", "Money collected by kind", "collected", "kind"),
            Table("collected_method", "Money collected by how it was paid", "collected", "method"),
            Table("collected_month", "Money collected by month", "collected", "month"),
        ),
    ),
    Screen(
        "installments",
        "S-03",
        "Installments and arrears",
        (
            "due",
            "overdue",
            "overdue_count",
            "overdue_investors",
            "due_in_period",
            "paid_in_period",
        ),
        (
            Table("overdue_age", "Overdue by how late", "overdue", "age"),
            Table("overdue_property", "Overdue by listing", "overdue", "property"),
            Table("due_month", "Installments due by month", "due", "month"),
            Table(
                "due_period_state", "Falling due in the period, by state", "due_in_period", "state"
            ),
        ),
    ),
    Screen(
        "liquidity",
        "S-04",
        "Liquidity and trading",
        (
            "trades",
            "trade_value",
            "trade_plan_cash",
            "trade_units",
            "trade_sellers",
            "trade_buyers",
            "offer_hours",
            "lp_received",
            "lp_bought",
            "lp_bought_value",
            "lp_active_providers",
            "lp_open",
            "client_money",
            "provider_balances",
            "client_available",
        ),
        (
            Table("trades_kind", "Trades by kind", "trades", "kind"),
            Table("trades_month", "Value traded by month", "trade_value", "month"),
            Table("trades_property", "Value traded by listing", "trade_value", "property"),
            Table("lp_state", "Requests to the providers by state", "lp_received", "state"),
        ),
    ),
    Screen(
        "revenue",
        "S-05",
        "Platform revenue",
        ("revenue", "revenue_earned", "revenue_given", "promotions", "revenue_other"),
        (
            Table("revenue_kind", "Revenue by kind", "revenue", "kind"),
            Table("revenue_month", "Revenue by month", "revenue", "month"),
            Table("revenue_property", "Revenue by listing", "revenue", "property"),
            Table("promotions_kind", "Promotions by kind", "promotions", "kind"),
        ),
    ),
    Screen(
        "funnel",
        "S-06",
        "The investor's journey",
        (
            "funnel_signed_up",
            "funnel_verified",
            "funnel_money_in",
            "funnel_bought",
            "funnel_repeat",
        ),
        (Table("funnel_source", "Sign-ups by how they signed up", "funnel_signed_up", "source"),),
    ),
    Screen(
        "geography",
        "S-07",
        "Geography",
        ("sales", "investors"),
        (
            Table(
                "sales_property_country",
                "Sales by the country of the property",
                "sales",
                "property_country",
            ),
            Table(
                "published_country",
                "Published listings by the country of the property",
                "published",
                "property_country",
            ),
            Table(
                "sales_investor_country",
                "Sales by the investor's country of residence",
                "sales",
                "investor_country",
            ),
            Table(
                "investors_country",
                "Registered investors by their country of residence",
                "investors",
                "country",
            ),
        ),
    ),
    Screen(
        "concentration",
        "S-08",
        "Concentration, referrals and settlement",
        (
            "settle_withdrawals",
            "settle_transfers",
            "settle_lp",
            "settle_payments",
            "transactions",
            "transacting",
            "transactions_per_member",
            "referred",
        ),
        (
            Table("top_property", "Sales: the top five listings", "sales", "property", 5, "K-22"),
            Table(
                "top_developer", "Sales: the top five developers", "sales", "developer", 5, "K-22"
            ),
            Table("top_owner", "Sales: the top five owners", "sales", "owner", 5, "K-22"),
            Table(
                "held_property",
                "Units held: the top five listings",
                "holdings",
                "property",
                5,
                "K-22",
            ),
            Table(
                "held_developer",
                "Units held: the top five developers",
                "holdings",
                "developer",
                5,
                "K-22",
            ),
            Table("held_owner", "Units held: the top five owners", "holdings", "owner", 5, "K-22"),
            Table(
                "source_signups",
                "New investors by how they signed up",
                "new_investors",
                "source",
                kpi="K-23",
            ),
            Table(
                "source_buyers",
                "Buyers by how they signed up",
                "sales_buyers",
                "source",
                kpi="K-23",
            ),
            Table(
                "source_sales", "Sales by how the buyer signed up", "sales", "source", kpi="K-23"
            ),
            Table(
                "broker_referred", "Clients referred, by broker", "referred", "broker", kpi="K-23"
            ),
            Table("broker_buyers", "Buyers by broker", "sales_buyers", "broker", kpi="K-23"),
            Table("broker_sales", "Sales by broker", "sales", "broker", kpi="K-23"),
            Table("transactions_kind", "Wallet transactions by kind", "transactions", "kind"),
        ),
    ),
)
SCREENS_LIST = (
    *SCREENS_LIST,
    Screen(
        "costs",
        "S-09",
        "Costs, providers and commitments",
        (
            "revenue",
            "expenses_due",
            "expenses_paid",
            "expenses_left",
            "provider_costs",
            "operating_result",
            "renewals_due",
            "tech_commitments",
        ),
        (
            Table("expenses_category", "Expenses by category", "expenses_due", "category"),
            Table("expenses_platform", "Expenses by platform", "expenses_due", "platform"),
            Table("costs_provider", "Providers' costs by provider", "provider_costs", "provider"),
            Table("result_side", "Operating result by side", "operating_result", "side"),
            Table("renewals_state", "Renewals by state", "renewals_due", "state"),
        ),
        area="costs",
    ),
)
SCREENS = {s.key: s for s in SCREENS_LIST}


def _sees(staff: Staff, f: Figure) -> bool:
    return not f.area or staff.can_view(f.area)


# ------------------------------------------------------------------------------- reading
def _window(start: dt.date | None, end: dt.date | None) -> tuple[dt.datetime, dt.datetime]:
    """[start, end] whole days in UTC; the last 30 days when not given."""
    end = end or dt.datetime.now(dt.UTC).date()
    try:
        start = start or (end - dt.timedelta(days=DEFAULT_DAYS - 1))
        if start > end or (end - start).days > PERIOD_MAX_DAYS:
            raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422)
        lo, hi = day_start(start), day_after(end)
        lo - (hi - lo)  # the period before it must exist too
    except OverflowError as exc:
        raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422) from exc
    return lo, hi


def _before(lo: dt.datetime, hi: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """The period just before, of the same length."""
    return lo - (hi - lo), lo


def _params(lo: dt.datetime, hi: dt.datetime, more: dict[str, Any] | None = None) -> dict:
    return {"lo": lo, "hi": hi, "lod": lo.date(), "hid": hi.date(), **(more or {})}


def _figure(key: str) -> Figure:
    f = FIGURES.get(key)
    if f is None:
        raise AppError("CC_NOT_FOUND", "No such figure.", status_code=404)
    return f


def _dim(f: Figure, key: str) -> Dim:
    for d in f.dims:
        if d.key == key:
            return d
    raise AppError("CC_BAD_FILTER", "This figure has no such breakdown.", status_code=422)


def _agg(f: Figure) -> str:
    if f.measure == "sum":
        return f"coalesce(sum(r.{f.of}), 0)"
    if f.measure == "distinct":
        return f"count(DISTINCT r.{f.of})"
    if f.measure == "avg":
        return f"avg(r.{f.of})"
    if f.measure == "per":
        return f"(count(*)::numeric / nullif(count(DISTINCT r.{f.of}), 0))"
    return "count(*)"


def _narrow(f: Figure, dim: str | None, value: str | None) -> tuple[str, dict[str, Any]]:
    """The records of one breakdown value: ``"-"`` is no value."""
    if not dim:
        return "", {}
    d = _dim(f, dim)
    if value is None or value == "-":
        return f" AND r.{d.col} IS NULL", {}
    return f" AND CAST(r.{d.col} AS text) = :dv", {"dv": value}


def _money_text(v: Any) -> str:
    return str(decimal.Decimal(v or 0).quantize(_CENT))


def _exact(v: Any) -> str:
    """A record's amount: cents, or every digit it has when it has more (a revenue line can),
    so the records always add up to their figure."""
    d = decimal.Decimal(v)
    if d == d.quantize(_CENT):
        return str(d.quantize(_CENT))
    return format(d.normalize(), "f")


def _hours_text(v: Any) -> str | None:
    return None if v is None else str(decimal.Decimal(v).quantize(_CENT))


_DECIMAL = ("hours", "ratio")  # two decimals, and none when there is no record


def _out(f: Figure, v: Any) -> Any:
    if f.unit in _DECIMAL:
        return _hours_text(v)
    return int(v or 0)


async def value(
    session: AsyncSession,
    f: Figure,
    include_test: bool,
    lo: dt.datetime,
    hi: dt.datetime,
    where: str = "",
    params: dict[str, Any] | None = None,
) -> Any:
    """The figure over its records: a number, hours (None with no record), or per currency."""
    sql = f.sql(include_test)
    p = _params(lo, hi, params)
    if f.unit == "money":
        rows = (
            await session.execute(
                text(
                    f"SELECT r.currency, {_agg(f)} FROM ({sql}) r WHERE TRUE{where}"
                    " GROUP BY r.currency ORDER BY r.currency"
                ),
                p,
            )
        ).all()
        return [{"currency": c or "", "value": _money_text(v)} for c, v in rows]
    return _out(
        f, await session.scalar(text(f"SELECT {_agg(f)} FROM ({sql}) r WHERE TRUE{where}"), p)
    )


def _change(f: Figure, now: Any, before: Any) -> Any:
    """The difference with the period before (money per currency); hours and a figure with
    nothing before have only the difference they can have."""
    if before is None:
        return None
    if f.unit == "money":
        was = {b["currency"]: decimal.Decimal(b["value"]) for b in before}
        is_ = {n["currency"]: decimal.Decimal(n["value"]) for n in now}
        out = []
        for cur in sorted(set(was) | set(is_)):
            a, b = is_.get(cur, decimal.Decimal(0)), was.get(cur, decimal.Decimal(0))
            out.append(
                {
                    "currency": cur,
                    "value": _money_text(a - b),
                    "pct": None if b == 0 else str((100 * (a - b) / abs(b)).quantize(_CENT)),
                }
            )
        return out
    if f.unit in _DECIMAL:
        if now is None:
            return None
        return {
            "value": str((decimal.Decimal(now) - decimal.Decimal(before)).quantize(_CENT)),
            "pct": None,
        }
    diff = int(now) - int(before)
    return {
        "value": diff,
        "pct": None
        if before == 0
        else str((decimal.Decimal(100 * diff) / abs(before)).quantize(_CENT)),
    }


def _definition(code: str) -> dict[str, Any] | None:
    k = dictionary.BY_CODE.get(code)
    if k is None:
        return None
    return {
        "label": k.label,
        "description": k.description,
        "calculation": k.calculation,
        "sources": list(k.sources),
    }


def _head(f: Figure) -> dict[str, Any]:
    return {
        "key": f.key,
        "kpi": f.kpi,
        "label": f.label,
        "words": f.words,
        "unit": f.unit,
        "flow": f.flow,
        "measure": f.measure,
        "dims": [d.key for d in f.dims],
        "definition": _definition(f.kpi),
    }


async def card(
    session: AsyncSession, f: Figure, include_test: bool, lo: dt.datetime, hi: dt.datetime
) -> dict[str, Any]:
    now = await value(session, f, include_test, lo, hi)
    before = await value(session, f, include_test, *_before(lo, hi)) if f.flow else None
    return {**_head(f), "value": now, "previous": before, "change": _change(f, now, before)}


async def breakdown(
    session: AsyncSession,
    staff: Staff,
    f: Figure,
    dim: str,
    include_test: bool,
    lo: dt.datetime,
    hi: dt.datetime,
    top: int = 0,
    where: str = "",
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The figure by one breakdown: each value with its figure (per currency for money), the
    largest first; with ``top``, the share of the top N of the whole (the group with no
    value, such as the platform's own listings among owners, is not one of them)."""
    d = _dim(f, dim)
    sql = f.sql(include_test)
    named = f"max(CAST(r.{d.label_col} AS text))" if d.label_col else "NULL"
    cur = "r.currency" if f.unit == "money" else "NULL"
    # months in their order (the last ones kept when there are too many); the rest largest first
    by_month = any(c.key == d.col and c.kind == "month" for c in f.columns)
    order = "1 DESC NULLS LAST, 3 DESC" if by_month else "4 DESC NULLS LAST, 1, 3"
    rows = (
        await session.execute(
            text(
                f"SELECT CAST(r.{d.col} AS text) AS v, {named} AS label, {cur} AS currency,"
                f" {_agg(f)} AS n FROM ({sql}) r WHERE TRUE{where} GROUP BY 1, 3"
                f" ORDER BY {order} LIMIT {GROUPS_MAX + 1}"
            ),
            _params(lo, hi, params),
        )
    ).all()
    total = await value(session, f, include_test, lo, hi, where, params)
    kept = rows[:GROUPS_MAX]
    if by_month:
        kept.reverse()  # oldest first
    out = []
    for v, name, currency, n in kept:
        shown = staff.show(name, PERSONAL) if d.person and name else name
        if f.unit == "money":
            amount: Any = _money_text(n)
        else:
            amount = _out(f, n)
        out.append({"value": v, "label": shown, "currency": currency, "figure": amount})
    shares = None
    if top:
        # the top N's share of the whole, per currency for money (never added across them)
        shares = []
        if f.unit == "money":
            for t in total:
                mine = [r for r in out if r["currency"] == t["currency"] and r["value"] is not None]
                whole = decimal.Decimal(t["value"])
                part = sum((decimal.Decimal(r["figure"]) for r in mine[:top]), decimal.Decimal(0))
                shares.append(
                    {
                        "currency": t["currency"],
                        "pct": None if whole == 0 else str((100 * part / whole).quantize(_CENT)),
                    }
                )
        else:
            named_rows = [r for r in out if r["value"] is not None]
            part = sum(int(r["figure"]) for r in named_rows[:top])
            shares.append(
                {
                    "currency": None,
                    "pct": None
                    if not total
                    else str((decimal.Decimal(100 * part) / total).quantize(_CENT)),
                }
            )
    return {
        "figure": f.key,
        "dim": d.key,
        "rows": out,
        "more": len(rows) > GROUPS_MAX,
        "total": total,
        "top": top or None,
        "top_share": shares,
    }


def screens(staff: Staff) -> dict[str, Any]:
    """The dashboard's screens, in order."""
    staff.require(AREA)
    return {
        "screens": [
            {"key": s.key, "code": s.code, "title": s.title}
            for s in SCREENS_LIST
            if not s.area or staff.can_view(s.area)
        ],
        "default_days": DEFAULT_DAYS,
    }


async def screen(
    session: AsyncSession,
    staff: Staff,
    key: str,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
    include_test: bool = False,
) -> dict[str, Any]:
    """One screen of the executive dashboard: its cards and its breakdowns, worked out live."""
    staff.require(AREA)
    s = SCREENS.get(key)
    if s is None:
        raise AppError("CC_NOT_FOUND", "No such screen.", status_code=404)
    if s.area:
        staff.require(s.area)
    lo, hi = _window(start, end)
    plo, phi = _before(lo, hi)
    cards = [
        await card(session, FIGURES[k], include_test, lo, hi)
        for k in s.cards
        if _sees(staff, FIGURES[k])
    ]
    tables = []
    for t in s.tables:
        if not _sees(staff, FIGURES[t.figure]):
            continue
        b = await breakdown(
            session, staff, FIGURES[t.figure], t.dim, include_test, lo, hi, top=t.top
        )
        code = t.kpi or FIGURES[t.figure].kpi
        tables.append(
            {
                "key": t.key,
                "title": t.title,
                **b,
                "unit": FIGURES[t.figure].unit,
                "kpi": code,
                "definition": _definition(code),
            }
        )
    return {
        "screen": s.key,
        "code": s.code,
        "title": s.title,
        "start": lo.date().isoformat(),
        "end": (hi - dt.timedelta(days=1)).date().isoformat(),
        "previous_start": plo.date().isoformat(),
        "previous_end": (phi - dt.timedelta(days=1)).date().isoformat(),
        "include_test": include_test,
        "at": dt.datetime.now(dt.UTC).isoformat(),
        "cards": cards,
        "tables": tables,
    }


def _cell(staff: Staff, c: Col, v: Any) -> Any:
    if v is None:
        return None
    if c.kind == "person":
        return staff.show(v, PERSONAL)
    if c.kind == "email":
        return staff.show(v, PERSONAL, "email")
    if c.kind == "money":
        return _exact(v)
    if c.kind == "hours":
        return _hours_text(v)
    if c.kind == "int":
        return int(v)
    if isinstance(v, dt.datetime | dt.date):
        return v.isoformat()
    return str(v)


async def _select(
    session: AsyncSession,
    staff: Staff,
    f: Figure,
    include_test: bool,
    lo: dt.datetime,
    hi: dt.datetime,
    where: str,
    params: dict[str, Any],
    limit: int | None = None,
    offset: int = 0,
) -> list[list[Any]]:
    sql = f.sql(include_test)
    cols = ", ".join(f"r.{c.key}" for c in f.columns)
    page = f" LIMIT {int(limit)} OFFSET {int(offset)}" if limit is not None else ""
    rows = (
        await session.execute(
            text(f"SELECT {cols} FROM ({sql}) r WHERE TRUE{where} ORDER BY {f.order}{page}"),
            _params(lo, hi, params),
        )
    ).all()
    return [[_cell(staff, c, v) for c, v in zip(f.columns, row, strict=True)] for row in rows]


async def records(
    session: AsyncSession,
    staff: Staff,
    key: str,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
    include_test: bool = False,
    dim: str | None = None,
    dim_value: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """The records a figure is made of (REQ-021, REQ-099): the same SQL, one page, with the
    figure worked out over the same records beside them."""
    staff.require(AREA)
    f = _figure(key)
    if f.area:
        staff.require(f.area)
    lo, hi = _window(start, end)
    where, params = _narrow(f, dim, dim_value)
    total = int(
        await session.scalar(
            text(f"SELECT count(*) FROM ({f.sql(include_test)}) r WHERE TRUE{where}"),
            _params(lo, hi, params),
        )
        or 0
    )
    rows = await _select(
        session,
        staff,
        f,
        include_test,
        lo,
        hi,
        where,
        params,
        limit=min(max(limit, 1), PAGE_MAX),
        offset=min(max(offset, 0), OFFSET_MAX),
    )
    return {
        **_head(f),
        "start": lo.date().isoformat(),
        "end": (hi - dt.timedelta(days=1)).date().isoformat(),
        "include_test": include_test,
        "dim": dim or None,
        "dim_value": dim_value if dim else None,
        "value": await value(session, f, include_test, lo, hi, where, params),
        "total": total,
        "at": dt.datetime.now(dt.UTC).isoformat(),
        "columns": [{"key": c.key, "label": c.label, "kind": c.kind} for c in f.columns],
        "rows": rows,
    }


def filters_words(
    f: Figure,
    lo: dt.datetime,
    hi: dt.datetime,
    include_test: bool,
    dim: str | None,
    dim_value: str | None,
) -> str:
    words = []
    if f.flow:
        words.append(f"period {lo.date()} to {(hi - dt.timedelta(days=1)).date()}")
    else:
        words.append("as it stands now")
    if dim:
        words.append(f"{dim} = {dim_value if dim_value not in (None, '-') else 'none'}")
    words.append("test data included" if include_test else "test data left out")
    return "; ".join(words)


async def export_csv(
    session: AsyncSession,
    staff: Staff,
    key: str,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
    include_test: bool = False,
    dim: str | None = None,
    dim_value: str | None = None,
    ip: str | None = None,
) -> tuple[bytes, str]:
    """The records of a figure as a file, with its definition and filters on top."""
    staff.require_export(AREA)
    f = _figure(key)
    if f.area:
        staff.require(f.area)
        staff.require_export(f.area)
    lo, hi = _window(start, end)
    where, params = _narrow(f, dim, dim_value)
    check_size(
        int(
            await session.scalar(
                text(f"SELECT count(*) FROM ({f.sql(include_test)}) r WHERE TRUE{where}"),
                _params(lo, hi, params),
            )
            or 0
        )
    )
    rows = await _select(session, staff, f, include_test, lo, hi, where, params)
    return await csv_download(
        session,
        staff,
        list_key="kpi_records",
        title=f"{f.label} ({f.kpi}): {f.words}",
        entity_type="cc_list",
        entity_id=f"kpi:{f.key}",
        filters_text=filters_words(f, lo, hi, include_test, dim, dim_value),
        header=[c.label for c in f.columns],
        rows=([("" if v is None else v) for v in r] for r in rows),
        ip=ip,
        file_stem=f"kpi-{f.key.replace('_', '-')}",
    )


# ------------------------------------------------------------- R-27: the executive summary
ALL = "all"
SUMMARY_HEADER: tuple[str, ...] = (
    "Screen",
    "Indicator code",
    "Indicator",
    "Measured",
    "Currency",
    "This period",
    "The period before",
    "Difference",
    "Difference (%)",
    "What it counts",
)
# the columns a country narrows by: the property's country, and where the person lives (an
# investor's, or a referred client's, country of residence)
_BY_PROPERTY = ("property_country",)
_BY_RESIDENCE = ("investor_country", "country")
# the Control Center pages of the figures the dashboard shows on no screen of its own
_PAGE = {"investors": "Investors", "stats": "Statistics", "properties": "Properties"}
_OVER = "over the period"
_NOW = "as it stands now"


def _summary_figures() -> list[tuple[str, Figure]]:
    """Every figure once, under the first dashboard screen that shows it (as a card or in a
    table), then the figures shown on other pages of the Control Center."""
    seen: set[str] = set()
    out: list[tuple[str, Figure]] = []
    for s in SCREENS_LIST:
        for k in (*s.cards, *(t.figure for t in s.tables)):
            if k not in seen:
                seen.add(k)
                out.append((s.title, FIGURES[k]))
    for f in FIGURES_LIST:
        if f.key not in seen:
            seen.add(f.key)
            kpi = dictionary.BY_CODE.get(f.kpi)
            out.append((_PAGE.get(kpi.screen if kpi else "", "Other figures"), f))
    return out


def _country_code(value: str | None, message: str) -> str | None:
    """A country filter: a two-letter code, or none for every country."""
    v = (value or ALL).strip()
    if v.lower() == ALL:
        return None
    if v.upper() not in ISO_ALPHA2:
        raise AppError("CC_BAD_FILTER", message, status_code=422)
    return v.upper()


def _narrowed(
    f: Figure, property_country: str | None, residence: str | None
) -> tuple[str, dict[str, Any]] | None:
    """The condition narrowing ``f`` to the chosen countries; None when its records have no
    such column (then it is left out, never shown for every country under a country)."""
    keys = {c.key for c in f.columns}
    where, params = "", {}
    for code, cols, name in (
        (property_country, _BY_PROPERTY, "summary_pc"),
        (residence, _BY_RESIDENCE, "summary_rc"),
    ):
        if code is None:
            continue
        col = next((c for c in cols if c in keys), None)
        if col is None:
            return None
        where += f" AND CAST(r.{col} AS text) = :{name}"
        params[name] = code
    return where, params


def _blank(v: Any) -> Any:
    return "" if v is None else v


def _lines(f: Figure, now: Any, before: Any) -> list[tuple[Any, ...]]:
    """(currency, this period, the period before, change, change %): one line per currency for
    money, never added across them; a figure of what stands now has no comparison."""
    change = _change(f, now, before)
    if f.unit != "money":
        d = change or {}
        return [("", _blank(now), _blank(before), _blank(d.get("value")), _blank(d.get("pct")))]
    is_ = {x["currency"]: x["value"] for x in now or []}
    was = {x["currency"]: x["value"] for x in before or []}
    moved = {x["currency"]: x for x in change or []}
    if not (is_ or was):
        # nothing in either period: zero, in the platform's one currency (Q-06)
        return [(CURRENCY, "0.00", "0.00" if f.flow else "", "0.00" if f.flow else "", "")]
    out: list[tuple[Any, ...]] = []
    for c in sorted(set(is_) | set(was)):
        d = moved.get(c)
        out.append(
            (
                c,
                is_.get(c, "0.00"),
                was.get(c, "0.00") if f.flow else "",
                d["value"] if d else "",
                _blank(d["pct"]) if d else "",
            )
        )
    return out


def _words(code: str, fallback: str = "") -> tuple[str, str]:
    kpi = dictionary.BY_CODE.get(code)
    return (kpi.label, kpi.description) if kpi else (fallback, "")


async def _by_build(
    session: AsyncSession,
    f: Figure,
    include_test: bool,
    lo: dt.datetime,
    hi: dt.datetime,
    where: str,
    params: dict[str, Any],
    page: str,
) -> list[list[Any]]:
    """K-06: the same listings counted by how far the building is, each state once."""
    got = {
        state: n
        for state, n in (
            await session.execute(
                text(
                    f"SELECT CAST(r.build AS text), {_agg(f)} FROM ({f.sql(include_test)}) r"
                    f" WHERE TRUE{where} GROUP BY 1"
                ),
                _params(lo, hi, params),
            )
        ).all()
    }
    label, words = _words("K-06", "Properties by construction state")
    states: list[str | None] = [*CONSTRUCTION_LABEL]
    states += sorted(s for s in got if s is not None and s not in CONSTRUCTION_LABEL)
    if None in got:
        states.append(None)
    return [
        [
            page,
            "K-06",
            f"{label}: {CONSTRUCTION_LABEL.get(s, s) if s else 'Not recorded'}",
            _NOW,
            "",
            int(got.get(s) or 0),
            "",
            "",
            "",
            words,
        ]
        for s in states
    ]


async def _top_shares(
    session: AsyncSession,
    staff: Staff,
    include_test: bool,
    lo: dt.datetime,
    hi: dt.datetime,
    pc: str | None,
    rc: str | None,
    left_out: list[str],
) -> list[list[Any]]:
    """K-22: the top five's share of the whole, for each top-five table of the dashboard, as
    its screen works it out (the group with no value is not one of the five); for sales, beside
    the period before, the change in percentage points."""
    plo, phi = _before(lo, hi)
    _, words = _words("K-22")
    out: list[list[Any]] = []
    for s in SCREENS_LIST:
        for t in s.tables:
            if not t.top:
                continue
            f = FIGURES[t.figure]
            label = f"{t.title} (their share of the whole, %)"
            narrowed = _narrowed(f, pc, rc)
            if narrowed is None:
                left_out.append(f"{label} ({t.kpi or f.kpi})")
                continue
            where, params = narrowed
            now = (
                await breakdown(
                    session, staff, f, t.dim, include_test, lo, hi, t.top, where, params
                )
            )["top_share"]
            was: dict[Any, Any] = {}
            if f.flow:
                before = await breakdown(
                    session, staff, f, t.dim, include_test, plo, phi, t.top, where, params
                )
                was = {x["currency"]: x["pct"] for x in before["top_share"]}
            for x in now or [{"currency": None, "pct": None}]:
                b = was.get(x["currency"])
                change = (
                    str((decimal.Decimal(x["pct"]) - decimal.Decimal(b)).quantize(_CENT))
                    if x["pct"] is not None and b is not None
                    else ""
                )
                out.append(
                    [
                        s.title,
                        t.kpi or f.kpi,
                        label,
                        _OVER if f.flow else _NOW,
                        x["currency"] or "",
                        _blank(x["pct"]),
                        _blank(b) if f.flow else "",
                        change,
                        "",
                        words,
                    ]
                )
    return out


async def summary(
    session: AsyncSession,
    staff: Staff,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
    include_test: bool = False,
    property_country: str | None = None,
    investor_country: str | None = None,
) -> tuple[list[list[Any]], str]:
    """R-27: every indicator for the period beside the period before, each worked out over the
    same records as its card. With a country, each figure whose records carry it is narrowed
    to it; one that cannot be is left out and named in the filters, never shown for every
    country."""
    staff.require(AREA)
    pc = _country_code(property_country, "Choose the country of the property from the list.")
    rc = _country_code(investor_country, "Choose the country of residence from the list.")
    lo, hi = _window(start, end)
    plo, phi = _before(lo, hi)
    rows: list[list[Any]] = []
    left_out: list[str] = []
    for page, f in _summary_figures():
        if not _sees(staff, f):
            continue
        narrowed = _narrowed(f, pc, rc)
        if narrowed is None:
            left_out.append(f"{f.label} ({f.kpi})")
            if f.key == "listings":
                left_out.append(f"{_words('K-06', 'Properties by construction state')[0]} (K-06)")
        else:
            where, params = narrowed
            now = await value(session, f, include_test, lo, hi, where, params)
            before = (
                await value(session, f, include_test, plo, phi, where, params) if f.flow else None
            )
            for currency, *figures in _lines(f, now, before):
                rows.append(
                    [page, f.kpi, f.label, _OVER if f.flow else _NOW, currency, *figures, f.words]
                )
            if f.key == "listings":
                rows += await _by_build(session, f, include_test, lo, hi, where, params, page)
        if f.key == "holdings":  # the concentration screen: K-22's shares beside it
            rows += await _top_shares(session, staff, include_test, lo, hi, pc, rc, left_out)
    words = [
        f"period {lo.date()} to {(hi - dt.timedelta(days=1)).date()},"
        f" compared with {plo.date()} to {(phi - dt.timedelta(days=1)).date()}",
        "a figure of what stands now is as at the moment the file was made",
        f"country of the property: {pc or 'every country'}",
        f"investor's country of residence: {rc or 'every country'}",
        "test data included" if include_test else "test data left out",
    ]
    if left_out:
        words.append("left out, as they cannot be narrowed by country: " + ", ".join(left_out))
    return rows, "; ".join(words)


async def summary_csv(
    session: AsyncSession,
    staff: Staff,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
    include_test: bool = False,
    property_country: str | None = None,
    investor_country: str | None = None,
    ip: str | None = None,
) -> tuple[bytes, str]:
    """R-27 as a file: CSV here; Excel and PDF through the downloads, like every report."""
    staff.require_export(AREA)
    rows, words = await summary(
        session,
        staff,
        start=start,
        end=end,
        include_test=include_test,
        property_country=property_country,
        investor_country=investor_country,
    )
    return await csv_download(
        session,
        staff,
        list_key="executive_summary",
        title="Executive summary (R-27): every indicator of the period beside the period before",
        entity_type="cc_list",
        entity_id="R-27",
        filters_text=words,
        header=list(SUMMARY_HEADER),
        rows=rows,
        ip=ip,
        file_stem="executive-summary",
    )
