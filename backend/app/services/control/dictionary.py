"""S-50 (P5-6; REQ-099, REQ-107, REQ-109, AC-21): the data and indicator dictionary.

Built at request time from the registries the screens themselves use, so it cannot say one
thing while a screen does another:

* indicators (K-01 … K-30): what each means, how it is worked out, what it is read from, the
  area it belongs to and the screen that shows it. The indicators already on a screen take
  their meaning from that screen's own code (``investors.SEGMENTS``, ``properties.SEGMENTS``);
  one that is not built yet, or waits on data the platform does not hold, is "not available",
  never 0;
* reports: every report of the library (``reports.REPORTS``) with each column's meaning and
  source (``field_words.COLUMNS``);
* statistics: the categories of S-45 (``stats.CATEGORIES``), what each counts and from where;
* terms: the words every figure is read with, "not available" among them.

The party responsible for a figure is the staff roles that act in its area, the platform
administrator among them (read live from the roles, so it follows any change to them).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.staff import StaffRole, StaffRoleArea
from app.services.control import field_words, investors, properties, reports, stats
from app.services.control.access import Staff

NOT_AVAILABLE = "Not available"


@dataclass(frozen=True)
class Kpi:
    code: str
    label: str
    description: str  # what it means
    calculation: str  # how it is worked out
    sources: tuple[str, ...]  # table.column it is read from
    area: str
    screen: str = ""  # the Control Center page that shows it
    waits: str = ""  # why it is not available yet


@dataclass(frozen=True)
class Term:
    label: str
    description: str


def _seg(segments: dict[str, tuple[str, str, str]], key: str) -> str:
    return segments[key][2]


KPIS: tuple[Kpi, ...] = (
    Kpi(
        "K-01",
        label="Registered investors",
        description=_seg(investors.SEGMENTS, "registered"),
        calculation="Count of distinct open accounts holding the investor role, less staff.",
        sources=("user_roles.role", "users.closed_at", "users.is_test", "staff_members.user_id"),
        area="parties",
        screen="investors",
    ),
    Kpi(
        "K-02",
        label="Verified investors",
        description=_seg(investors.SEGMENTS, "verified"),
        calculation="Of the registered investors, those whose identity check is verified.",
        sources=("kyc_verifications.status",),
        area="parties",
        screen="investors",
    ),
    Kpi(
        "K-03",
        label="Investors who bought",
        description=_seg(investors.SEGMENTS, "bought"),
        calculation="Distinct investors with a counted purchase, a plan they started (whoever holds it now) or a reinvestment line.",  # noqa: E501
        sources=(
            "investments.status",
            "installment_plans.status",
            "installment_plans.parent_plan_id",
            "installment_plans.first_investor_id",
            "ownership_ledger.reason",
        ),
        area="parties",
        screen="investors",
    ),
    Kpi(
        "K-04",
        label="Investors holding units",
        description=_seg(investors.SEGMENTS, "holding"),
        calculation="Distinct investors whose ledger lines add up to more than zero units of a property.",  # noqa: E501
        sources=("ownership_ledger.units",),
        area="parties",
        screen="investors",
    ),
    Kpi(
        "K-05",
        label="Properties by listing state",
        description="Listings counted by their state: draft, under review, active, funded, closed.",  # noqa: E501
        calculation="Count of listings by their state. An owner's listing counts once it is approved and not declined, so draft and under review hold the platform's own listings.",  # noqa: E501
        sources=("properties.status",),
        area="properties",
        screen="properties",
    ),
    Kpi(
        "K-06",
        label="Properties by construction state",
        description="Listings counted by how far the building is: planned, under construction, completed, ready.",  # noqa: E501
        calculation="Count of listings by their construction state, an owner's listing once it is approved.",  # noqa: E501
        sources=("properties.construction_status",),
        area="properties",
        screen="properties",
    ),
    Kpi(
        "K-07",
        label="Contracted properties",
        description=_seg(properties.SEGMENTS, "contracted"),
        calculation="Published, funded or closed listings with the SPV document on file.",
        sources=("properties.status", "documents.type"),
        area="properties",
        screen="properties",
    ),
    Kpi(
        "K-08",
        label="Open for purchase and sales complete",
        description=_seg(properties.SEGMENTS, "open"),
        calculation="Active listings with units left; funded listings are sales complete.",
        sources=("properties.status", "properties.available_units"),
        area="properties",
        screen="properties",
    ),
    Kpi(
        "K-09",
        label="Registered parties",
        description="Brokers, property owners, liquidity providers and developers on the platform, each counted once.",  # noqa: E501
        calculation="Distinct people per party: a broker has the role or a code, a referral, a lead or a commission; an owner has the role or created a listing; a provider has the role or a position; developers are the saved developers.",  # noqa: E501
        sources=(
            "user_roles.role",
            "broker_codes",
            "broker_referrals",
            "broker_leads",
            "broker_commissions",
            "properties.owner_id",
            "lp_positions",
            "saved_developers",
        ),
        area="parties",
        screen="stats",
    ),
    Kpi(
        "K-10",
        label="Parties active in the period",
        description="Parties who did something of their role in the period: a referral, a sale, a position.",  # noqa: E501
        calculation="Distinct parties with an activity of their role between the period's two dates.",  # noqa: E501
        sources=(
            "broker_referrals",
            "broker_commissions",
            "investments",
            "installment_plans",
            "properties.owner_id",
            "lp_positions",
        ),
        area="parties",
        screen="stats",
    ),
    Kpi(
        "K-11",
        label="Value offered",
        description="The total value of the published listings, per currency, never added across currencies.",  # noqa: E501
        calculation="Sum of the total value of published listings, by currency.",
        sources=("properties.total_value", "properties.currency"),
        area="properties",
        screen="properties",
    ),
    Kpi(
        "K-12",
        label="Primary sales",
        description="What was sold from the listings: purchases that went through and installment plans started, each one sale made by the person who started it.",  # noqa: E501
        calculation="Sum of the purchases that went through, dated when they went through, plus units times unit price of the plans started, dated when their down payment was paid, at full price (a Pronova discount is the platform's promotion); a part taken out of a plan is counted with that plan, as one sale.",  # noqa: E501
        sources=(
            "investments.amount",
            "investments.status",
            "investments.confirmed_at",
            "installment_plans.units_total",
            "installment_plans.unit_price",
            "installment_plans.status",
            "installment_plans.parent_plan_id",
            "installment_plans.first_investor_id",
            "installment_payments.paid_at",
        ),
        area="finance",
        screen="dashboard/sales",
    ),
    Kpi(
        "K-13",
        label="Money collected",
        description="Money collected for the listings in the period: purchases that went through, however they were paid (wallet, card, crypto, Pronova, Nova Sukuk), and installments paid.",  # noqa: E501
        calculation="Sum of the purchases that went through in the period, dated when they went through, plus the principal of the installments paid in the period, in full, fees apart (a Pronova discount is the platform's promotion).",  # noqa: E501
        sources=(
            "investments.amount",
            "investments.confirmed_at",
            "investments.confirmed_via",
            "installment_payments.base_amount",
            "installment_payments.paid_at",
        ),
        area="finance",
        screen="dashboard/sales",
    ),
    Kpi(
        "K-14",
        label="Installments due",
        description="Installments of running plans not yet paid.",
        calculation="Sum of the amounts, fees included, of the unpaid installments of running plans.",  # noqa: E501
        sources=("installment_payments.total_amount", "installment_payments.status"),
        area="finance",
        screen="dashboard/installments",
    ),
    Kpi(
        "K-15",
        label="Installments overdue",
        description="Installments past their due date and not paid, with the investors who owe them.",  # noqa: E501
        calculation="Sum and count of the unpaid installments of running plans past their due date, and the different investors who owe them.",  # noqa: E501
        sources=("installment_payments.status", "installment_payments.due_date"),
        area="after_sales",
        screen="dashboard/installments",
    ),
    Kpi(
        "K-16",
        label="Secondary trading",
        description="Trades between investors on the secondary market.",
        calculation="Count and units of the trades, and distinct sellers and buyers; their value at the trade price, the parts of installment plans apart (what their buyers paid in cash).",  # noqa: E501
        sources=(
            "secondary_trades.seller_id",
            "secondary_trades.buyer_id",
            "secondary_trades.units",
            "secondary_trades.gross",
        ),  # noqa: E501
        area="after_sales",
        screen="secondary",
    ),
    Kpi(
        "K-17",
        label="Time for an offer to sell",
        description="How long an offer on the secondary market waits before it is bought.",
        calculation="Average, in hours, of the trade time less the time its offer was listed, over the period's trades.",  # noqa: E501
        sources=("secondary_trades.created_at", "secondary_listings.created_at"),
        area="after_sales",
        screen="secondary",
    ),
    Kpi(
        "K-18",
        label="Liquidity market",
        description="Requests to sell to the liquidity providers: received, filled and waiting.",
        calculation="Counts, units, value and fees of the requests and positions, and active providers.",  # noqa: E501
        sources=("lp_exit_requests.status", "lp_positions.units", "lp_positions.lp_user_id"),
        area="after_sales",
        screen="secondary",
    ),
    Kpi(
        "K-19",
        label="Platform revenue",
        description="The fees the platform earned, less the parts given away, by kind.",
        calculation="Sum of the platform revenue entries in the period that are fees earned or parts given away; promotions and entries of no known kind are shown apart.",  # noqa: E501
        sources=("platform_revenue_entries",),
        area="finance",
        screen="money",
    ),
    Kpi(
        "K-20",
        label="Client money",
        description="What the members hold on the platform now, including what is held for withdrawals.",  # noqa: E501
        calculation="Sum of the wallets' balances and held balances.",
        sources=("wallets.balance", "wallets.pending_balance"),
        area="finance",
        screen="money",
    ),
    Kpi(
        "K-21",
        label="Investor funnel",
        description="How many investors reach each step: sign-up, verified, deposit, first purchase, another purchase.",  # noqa: E501
        calculation="Of the investors who signed up in the period: how many are verified, have put money in (a deposit or a purchase), bought, and bought again; each step counts those who reached the ones before it.",  # noqa: E501
        sources=(
            "users.created_at",
            "kyc_verifications.status",
            "transactions.type",
            "investments.status",
            "installment_plans.first_investor_id",
            "ownership_ledger.reason",
        ),
        area="parties",
        screen="dashboard/funnel",
    ),
    Kpi(
        "K-22",
        label="Concentration of sales and holdings",
        description="The share of the top five properties, developers and owners in sales and in holdings.",  # noqa: E501
        calculation="The top five's sum divided by the total, for sales and for units held.",
        sources=(
            "investments",
            "installment_plans",
            "ownership_ledger.units",
            "properties.developer_id",
            "properties.owner_id",
        ),
        area="properties",
        screen="dashboard/concentration",
    ),
    Kpi(
        "K-23",
        label="Referral channels",
        description="Sign-ups, buyers and value brought by each sign-up source and each broker.",
        calculation="Per source and per broker: registered, bought, and the value bought.",
        sources=("users.signup_source", "broker_referrals"),
        area="parties",
        screen="dashboard/concentration",
    ),
    Kpi(
        "K-24",
        label="Liquidity available",
        description="The liquidity providers' balances and the money clients can use now.",
        calculation="The liquidity providers' wallet balances, and the other members' wallet balances (what is held for withdrawals left out).",  # noqa: E501
        sources=("wallets.balance", "wallets.pending_balance", "user_roles.role"),
        area="finance",
        screen="dashboard/liquidity",
    ),
    Kpi(
        "K-25",
        label="Settlement time",
        description="How long withdrawals, transfers, liquidity requests and card or crypto payments take to finish.",  # noqa: E501
        calculation="Average hours from the request to its completion, for each kind; a transfer counts from the day its sender chose, when later.",  # noqa: E501
        sources=(
            "withdrawals.completed_at",
            "transfers.delivered_at",
            "transfers.deliver_on",
            "lp_exit_requests.filled_at",
            "payments.created_at",
            "investments.confirmed_at",
            "transactions.created_at",
        ),
        area="finance",
        screen="dashboard/concentration",
    ),
    Kpi(
        "K-26",
        label="Transactions per party",
        description="How many transactions each party has, apart from how many parties there are.",
        calculation="The completed wallet entries of the period, the different members who made them, and the one divided by the other.",  # noqa: E501
        sources=("transactions",),
        area="parties",
        screen="dashboard/concentration",
    ),
    Kpi(
        "K-27",
        label="Commissions by state",
        description="Broker commissions, added up by their state.",
        calculation="Sum of the commissions by state.",
        sources=("broker_commissions.status", "broker_commissions.commission_amount"),
        area="parties",
        screen="brokers",
    ),
    Kpi(
        "K-28",
        label="Certificates",
        description="Certificates issued by state, and holdings with no valid certificate.",
        calculation="Count of certificates by state; holdings above zero without a valid certificate.",  # noqa: E501
        sources=("investment_certificates.status", "ownership_ledger.units"),
        area="after_sales",
        screen="certificates",
    ),
    Kpi(
        "K-29",
        label="Open exceptions",
        description="Cases the platform opened for a person to look at, by kind and state.",
        calculation="Count of the operations cases by type (the check that opened them) and state, with each case's age.",  # noqa: E501
        sources=("support_tickets.context", "support_tickets.status", "support_tickets.created_at"),
        area="support",
        screen="exceptions",
    ),
    Kpi(
        "K-30",
        label="Identity documents",
        description="Identity documents missing or expired.",
        calculation="Counts of the identity documents by their state.",
        sources=("kyc_verifications.status",),
        area="compliance",
        waits="The documents stay at Sumsub by the client's decision: the platform holds only the verification state.",  # noqa: E501
    ),
    # the records sections (client letter 2026-12-15)
    Kpi(
        "K-31",
        label="Expenses due",
        description="Approved expenses (approved, partly paid or paid) dated in the period.",
        calculation="Sum of each expense's total in USD at the rate kept on it; one without a rate is listed as incomplete, not added.",  # noqa: E501
        sources=("expenses.status", "expenses.expense_date", "expenses.total_usd"),
        area="costs",
        screen="dashboard/costs",
    ),
    Kpi(
        "K-32",
        label="Expenses paid",
        description="Payments made on expenses in the period.",
        calculation="Sum of the payments times the expense's rate to USD.",
        sources=("expense_payments.paid_on", "expense_payments.amount", "expenses.fx_rate"),
        area="costs",
        screen="dashboard/costs",
    ),
    Kpi(
        "K-33",
        label="Expenses still to pay",
        description="What is left to pay on the approved expenses, as it stands now.",
        calculation="Sum of each approved expense's total less its payments, times its rate to USD.",  # noqa: E501
        sources=("expenses.total", "expense_payments.amount", "expenses.fx_rate"),
        area="costs",
        screen="dashboard/costs",
    ),
    Kpi(
        "K-34",
        label="Service providers' costs",
        description="Fees the service providers charged in the period, less refunds and reversals.",  # noqa: E501
        calculation="Sum of the fees in USD (a refund or a reversal counted negative); voided fees left out.",  # noqa: E501
        sources=("provider_fees.fee_date", "provider_fees.kind", "provider_fees.total_usd"),
        area="costs",
        screen="dashboard/costs",
    ),
    Kpi(
        "K-35",
        label="Renewals due or overdue",
        description="Open renewals of the technical assets due within 90 days, and the overdue ones.",  # noqa: E501
        calculation="Count of the open renewals due on or before 90 days from today.",
        sources=("tech_renewals.status", "tech_renewals.due_date", "tech_assets.status"),
        area="tech",
        screen="dashboard/costs",
    ),
    Kpi(
        "K-36",
        label="Technical commitments a year",
        description="What the active assets paid by the month, quarter or year cost in a year.",
        calculation="Each asset's cost times its payments a year (12, 4 or 1), times the latest rate to USD.",  # noqa: E501
        sources=("tech_assets.cost", "tech_assets.billing_cycle", "fx_rates.rate_to_usd"),
        area="tech",
        screen="dashboard/costs",
    ),
    Kpi(
        "K-37",
        label="Operating result",
        description="Platform revenue less the approved expenses and the providers' fees the platform bore, in the period.",  # noqa: E501
        calculation="K-19 less K-31 less the fees borne by the platform that are not in an expense, in USD, accrual basis; promotions are not in it.",  # noqa: E501
        sources=(
            "platform_revenue_entries.amount",
            "expenses.total_usd",
            "provider_fees.total_usd",
        ),  # noqa: E501
        area="costs",
        screen="dashboard/costs",
    ),
)
BY_CODE = {k.code: k for k in KPIS}

TERMS: tuple[Term, ...] = (
    Term(
        label="Not available",
        description='The data is not in the source. It is never shown as zero. On a screen it says so; in a file the cell is empty, and where a column also leaves a cell empty for "no", its meaning in this dictionary says so.',  # noqa: E501
    ),
    Term(
        label="Open account",
        description="An account that is not closed.",
    ),
    Term(
        label="Investor",
        description="An account with the investor role that is not staff. It is a role, not an activity.",  # noqa: E501
    ),
    Term(
        label="Test record",
        description="A test account or a sample listing. Left out of every figure unless test data is asked for.",  # noqa: E501
    ),
    Term(
        label="Completed purchase",
        description="A purchase whose state is confirmed.",
    ),
    Term(
        label="Withdrawal paid",
        description="A withdrawal whose state is completed, dated by when it was completed.",
    ),
    Term(
        label="Open ticket",
        description="A ticket that is neither resolved nor closed.",
    ),
    Term(
        label="Period",
        description="From the first day to the last day, both included, in UTC.",
    ),
    Term(
        label="Amounts",
        description="In US dollars unless a currency is shown beside them.",
    ),
    Term(
        label="Units held",
        description="The sum of a person's lines in the ownership ledger for a property; a holding on any date is the sum of the lines before it.",  # noqa: E501
    ),
)

_FROM = re.compile(r"\b(?:FROM|JOIN)\s+([a-z_]+)", re.I)


def _tables(sql: str) -> list[str]:
    return sorted({t for t in _FROM.findall(sql) if t.lower() not in ("select", "lateral")})


async def _owners(session: AsyncSession) -> dict[str, list[dict[str, str]]]:
    """Per area, the staff roles that act in it (and so answer for its figures)."""
    found = await session.execute(
        select(StaffRoleArea.area, StaffRole.key, StaffRole.name, StaffRole.name_ar)
        .join(StaffRole, StaffRole.key == StaffRoleArea.role_key)
        .where(StaffRoleArea.access == "act")
        .order_by(StaffRole.sort, StaffRole.key)
    )
    out: dict[str, list[dict[str, str]]] = {}
    for area, key, name, name_ar in found.all():
        out.setdefault(area, []).append({"key": key, "name": name, "name_ar": name_ar})
    return out


def _kpi(k: Kpi) -> dict[str, Any]:
    return {
        "code": k.code,
        "label": k.label,
        "description": k.description,
        "calculation": k.calculation,
        "sources": list(k.sources),
        "area": k.area,
        "screen": k.screen,
        "available": bool(k.screen) and not k.waits,
        "waits": k.waits or None,
    }


def _report(r: reports.Report) -> dict[str, Any]:
    words = field_words.COLUMNS.get(r.code, {})
    headers: list[str] = list(r.columns)
    for cols in r.columns_by.values():
        headers += [c for c in cols if c not in headers]
    return {
        "code": r.code,
        "title": r.title,
        "group": r.group,
        "areas": list(r.areas),
        "screen": r.screen,
        "formats": list(r.formats),
        "personal": r.personal,
        "available": not r.waits,
        "waits": r.waits or None,
        "columns": [
            {
                "name": h,
                "meaning": words[h].meaning if h in words else None,
                "source": words[h].source if h in words else None,
            }
            for h in headers
        ],
    }


def _category(c: stats.Category) -> dict[str, Any]:
    return {
        "key": c.key,
        "title": c.title,
        "group": c.group,
        "area": c.area,
        "words": c.words,
        "active_words": c.active_words or None,
        "sources": _tables(" ".join(("FROM " + c.source, *c.where, c.active or ""))),
        "screen": c.screen,
    }


async def page(session: AsyncSession, staff: Staff) -> dict[str, Any]:
    """The whole dictionary. It holds definitions only, never data, so every member of staff
    reads it."""
    return {
        "kpis": [_kpi(k) for k in KPIS],
        "reports": [_report(r) for r in reports.REPORTS],
        "categories": [_category(c) for c in stats.CATEGORIES],
        "terms": [{"label": t.label, "description": t.description} for t in TERMS],
        "owners": await _owners(session),
        "not_available": NOT_AVAILABLE,
    }


__all__ = ["BY_CODE", "KPIS", "NOT_AVAILABLE", "TERMS", "page"]
