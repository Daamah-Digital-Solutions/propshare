"""Client money, the parties' dues and the platform's revenue, each on its own (S-38; REQ-073,
DF-05, K-19, AC-16).

* Client money: what the members hold on the platform now: the wallets' balances, and what is
  held in them for withdrawals not finished (``pending_balance``).
* The parties' dues: money that has left a wallet and is owed to someone but is in no wallet
  yet: amounts sent by transfer and not delivered (scheduled or waiting for the recipient), and
  cash gifts held in escrow (scheduled, or waiting for the recipient's verification). Broker
  commissions are paid to the wallet at once (DF-09) and owners are not settled through the
  platform (Q-07): neither has dues here.
* Promised from wallets: family members' returns kept until they verify. That money is still in
  the group owner's wallet (it moves when the member verifies), so it is shown apart and is
  part of client money, never added to the dues.
* The platform's revenue over a period, from ``platform_revenue_entries`` (DF-05, migration
  0054): the fees earned, the parts given away (broker commissions, the liquidity providers'
  share, transfer fees given back) and the promotions the platform bore, by kind (K-19); and
  AC-16's checks on the whole record: no revenue line appears twice, and no purchase or
  installment fee is counted both from the wallet fee entry and from the purchase / down
  payment record.

Amounts are USD (Q-06). Test accounts and test listings (DF-02) are left out unless asked
for. A revenue line goes with the party who paid: a broker's commission with the referred
client, a liquidity provider's share with whoever paid the market fee; and a line on a test
listing goes with the listing.
"""

from __future__ import annotations

import datetime as dt
import decimal
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.services.control.access import PERSONAL, Staff
from app.services.control.dates import day_after, day_start
from app.services.control.export import check_size, csv_download
from app.services.control.investor_file import _money
from app.services.revenue_service import EARNED, GIVEN_AWAY, PROMOTIONS

AREA = "finance"
PERIOD_MAX_DAYS = 3660
_ZERO = decimal.Decimal("0")

# "the member is not a test account" for a column holding a user id (NULL passes)
_REAL = "({col} IS NULL OR {col} NOT IN (SELECT id FROM users WHERE is_test))"


def _real(col: str, include_test: bool) -> str:
    return "TRUE" if include_test else _REAL.format(col=col)


# a revenue line's paying party: the referred client for a commission, the market fee's payer
# for a provider's share, else the line's own member
_PAYER = (
    "CASE e.fee_kind"
    " WHEN 'broker_commission' THEN"
    "  (SELECT bc.client_id FROM broker_commissions bc WHERE bc.id = e.source_id)"
    " WHEN 'lp_fee_share' THEN"
    "  coalesce((SELECT t.user_id FROM transactions t WHERE t.type = 'fee'"
    "    AND t.source_type = e.source_type AND t.source_id = e.source_id"
    "    AND t.user_id <> e.user_id"
    "    ORDER BY t.created_at, t.id LIMIT 1), e.user_id)"
    " ELSE e.user_id END"
)
_TEST_LISTING = (
    "(e.property_id IS NOT NULL AND e.property_id IN (SELECT id FROM properties"
    " WHERE is_test OR content @> '{\"sample\": true}'::jsonb))"
)


def _real_line(include_test: bool) -> str:
    if include_test:
        return "TRUE"
    return f"({_REAL.format(col=f'({_PAYER})')} AND NOT {_TEST_LISTING})"


async def _one(session: AsyncSession, sql: str, **params) -> tuple:
    return tuple((await session.execute(text(sql), params)).one())


async def overview(
    session: AsyncSession,
    staff: Staff,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
    include_test: bool = False,
) -> dict[str, Any]:
    """S-38: the three amounts, never added together."""
    staff.require(AREA)
    if start and end and (start > end or (end - start).days > PERIOD_MAX_DAYS):
        raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422)
    lo = day_start(start) if start else None
    hi = day_after(end) if end else None

    # ---- client money, now
    n, available, held = await _one(
        session,
        "SELECT count(*), coalesce(sum(balance), 0), coalesce(sum(pending_balance), 0) "
        f"FROM wallets WHERE {_real('user_id', include_test)}",
    )

    # ---- the parties' dues, now
    tr_n, tr_amt = await _one(
        session,
        "SELECT count(*), coalesce(sum(amount), 0) FROM transfers "
        "WHERE asset = 'balance' AND status IN ('scheduled', 'waiting') "
        f"AND {_real('sender_id', include_test)}",
    )
    gf_n, gf_amt = await _one(
        session,
        "SELECT count(*), coalesce(sum(amount), 0) FROM scheduled_gifts "
        "WHERE asset_type = 'wallet' AND status IN ('scheduled', 'pending') "
        f"AND {_real('giver_id', include_test)}",
    )
    fm_n, fm_amt = await _one(
        session,
        "SELECT count(*), coalesce(sum(m.pending_returns), 0) FROM family_members m "
        "JOIN family_groups g ON g.id = m.family_group_id "
        f"WHERE m.pending_returns > 0 AND {_real('g.owner_id', include_test)}",
    )
    dues = {
        "transfers": {"count": int(tr_n), "amount": _money(tr_amt)},
        "gifts": {"count": int(gf_n), "amount": _money(gf_amt)},
    }
    dues_total = decimal.Decimal(tr_amt) + decimal.Decimal(gf_amt)

    # ---- the platform's revenue, over the period
    period = (
        "(CAST(:lo AS timestamptz) IS NULL OR {at} >= :lo) "
        "AND (CAST(:hi AS timestamptz) IS NULL OR {at} < :hi)"
    )
    rows = (
        await session.execute(
            text(
                "SELECT e.fee_kind, count(*), coalesce(sum(e.amount), 0) "
                "FROM platform_revenue_entries e "
                f"WHERE {period.format(at='e.occurred_at')} AND {_real_line(include_test)} "
                "GROUP BY e.fee_kind"
            ),
            {"lo": lo, "hi": hi},
        )
    ).all()
    by_kind = {str(k): (int(c), decimal.Decimal(a)) for k, c, a in rows}

    def group(kinds: tuple[str, ...]) -> tuple[list[dict], decimal.Decimal]:
        lines = [
            {"kind": k, "count": by_kind[k][0], "amount": _money(by_kind[k][1])}
            for k in kinds
            if k in by_kind
        ]
        return lines, sum((by_kind[k][1] for k in kinds if k in by_kind), _ZERO)

    earned_lines, earned = group(EARNED)
    given_lines, given = group(GIVEN_AWAY)
    promo_lines, promos = group(PROMOTIONS)
    other = sorted(set(by_kind) - set(EARNED) - set(GIVEN_AWAY) - set(PROMOTIONS))

    # AC-16, on the whole record: a line twice, or a fee counted from both places
    twice, double_n, double_amt = await _one(
        session,
        "SELECT"
        " (SELECT count(*) FROM (SELECT 1 FROM platform_revenue_entries"
        "   GROUP BY fee_kind, entry_key HAVING count(*) > 1) d),"
        " count(*), coalesce(sum(e.amount), 0)"
        " FROM platform_revenue_entries e"
        " WHERE e.transaction_id IS NULL"
        "   AND e.fee_kind IN ('purchase_fee', 'installment_fee')"
        "   AND EXISTS (SELECT 1 FROM transactions t WHERE t.type = 'fee'"
        "     AND (t.reference_id = e.source_id"
        "          OR (t.source_type = e.source_type AND t.source_id = e.source_id)))",
    )
    return {
        "start": start.isoformat() if start else None,
        "end": end.isoformat() if end else None,
        "client_money": {
            "wallets": int(n),
            "available": _money(available),
            "held": _money(held),
            "total": _money(decimal.Decimal(available) + decimal.Decimal(held)),
        },
        "dues": {**dues, "total": _money(dues_total)},
        # still in the owner's wallet: inside client money, never in the dues
        "promised_from_wallets": {"family_returns": {"count": int(fm_n), "amount": _money(fm_amt)}},
        "revenue": {
            "earned": earned_lines,
            "given_away": given_lines,
            "promotions": promo_lines,
            # a kind the lists above do not name yet: shown, never dropped
            "other": [
                {"kind": k, "count": by_kind[k][0], "amount": _money(by_kind[k][1])} for k in other
            ],
            "earned_total": _money(earned),
            "given_away_total": _money(given),
            "promotions_total": _money(promos),
            "net": _money(earned + given),
            "net_after_promotions": _money(earned + given + promos),
            "checks": {
                "lines_twice": int(twice),
                "counted_twice": int(double_n),
                "counted_twice_amount": _money(double_amt),
                "ok": int(twice) == 0 and int(double_n) == 0,
            },
        },
    }


# ----------------------------------------------------------------------------- R-18, R-19


def _group(kind: str) -> str:
    if kind in EARNED:
        return "Earned"
    if kind in GIVEN_AWAY:
        return "Given away"
    if kind in PROMOTIONS:
        return "Promotion"
    return "Other"


def _word(kind: str) -> str:
    return kind.replace("_", " ").capitalize()


async def revenue_csv(
    session: AsyncSession,
    staff: Staff,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
    kind: str | None = None,
    property_id: str | None = None,
    include_test: bool = False,
    ip: str | None = None,
) -> tuple[bytes, str]:
    """R-18: every revenue line of the period, with its kind, its group (earned, given away,
    promotion), its source, its listing and who paid, as on ``platform_revenue_entries``."""
    staff.require_export(AREA)
    if start and end and (start > end or (end - start).days > PERIOD_MAX_DAYS):
        raise AppError("CC_BAD_FILTER", "The period is not valid.", status_code=422)
    prop = None
    if property_id:
        try:
            prop = uuid.UUID(property_id)
        except ValueError as exc:
            raise AppError("CC_BAD_FILTER", "Unknown listing.", status_code=422) from exc
    where = (
        "(CAST(:lo AS timestamptz) IS NULL OR e.occurred_at >= :lo) "
        "AND (CAST(:hi AS timestamptz) IS NULL OR e.occurred_at < :hi) "
        "AND (CAST(:kind AS text) IS NULL OR e.fee_kind = :kind) "
        "AND (CAST(:prop AS uuid) IS NULL OR e.property_id = :prop) "
        f"AND {_real_line(include_test)}"
    )
    params = {
        "lo": day_start(start) if start else None,
        "hi": day_after(end) if end else None,
        "kind": kind or None,
        "prop": prop,
    }
    check_size(
        int(
            await session.scalar(
                text(f"SELECT count(*) FROM platform_revenue_entries e WHERE {where}"), params
            )
            or 0
        )
    )
    rows = (
        await session.execute(
            text(
                "SELECT e.occurred_at, e.fee_kind, e.amount, e.source_type, e.source_id,"
                " p.title, u.full_name, u.email, e.entry_key "
                "FROM platform_revenue_entries e "
                "LEFT JOIN properties p ON p.id = e.property_id "
                "LEFT JOIN users u ON u.id = e.user_id "
                f"WHERE {where} ORDER BY e.occurred_at, e.entry_key"
            ),
            params,
        )
    ).all()
    words = [
        f"period {start or 'start'} to {end or 'today'}",
        *([f"kind = {kind}"] if kind else []),
        *([f"listing = {property_id}"] if property_id else []),
        "test data included" if include_test else "test data left out",
    ]
    return await csv_download(
        session,
        staff,
        list_key="revenue",
        title="Platform revenue (R-18)",
        entity_type="cc_list",
        filters_text="; ".join(words),
        header=[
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
        ],
        rows=[
            [
                at.astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M:%S") if at else "",
                _group(str(k)),
                _word(str(k)),
                _money(amount),
                src or "",
                str(sid) if sid else "",
                title or "",
                staff.show(name, PERSONAL) or "",
                staff.show(email, PERSONAL) or "",
                key,
            ]
            for at, k, amount, src, sid, title, name, email, key in rows
        ],
        ip=ip,
    )


async def balances_csv(
    session: AsyncSession, staff: Staff, *, include_test: bool = False, ip: str | None = None
) -> tuple[bytes, str]:
    """R-19: client money and the parties' dues now, one line each: every wallet holding money
    (available and held), every amount sent and not delivered, every cash gift in escrow, and
    the family returns kept in an owner's wallet (part of that wallet, never a due)."""
    staff.require_export(AREA)
    wallets = (
        await session.execute(
            text(
                "SELECT u.full_name, u.email, w.balance, w.pending_balance FROM wallets w "
                "JOIN users u ON u.id = w.user_id "
                "WHERE (w.balance <> 0 OR w.pending_balance <> 0) "
                f"AND {_real('w.user_id', include_test)} "
                "ORDER BY w.balance + w.pending_balance DESC, u.email"
            )
        )
    ).all()
    sent = (
        await session.execute(
            text(
                "SELECT u.full_name, u.email, t.reference, t.recipient_email, t.amount, t.status,"
                " t.created_at FROM transfers t JOIN users u ON u.id = t.sender_id "
                "WHERE t.asset = 'balance' AND t.status IN ('scheduled', 'waiting') "
                f"AND {_real('t.sender_id', include_test)} ORDER BY t.created_at"
            )
        )
    ).all()
    gifts = (
        await session.execute(
            text(
                "SELECT u.full_name, u.email, g.id, g.recipient_name, g.amount, g.status,"
                " g.created_at FROM scheduled_gifts g JOIN users u ON u.id = g.giver_id "
                "WHERE g.asset_type = 'wallet' AND g.status IN ('scheduled', 'pending') "
                f"AND {_real('g.giver_id', include_test)} ORDER BY g.created_at"
            )
        )
    ).all()
    family = (
        await session.execute(
            text(
                "SELECT u.full_name, u.email, m.name, m.pending_returns FROM family_members m "
                "JOIN family_groups g ON g.id = m.family_group_id "
                "JOIN users u ON u.id = g.owner_id "
                f"WHERE m.pending_returns > 0 AND {_real('g.owner_id', include_test)} "
                "ORDER BY m.pending_returns DESC"
            )
        )
    ).all()
    check_size(len(wallets) + len(sent) + len(gifts) + len(family))

    def who(name: Any, email: Any) -> list[Any]:
        return [staff.show(name, PERSONAL) or "", staff.show(email, PERSONAL) or ""]

    def day(at: Any) -> str:
        return at.astimezone(dt.UTC).strftime("%Y-%m-%d") if at else ""

    lines: list[list[Any]] = []
    for name, email, bal, held in wallets:
        lines.append(
            ["Wallet", *who(name, email), "", "", _money(bal), _money(held), "", "", "", ""]
        )  # fmt: skip
    for name, email, ref, to, amount, state, at in sent:
        lines.append(
            ["Transfer not delivered", *who(name, email), ref, staff.show(to, PERSONAL) or "",
             "", "", _money(amount), "", state, day(at)]
        )  # fmt: skip
    for name, email, gid, to, amount, state, at in gifts:
        lines.append(
            ["Cash gift in escrow", *who(name, email), str(gid), staff.show(to, PERSONAL) or "",
             "", "", _money(amount), "", state, day(at)]
        )  # fmt: skip
    for name, email, member, kept in family:
        lines.append(
            ["Family returns kept (in the wallet above)", *who(name, email), "",
             staff.show(member, PERSONAL) or "", "", "", "", _money(kept), "kept", ""]
        )  # fmt: skip
    return await csv_download(
        session,
        staff,
        list_key="client_money",
        title="Client money and the parties' dues (R-19)",
        entity_type="cc_list",
        filters_text="as of now; "
        + ("test data included" if include_test else "test data left out"),
        header=[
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
        ],
        rows=lines,
        ip=ip,
    )
