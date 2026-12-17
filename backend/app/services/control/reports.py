"""S-46: the library of ready reports (REQ-100, REQ-103 … REQ-105).

Each report of 03's library that the Control Center already lists is registered here once: its
download (the list's own route, so the rights, the masking, the test-data rule and the audit
are the list's), the filters the library offers, the formats, and the columns to choose from.
A report is taken through the background jobs (``export_jobs``), which give the three choices
of REQ-103: the whole report, the results of its filters, or chosen records and columns; and
Excel and PDF beside CSV (REQ-104). The investor statements (R-02 … R-05) are the investor's
own documents and are downloaded as they are, from their own route.

The columns are the lists' own header (a test runs every report and compares). A report that
waits on something is listed with the reason, never hidden.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.core.countries import ISO_ALPHA2
from app.core.errors import AppError
from app.services.control import (
    after_sales,
    history,
    investor_statements,
    markets,
    rec_assets,
    rec_expenses,
    rec_fees,
    rec_report,
    rec_rights,
)
from app.services.control.access import PERSONAL, Staff

PREFIX = "/api/v1/cc"


@dataclass(frozen=True)
class Param:
    name: str
    kind: str  # "period" (start / end), "test", "choice", "id", "month" (YYYY-MM)
    label: str = ""
    choices: tuple[str, ...] = ()
    default: str = ""
    required: bool = False  # always sent (an investor's statement covers a chosen period)


@dataclass(frozen=True)
class Report:
    code: str
    title: str
    group: str
    areas: tuple[str, ...]  # downloadable by a role that downloads from one of these
    path: str = ""  # under PREFIX; "{id}" is the record a scoped report is about
    scope: str = ""  # "investor", "property", "broker", "provider": the record it is about
    params: tuple[Param, ...] = ()
    formats: tuple[str, ...] = ("csv", "xlsx")
    columns: tuple[str, ...] = ()
    columns_by: dict[str, tuple[str, ...]] = field(default_factory=dict)  # per choice value
    screen: str = ""  # the Control Center page that lists it, with every filter
    statement: str = ""  # an investor statement's kind (downloaded from its own route)
    waits: str = ""  # why it is not available yet
    views: tuple[str, ...] = ()  # areas its route also opens (each must be open to the role)
    personal: bool = False  # it names the person: only for a role that sees personal data


PERIOD = Param("period", "period")
# a country filter (R-27): every country, or one two-letter code
COUNTRIES: tuple[str, ...] = ("all", *sorted(ISO_ALPHA2))
STATEMENT_PERIOD = Param("period", "period", required=True)
TEST = Param("include_test", "test")
_TABLE = ("csv", "xlsx")
_ALL = ("csv", "xlsx", "pdf")

REPORTS: tuple[Report, ...] = (
    Report(
        "R-01",
        "Investors",
        "Parties",
        ("parties",),
        "/investors/export.csv",
        params=(TEST,),
        columns=(
            "Account id",
            "Name",
            "Email",
            "Phone",
            "Country of residence",
            "Identity check",
            "Signed up through",
            "Broker",
            "Joined (UTC)",
            "Closed",
            "Test",
            "Bought",
            "Holding",
        ),
        screen="investors",
    ),  # fmt: skip
    *(
        Report(
            code,
            title,
            "Parties",
            ("parties",),
            scope="investor",
            formats=investor_statements.FORMATS[kind],
            statement=kind,
            views=("parties", "finance") if kind in investor_statements._FINANCE else ("parties",),
            personal=True,
            params=(STATEMENT_PERIOD,),
            screen="investors",
        )
        for code, title, kind in (
            ("R-02", "An investor's investments (units statement)", "units"),
            ("R-04", "A wallet statement", "wallet"),
        )
    ),
    Report(
        "R-03",
        "An investor's installments",
        "Parties",
        ("after_sales",),
        # every plan of the investor (the schedule of one plan is in the investor's file)
        "/after-sales/export.csv?kind=installments&party={id}",
        scope="investor",
        params=(PERIOD, TEST),
        formats=_ALL,
        columns=tuple(after_sales.header_of("installments")),
        screen="after-sales",
    ),
    Report(
        "R-05",
        "An investor's withdrawals",
        "Parties",
        ("parties",),
        "/investors/{id}/withdrawals.csv",
        views=("parties", "finance"),
        personal=True,
        scope="investor",
        params=(STATEMENT_PERIOD,),
        formats=_ALL,
        columns=(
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
        ),
        screen="investors",
    ),  # fmt: skip
    Report(
        "R-06",
        "Properties",
        "Properties",
        ("properties",),
        "/properties/export.csv",
        params=(TEST,),
        columns=(
            "Property id",
            "Title",
            "Location",
            "Country",
            "Listing state",
            "Construction state",
            "Currency",
            "Total value",
            "Approved value",
            "Unit price",
            "Units",
            "Units still for sale",
            "Units sold",
            "Investors",
            "Developer",
            "Project",
            "SPV document",
            "Test listing",
        ),
        screen="properties",
    ),  # fmt: skip
    Report(
        "R-07",
        "A property's buyers",
        "Properties",
        ("properties",),
        "/properties/{id}/buyers/export.csv",
        scope="property",
        columns=(
            "Kind",
            "Record id",
            "Buyer id",
            "Buyer",
            "Units",
            "Amount",
            "Paid by",
            "State",
            "Date (UTC)",
        ),
        params=(TEST,),
        screen="properties",
    ),  # fmt: skip
    Report(
        "R-08",
        "A property's prices and valuations",
        "Properties",
        ("properties",),
        "/properties/{id}/prices/export.csv",
        scope="property",
        columns=("Before", "After", "In effect from (UTC)", "Reason", "Set by", "Set at (UTC)"),
        screen="properties",
    ),  # fmt: skip
    Report(
        "R-09",
        "A property's rental returns and distributions",
        "Properties",
        ("properties",),
        "/properties/{id}/returns/export.csv",
        scope="property",
        columns=(
            "Distribution id",
            "Kind",
            "Period start",
            "Period end",
            "Collected",
            "Paid to holders",
            "Management fee",
            "Left over",
            "Holders paid",
            "State",
        ),
        screen="properties",
    ),  # fmt: skip
    Report(
        "R-10",
        "Developer and owner sales",
        "Properties",
        ("properties",),
        "/listers/sales/export.csv",
        params=(PERIOD,),
        columns=(
            "Developer",
            "Owner",
            "Owner email",
            "Project",
            "Listing",
            "Listing state",
            "Currency",
            "Units offered",
            "Units sold in the period",
            "Units for sale",
            "Investors in the period",
            "Sales in the period",
            "Collected in the period",
        ),
        screen="properties",
    ),  # fmt: skip
    Report(
        "R-11",
        "A broker's statement",
        "Parties",
        ("parties", "finance"),
        "/brokers/{id}/statement.csv",
        views=("parties",),
        scope="broker",
        params=(PERIOD, TEST),
        formats=_ALL,
        columns=(
            "Section",
            "Record id",
            "Date (UTC)",
            "Party",
            "Property",
            "Kind",
            "State",
            "Basis (USD)",
            "Rate %",
            "Amount (USD)",
            "Paid / done (UTC)",
            "Wallet entry / account",
            "Bank reference",
        ),
        screen="brokers",
    ),  # fmt: skip
    Report(
        "R-12",
        "All brokers",
        "Parties",
        ("parties", "finance"),
        "/brokers/export.csv",
        views=("parties",),
        params=(PERIOD, TEST),
        columns=(
            "Broker id",
            "Name",
            "Email",
            "Account",
            "Codes",
            "Investor referrals",
            "Invited, not joined",
            "Property referrals",
            "Commissions",
            "Basis (USD)",
            "Accrued (USD)",
            "Approved (USD)",
            "Paid (USD)",
            "Remaining (USD)",
        ),
        screen="brokers",
    ),  # fmt: skip
    Report(
        "R-13",
        "Secondary market trades",
        "Markets",
        ("after_sales",),
        "/secondary/trades/export.csv",
        params=(PERIOD, TEST),
        columns=(
            "Trade id",
            "Date (UTC)",
            "Property",
            "Seller",
            "Buyer",
            "Units offered",
            "Units sold",
            "Hours from offer to trade",
            "Price per unit",
            "Installment position",
            "Value (cash paid for a plan position)",
            "Buyer fee",
            "Seller fee",
            "Units from providers",
            "Provider share",
            "Charged to buyer",
            "Settlement",
        ),
        screen="secondary",
    ),  # fmt: skip
    Report(
        "R-14",
        "A liquidity provider's statement",
        "Markets",
        ("parties", "finance"),
        "/providers/{id}/statement.csv",
        views=("parties",),
        scope="provider",
        formats=_ALL,
        columns=(
            "Section",
            "Record id",
            "Request id",
            "Date (UTC)",
            "Property",
            "Seller / buyer",
            "Units",
            "Unit price",
            "Discount %",
            "Paid / value",
            "Liquidity fee / provider's fee share",
            "Installment position",
            "State",
        ),
        screen="secondary",
    ),  # fmt: skip
    Report(
        "R-15",
        "Liquidity market",
        "Markets",
        ("after_sales",),
        "/liquidity/requests/export.csv",
        params=(Param("state", "choice", "State", ("all", *markets.REQUEST_STATES), "all"), TEST),
        columns=(
            "Request id",
            "Made (UTC)",
            "Property",
            "Seller",
            "Provider",
            "Units",
            "Unit price",
            "Discount %",
            "Value",
            "Liquidity fee",
            "Paid to seller",
            "Installment position",
            "State",
            "Filled (UTC)",
            "Expires (UTC)",
        ),
        screen="secondary",
    ),  # fmt: skip
    Report(
        "R-16",
        "Payments register",
        "Finance",
        ("finance",),
        "/payments/export.csv",
        params=(PERIOD, TEST),
        columns=(
            "Payment id",
            "Party",
            "Method",
            "Provider",
            "Purpose",
            "Amount asked",
            "Amount taken",
            "Currency",
            "State",
            "Reference",
            "Bank",
            "Made (UTC)",
            "Credited to the wallet (UTC)",
            "Bank statement match",
            "Purchase",
            "Plan",
        ),
        screen="payments",
    ),  # fmt: skip
    Report(
        "R-17",
        "Reconciliation result",
        "Finance",
        ("finance",),
        "/reconciliation/lines/export.csv",
        params=(PERIOD,),
        formats=_ALL,
        columns=(
            "Line id",
            "Account",
            "Statement",
            "Row",
            "Booked on",
            "Amount",
            "Description",
            "Reference",
            "Counterparty",
            "Balance after",
            "Result",
            "Matched to",
            "Matched how",
            "Note",
            "Reviewed by",
            "Reviewed (UTC)",
        ),
        screen="reconciliation",
    ),  # fmt: skip
    Report(
        "R-18",
        "Platform revenue",
        "Finance",
        ("finance",),
        "/money/revenue/export.csv",
        params=(PERIOD, TEST),
        formats=_ALL,
        columns=(
            "When (UTC)",
            "Group",
            "Kind",
            "Amount (USD)",
            "Source",
            "Source id",
            "Listing",
            "Member",
            "Member email",
            "Line",
        ),
        screen="money",
    ),  # fmt: skip
    Report(
        "R-19",
        "Client money and the parties' dues",
        "Finance",
        ("finance",),
        "/money/balances/export.csv",
        params=(TEST,),
        formats=_ALL,
        columns=(
            "Line",
            "Member",
            "Member email",
            "Reference",
            "For",
            "Available (USD)",
            "Held (USD)",
            "Owed (USD)",
            "Promised from the wallet (USD)",
            "State",
            "Since",
        ),
        screen="money",
    ),  # fmt: skip
    Report(
        "R-20",
        "Certificates and the watchlist",
        "After-sales",
        ("after_sales",),
        "/certificates/export.csv",
        params=(TEST,),
        columns=(
            "Section",
            "Certificate number",
            "Holder",
            "Property",
            "Units",
            "Share",
            "Value (USD)",
            "State",
            "Final / provisional",
            "Source",
            "Source id",
            "Issued (UTC)",
            "Superseded / revoked (UTC)",
            "Verifications",
            "Last verified (UTC)",
            "Why on the watchlist",
        ),
        screen="certificates",
    ),  # fmt: skip
    Report(
        "R-21",
        "After-sales",
        "After-sales",
        ("after_sales",),
        "/after-sales/export.csv",
        params=(
            Param("kind", "choice", "Kind", after_sales.KINDS, "installments"),
            PERIOD,
            TEST,
        ),
        columns_by={k: tuple(after_sales.header_of(k)) for k in after_sales.KINDS},
        screen="after-sales",
    ),
    Report(
        "R-22",
        "Requests and support",
        "Service",
        ("support",),
        "/support/requests/export.csv",
        params=(PERIOD, TEST),
        columns=(
            "Ticket",
            "Requester",
            "Opened (UTC)",
            "State",
            "Priority",
            "Category",
            "Subject",
            "Assigned to",
            "Assigned (UTC)",
            "Resolved (UTC)",
            "Handling hours",
            "Linked record",
        ),
        screen="requests",
    ),  # fmt: skip
    Report(
        "R-23",
        "Exceptions",
        "Service",
        ("support", "finance"),
        "/support/exceptions/export.csv",
        params=(PERIOD,),
        columns=(
            "Case",
            "Type",
            "Subject",
            "State",
            "Opened (UTC)",
            "Closed (UTC)",
            "Age hours",
            "Assigned to",
            "Action taken",
            "Outcome",
            "Linked record",
        ),
        screen="exceptions",
    ),  # fmt: skip
    Report(
        "R-24",
        "Data quality",
        "Service",
        ("parties", "properties", "after_sales", "finance", "compliance"),
        "/quality/export.csv",
        columns=(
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
        ),
        screen="quality",
    ),
    Report(
        "R-28",
        "Documents and verification",
        "Compliance",
        ("compliance",),
        "/verification/export.csv",
        params=(TEST,),
        columns=(
            "Account id",
            "Name",
            "Email",
            "Roles",
            "State",
            "Sumsub applicant",
            "Started (UTC)",
            "Opened at Sumsub (UTC)",
            "Documents sent (UTC)",
            "Verified (UTC)",
            "Rejection reason",
            "Review answer",
            "Manual review",
            "Needs attention",
        ),
        screen="verification",
    ),  # fmt: skip
    Report(
        "R-29",
        "As at the end of a month",
        "Service",
        ("after_sales", "finance"),
        "/history/export.csv",
        params=(
            Param("kind", "choice", "Which list", history.KINDS, "holdings"),
            Param("as_of", "month", "Month"),  # none = the month that ended last
            TEST,
        ),
        columns_by={k: history.HEADER[k] for k in history.KINDS},
        screen="history",
    ),
    Report(
        "R-27",
        "Executive summary",
        "Management",
        ("overview",),
        "/executive-summary/export.csv",
        params=(
            PERIOD,
            Param("property_country", "choice", "Country of the property", COUNTRIES, "all"),
            Param(
                "investor_country", "choice", "Investor's country of residence", COUNTRIES, "all"
            ),
            TEST,
        ),
        formats=_ALL,
        columns=(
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
        ),
        screen="dashboard",
    ),
    Report(
        "R-25",
        "Funding pack (internal)",
        "Management",
        ("reports",),
        "/funding-pack/internal/export.csv",
        params=(
            PERIOD,
            Param("property_country", "choice", "Country of the property", COUNTRIES, "all"),
            TEST,
        ),
        formats=_ALL,
        columns=(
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
        ),
        screen="funding-pack",
    ),
    Report(
        "R-26",
        "Funding pack (external)",
        "Management",
        ("reports",),
        "/funding-pack/external/export.csv",
        params=(
            PERIOD,
            Param("property_country", "choice", "Country of the property", COUNTRIES, "all"),
            TEST,
        ),
        formats=_ALL,
        columns=(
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
        ),
        screen="funding-pack",
    ),
    # the records sections (client letter 2026-12-15)
    Report(
        "R-30",
        "Expenses: due, paid and remaining",
        "Records",
        ("costs",),
        "/records/expenses/export.csv",
        params=(PERIOD,),
        columns=tuple(rec_expenses.HEADER),
        screen="records/expenses",
    ),
    Report(
        "R-31",
        "Expense payments (cash basis)",
        "Records",
        ("costs",),
        "/records/expenses/payments.csv",
        params=(PERIOD,),
        columns=tuple(rec_expenses.PAYMENT_HEADER),
        screen="records/expenses",
    ),
    Report(
        "R-32",
        "Expenses by category, platform, entity, provider, department or month",
        "Records",
        ("costs",),
        "/records/expenses/summary.csv",
        params=(PERIOD, Param("by", "choice", "Group by", rec_expenses.DIMENSIONS, "category")),
        columns=tuple(rec_expenses.SUMMARY_HEADER),
        screen="records/expenses",
    ),
    Report(
        "R-33",
        "Service provider fees",
        "Records",
        ("costs",),
        "/records/fees/export.csv",
        params=(PERIOD,),
        columns=tuple(rec_fees.HEADER),
        screen="records/fees",
    ),
    Report(
        "R-34",
        "Cost of each service against its revenue",
        "Records",
        ("costs",),
        "/records/fees/costs.csv",
        params=(PERIOD,),
        columns=tuple(rec_fees.COST_HEADER),
        screen="records/fees",
    ),
    Report(
        "R-35",
        "Technical assets and services",
        "Records",
        ("tech",),
        "/records/assets/export.csv",
        columns=tuple(rec_assets.HEADER),
        screen="records/assets",
    ),
    Report(
        "R-36",
        "Renewals due and overdue",
        "Records",
        ("tech",),
        "/records/assets/renewals.csv",
        columns=tuple(rec_assets.RENEWAL_HEADER),
        screen="records/assets",
    ),
    Report(
        "R-37",
        "Platforms, assets, rights holders and documents",
        "Records",
        ("rights",),
        "/records/rights/export.csv",
        columns=tuple(rec_rights.HEADER),
        screen="records/rights",
    ),
    Report(
        "R-38",
        "Operating result",
        "Records",
        ("costs",),
        "/records/result.csv",
        params=(PERIOD, Param("basis", "choice", "Basis", rec_report.BASES, "accrual")),
        columns=tuple(rec_report.HEADER),
        screen="records/result",
    ),
)

REPORTS = tuple(sorted(REPORTS, key=lambda r: r.code))
BY_CODE = {r.code: r for r in REPORTS}


def _shown(r: Report) -> dict[str, Any]:
    return {
        "code": r.code,
        "title": r.title,
        "group": r.group,
        "address": f"{PREFIX}{r.path}" if r.path else "",
        "scope": r.scope or None,
        "statement": r.statement or None,
        "params": [
            {
                "name": p.name,
                "kind": p.kind,
                "label": p.label,
                "choices": list(p.choices),
                "default": p.default,
                "required": p.required,
            }
            for p in r.params
        ],  # fmt: skip
        "formats": list(r.formats),
        "columns": list(r.columns),
        "columns_by": {k: list(v) for k, v in r.columns_by.items()},
        "screen": r.screen or None,
        "waits": r.waits or None,
    }


def library(staff: Staff) -> dict[str, Any]:
    """The reports this role downloads (from at least one of each report's areas), and those
    still to come, so the library says what is missing rather than hide it."""
    if not staff.exports:
        raise AppError(
            "CC_FORBIDDEN", "Your role does not download from the Control Center.", status_code=403
        )
    return {"reports": [_shown(r) for r in REPORTS if r.waits or _opens(staff, r)]}


def _opens(staff: Staff, r: Report) -> bool:
    """The role downloads it: the download right on one of its areas, every area its route
    opens, and personal data when it names the person (the route checks the same)."""
    return (
        any(staff.can_export(a) for a in r.areas)
        and all(staff.can_view(v) for v in r.views)
        and (not r.personal or PERSONAL in staff.sees)
    )
