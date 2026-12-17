"""Secondary market (Phase 8) — investor-to-investor unit resale.

This transfers unit OWNERSHIP and moves MONEY between two investors' wallets, so it
carries the same money safeguards as the primary engine:

  * **List**: a holder lists N units at a price/unit. Ownership is validated from the
    append-only ``ownership_ledger`` (net units held), the lock-up + price bounds are
    enforced (admin-configurable, default open / 0 / 1.0%), and the active listing
    *reserves* the units — ``holding − Σ active-listing units_remaining`` is checked
    under a ``FOR UPDATE`` on the property row. No ledger row is written at listing.
  * **Buy**: ONE atomic transaction. Lock order is strictly **listing → property →
    wallets** (both wallets locked in sorted user_id order). The listing row lock
    serializes concurrent buyers (exactly one wins; the rest get 409). The buyer is
    debited gross + resale fee; the seller is credited the FULL gross; units move via
    two ``ownership_ledger`` rows (seller −M / buyer +M — Σ per property conserved);
    the resale fee is retained as recorded platform revenue (no platform wallet, same
    as the Phase 6 management fee). Partial fills decrement ``units_remaining`` (DB
    CHECK >= 0); the last fill flips the listing to ``sold``. All-or-nothing.

Idempotency: ``secondary_trades.idempotency_key`` UNIQUE — a buyer's request replay
returns the same trade and never double-buys.

Positions on an installment plan (0034). Units vested under a running plan cannot be listed
one by one (they are held with the plan), but the plan itself can change hands — whole, or
(0042) in part: a seller can list some of the plan's units and a buyer can take some of the
units listed. A part becomes a plan of its own in the buyer's name with the same dates and its
share of every payment (``installment_service.split_plan``); the seller keeps the rest. A part
changes hands only when the seller has no overdue installment. Whole:

  * **List**: the holder offers the POSITION (every unit of the plan, paid for or not) at a
    price per unit, like any listing (same lock-up and price bounds against the property's
    current price). One active listing per plan; the position must be worth more than the
    principal still to pay.
  * **Buy**: one buyer takes the whole position. They pay the seller the position's value
    less the principal still to pay — what the seller paid plus the increase on the whole
    position — and the buyer-side resale fee on that cash; the units vested so far move in the
    ledger; the plan becomes the buyer's, who pays the remaining installments on their dates.
    The amount is computed when the purchase runs (the seller may have paid an installment
    since the listing was read), so the buyer sends the amount they agreed to and a purchase
    that no longer matches it is refused. Lock order: listing → the plan's payments → the
    plan → property → wallets (the installment module's own order after the listing).
"""

from __future__ import annotations

import datetime as dt
import decimal
import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit
from app.core.errors import AppError
from app.models import (
    FamilyMember,
    FamilyTransfer,
    InstallmentPlan,
    LpExitRequest,
    Property,
    ScheduledGift,
    SecondaryListing,
    SecondaryTrade,
    SukukCertificate,
    Transfer,
    Wallet,
)
from app.models.base import TransactionType
from app.models.investments import OwnershipLedger
from app.services import (
    certificate_service,
    installment_service,
    market_fees,
    notification_service,
    price_service,
    settings_service,
    wallet_service,
)

_CENTS = decimal.Decimal("0.01")
_HUNDRED = decimal.Decimal(100)


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _q(value: decimal.Decimal) -> decimal.Decimal:
    return value.quantize(_CENTS, rounding=decimal.ROUND_HALF_UP)


async def _net_holding(session: AsyncSession, user_id: uuid.UUID, property_id: uuid.UUID) -> int:
    """Net units the user currently holds of a property (purchases − resales), from
    the append-only ownership ledger (the source of truth)."""
    total = await session.scalar(
        select(func.coalesce(func.sum(OwnershipLedger.units), 0)).where(
            OwnershipLedger.user_id == user_id,
            OwnershipLedger.property_id == property_id,
        )
    )
    return int(total or 0)


async def reserved_units(session: AsyncSession, user_id: uuid.UUID, property_id: uuid.UUID) -> int:
    """Units this user has reserved across BOTH markets for the property — active
    secondary listings AND open LP exit requests. The single shared reservation rule
    (Phase 9 fix): a unit can never sit on both markets at once, in either order.
    Callers must hold the property row ``FOR UPDATE`` while using this."""
    return sum((await reservation_breakdown(session, user_id, property_id)).values())


async def reservation_breakdown(
    session: AsyncSession, user_id: uuid.UUID, property_id: uuid.UUID
) -> dict[str, int]:
    """The parts of ``reserved_units``, by reason, so a holder can be told WHY units cannot be
    sold: ``listed`` (active secondary listings), ``lp_exit`` (open liquidity-provider exit
    requests), ``family_pending`` (promised to family members not registered yet), ``gift``
    (scheduled gifts), ``installment_plan`` (vested under a plan that is still running) and
    ``pledged`` (an approved Nova Sukuk certificate's pledge) and ``transfer`` (sent to another
    person and not delivered yet: scheduled, or waiting for the recipient)."""
    secondary = await session.scalar(
        select(func.coalesce(func.sum(SecondaryListing.units_remaining), 0)).where(
            SecondaryListing.seller_id == user_id,
            SecondaryListing.property_id == property_id,
            SecondaryListing.status == "active",
            # a listed plan position holds no units of its own: the plan's vested units are
            # already held below, and its other units are not in the holding yet
            SecondaryListing.plan_id.is_(None),
        )
    )
    lp_open = await session.scalar(
        select(func.coalesce(func.sum(LpExitRequest.units_remaining), 0)).where(
            LpExitRequest.seller_id == user_id,
            LpExitRequest.property_id == property_id,
            LpExitRequest.status == "open",
            # 0042: a request for units of a running plan holds them on the plan, not here
            LpExitRequest.plan_id.is_(None),
        )
    )
    # Phase 10: units this user has promised to not-yet-registered family members
    # (pending family transfers OUT) are reserved against their holding too.
    family_pending = await session.scalar(
        select(func.coalesce(func.sum(FamilyTransfer.units), 0))
        .select_from(FamilyTransfer)
        .join(FamilyMember, FamilyTransfer.from_member_id == FamilyMember.id)
        .where(
            FamilyMember.user_id == user_id,
            FamilyTransfer.property_id == property_id,
            FamilyTransfer.status == "pending",
        )
    )
    # Group 5: units this user has promised to a future gift (scheduled, or pending the
    # recipient's KYC) are reserved against their holding — so a gifted unit can never be
    # simultaneously listed, LP-exited, family-allocated, or double-gifted before the date.
    gift_reserved = await session.scalar(
        select(func.coalesce(func.sum(ScheduledGift.units), 0)).where(
            ScheduledGift.giver_id == user_id,
            ScheduledGift.property_id == property_id,
            ScheduledGift.asset_type == "property_shares",
            ScheduledGift.status.in_(("scheduled", "pending")),
        )
    )
    # Group 6: units already VESTED under an ACTIVE (pre-handover) installment plan are held
    # against the holder: they cannot be listed loose, LP-exited, family-allocated or gifted
    # while the plan runs. They change hands only with the plan, as one position (0034,
    # create_position_listing). A completed plan releases them.
    installment_vested = await session.scalar(
        select(func.coalesce(func.sum(InstallmentPlan.vested_units), 0)).where(
            InstallmentPlan.investor_id == user_id,
            InstallmentPlan.property_id == property_id,
            InstallmentPlan.status == "active",
        )
    )
    nova_pledged = await pledged_units(session, user_id, property_id)
    # 0040: units sent to another person are held from the moment they are sent until they
    # are delivered (they leave the ledger then) or come back (cancelled / expired / failed).
    transfer_held = await session.scalar(
        select(func.coalesce(func.sum(Transfer.units), 0)).where(
            Transfer.sender_id == user_id,
            Transfer.property_id == property_id,
            Transfer.asset == "units",
            Transfer.status.in_(("scheduled", "waiting")),
        )
    )
    return {
        "listed": int(secondary or 0),
        "lp_exit": int(lp_open or 0),
        "family_pending": int(family_pending or 0),
        "gift": int(gift_reserved or 0),
        "installment_plan": int(installment_vested or 0),
        "pledged": int(nova_pledged or 0),
        "transfer": int(transfer_held or 0),
    }


async def lockup_until(
    session: AsyncSession,
    user_id: uuid.UUID,
    property_id: uuid.UUID,
    now: dt.datetime | None = None,
) -> dt.datetime | None:
    """When the resale lock-up on this holding ends, if it is still running (None when there
    is no lock-up or it is over)."""
    days = int((await settings_service.get_secondary_settings(session))["lockup_days"] or 0)
    if days <= 0:
        return None
    first = await _earliest_acquisition(session, user_id, property_id)
    if first is None:
        return None
    unlock = first + dt.timedelta(days=days)
    return unlock if (now or _utcnow()) < unlock else None


async def pledged_units(session: AsyncSession, user_id: uuid.UUID, property_id: uuid.UUID) -> int:
    """0032: units paid with an APPROVED Nova Sukuk certificate stay pledged to Nova Finance
    until staff release the pledge. A plan's pledged units are already held (as vested units of
    an active plan) until it completes, so they count here only once it has."""
    total = await session.scalar(
        select(func.coalesce(func.sum(SukukCertificate.units), 0))
        .select_from(SukukCertificate)
        .outerjoin(InstallmentPlan, SukukCertificate.plan_id == InstallmentPlan.id)
        .where(
            SukukCertificate.user_id == user_id,
            SukukCertificate.property_id == property_id,
            SukukCertificate.status == "approved",
            or_(SukukCertificate.plan_id.is_(None), InstallmentPlan.status != "active"),
        )
    )
    return int(total or 0)


async def _earliest_acquisition(
    session: AsyncSession, user_id: uuid.UUID, property_id: uuid.UUID
) -> dt.datetime | None:
    """When the user first ACQUIRED units of the property (min created_at over the
    positive ownership rows) — the lock-up reference point."""
    return await session.scalar(
        select(func.min(OwnershipLedger.created_at)).where(
            OwnershipLedger.user_id == user_id,
            OwnershipLedger.property_id == property_id,
            OwnershipLedger.units > 0,
        )
    )


# --- list ------------------------------------------------------------------- #
async def _check_lockup(
    session: AsyncSession,
    sett: dict,
    seller_id: uuid.UUID,
    property_id: uuid.UUID,
    now: dt.datetime | None,
) -> None:
    """Lock-up: now must be >= the seller's first acquisition of the property + lockup_days."""
    lockup_days = int(sett["lockup_days"] or 0)
    if lockup_days <= 0:
        return
    first = await _earliest_acquisition(session, seller_id, property_id)
    if first is None:
        return
    unlock = first + dt.timedelta(days=lockup_days)
    if (now or _utcnow()) < unlock:
        raise AppError(
            "LOCKUP_ACTIVE",
            f"These units are under a {lockup_days}-day lock-up.",
            status_code=409,
            details={"unlocks_at": unlock.isoformat()},
        )


def _check_price_bounds(sett: dict, ref: decimal.Decimal, price: decimal.Decimal) -> None:
    """Price bounds against the property's current unit price. Open by default."""
    pmin = sett["price_min_pct"]
    pmax = sett["price_max_pct"]
    if pmin is not None and price < _q(ref * pmin / _HUNDRED):
        raise AppError(
            "PRICE_OUT_OF_BOUNDS",
            f"Price is below the allowed minimum ({pmin}% of {ref}).",
            status_code=422,
        )
    if pmax is not None and price > _q(ref * pmax / _HUNDRED):
        raise AppError(
            "PRICE_OUT_OF_BOUNDS",
            f"Price is above the allowed maximum ({pmax}% of {ref}).",
            status_code=422,
        )


def _price(price_per_unit: float | decimal.Decimal | str) -> decimal.Decimal:
    price = decimal.Decimal(str(price_per_unit)).quantize(_CENTS)
    if price <= 0:
        raise AppError("INVALID_PRICE", "Price per unit must be positive.", status_code=422)
    return price


async def create_listing(
    session: AsyncSession,
    *,
    seller_id: uuid.UUID,
    property_id: uuid.UUID,
    units: int,
    price_per_unit: float,
    now: dt.datetime | None = None,
) -> dict:
    if units < 1:
        raise AppError("INVALID_UNITS", "You must list at least one unit.", status_code=422)
    price = _price(price_per_unit)

    # Lock the property row: serializes listing/reservation math against concurrent
    # listings (and against buys that change the ledger).
    prop = (
        await session.execute(select(Property).where(Property.id == property_id).with_for_update())
    ).scalar_one_or_none()
    if prop is None:
        raise AppError("NOT_FOUND", "Property not found", status_code=404)

    holding = await _net_holding(session, seller_id, property_id)
    if holding < 1:
        raise AppError("NOT_AN_OWNER", "You do not own units of this property.", status_code=422)
    reserved = await reserved_units(session, seller_id, property_id)
    if units > holding - reserved:
        raise AppError(
            "INSUFFICIENT_UNITS",
            "You do not have that many unreserved units to list.",
            status_code=422,
            details={"holding": holding, "already_listed": reserved, "requested": units},
        )

    sett = await settings_service.get_secondary_settings(session)
    await _check_lockup(session, sett, seller_id, property_id, now)
    _check_price_bounds(sett, prop.unit_price, price)

    listing = SecondaryListing(
        seller_id=seller_id,
        property_id=property_id,
        investment_id=None,
        units_for_sale=units,
        units_remaining=units,
        price_per_unit=price,
        status="active",
        # units the seller bought as a liquidity provider sell first, under its fees (0045)
        lp_units=min(units, await lp_units_free(session, seller_id, property_id)),
    )
    session.add(listing)
    await session.flush()
    await write_audit(
        session,
        action="secondary.listed",
        entity_type="secondary_listing",
        entity_id=str(listing.id),
        actor_id=seller_id,
        after={"property_id": str(property_id), "units": units, "price_per_unit": str(price)},
    )
    return _listing_result(listing, prop)


# --- a position on an installment plan (0034) -------------------------------- #
async def _nova_pledged(session: AsyncSession, plan_id: uuid.UUID) -> bool:
    """The plan was started with a Nova Sukuk certificate whose pledge is not released yet."""
    held = await session.scalar(
        select(func.count())
        .select_from(SukukCertificate)
        .where(SukukCertificate.plan_id == plan_id, SukukCertificate.status == "approved")
    )
    return bool(held)


_PLEDGED_MESSAGE = (
    "This plan was started with a Nova Sukuk certificate: its units are pledged to Nova "
    "Finance, so the position cannot be sold until Nova Finance releases them."
)


def _position_out(fig: dict, fee_pct: decimal.Decimal) -> dict:
    """A position's figures as the API gives them (money as strings). ``cash`` is what the
    buyer pays the seller now; the buyer then pays the schedule."""
    cash = fig["equity"]
    fee = _q(cash * fee_pct / _HUNDRED) if cash > 0 else decimal.Decimal("0.00")
    return {
        "plan_id": fig["plan_id"],
        "units": fig["units"],
        # 0042: the plan's units when the figures are for part of it
        "plan_units": fig.get("plan_units", fig["units"]),
        "vested_units": fig["vested_units"],
        "locked_price": str(fig["locked_price"]),
        "entry_price": str(fig["entry_price"]),
        "price": str(fig["price"]),
        "value": str(fig["value"]),
        "cost": str(fig["cost"]),
        "paid_principal": str(fig["paid_principal"]),
        "remaining_principal": str(fig["remaining_principal"]),
        "remaining_fees": str(fig["remaining_fees"]),
        "gain": str(fig["gain"]),
        "cash": str(cash),
        "resale_fee": str(fee),
        "total_now": str(_q(cash + fee)),
        "installments_left": fig["installments_left"],
        "overdue": fig["overdue"],
        "next_due": fig["next_due"],
        "schedule": installment_service.schedule_rows(fig["schedule"]),
    }


async def create_position_listing(
    session: AsyncSession,
    *,
    seller_id: uuid.UUID,
    plan_id: uuid.UUID,
    price_per_unit: float,
    units: int | None = None,
    now: dt.datetime | None = None,
) -> dict:
    """Offer a running installment plan for sale as one position, at a price per unit: all
    its units (``units`` empty), or some of them (0042). A buyer can take some of the units
    listed; each part they take becomes a plan of their own."""
    price = _price(price_per_unit)
    # lock order of the installment module: the plan's payments, the plan, then the property
    plan, payments = await installment_service._lock_plan_rows(session, plan_id)
    if plan is None or plan.investor_id != seller_id:
        raise AppError("NOT_FOUND", "Installment plan not found.", status_code=404)
    if plan.status != "active":
        tail = (
            " This plan is paid off: list its units like any others."
            if plan.status == "completed"
            else ""
        )
        raise AppError(
            "PLAN_NOT_RUNNING",
            "Only a plan that is running can be sold as a position." + tail,
            status_code=409,
        )
    prop = (
        await session.execute(
            select(Property).where(Property.id == plan.property_id).with_for_update()
        )
    ).scalar_one()
    if await _nova_pledged(session, plan.id):
        raise AppError("UNITS_PLEDGED", _PLEDGED_MESSAGE, status_code=409)
    already = await session.scalar(
        select(SecondaryListing.id).where(
            SecondaryListing.plan_id == plan.id, SecondaryListing.status == "active"
        )
    )
    if already is not None:
        raise AppError(
            "ALREADY_LISTED",
            "This position is already listed for sale. Cancel that listing to change its price.",
            status_code=409,
            details={"listing_id": str(already)},
        )

    units = plan.units_total if units is None else int(units)
    if not 1 <= units <= plan.units_total:
        raise AppError(
            "INVALID_UNITS",
            f"This plan has {plan.units_total} unit(s): list between 1 and {plan.units_total}.",
            status_code=422,
            details={"units_total": plan.units_total},
        )
    free = await installment_service.free_plan_units(session, plan)
    if units > free:
        raise AppError(
            "PLAN_UNITS_COMMITTED",
            f"You can list up to {free} unit(s) of this plan now: the rest are offered to a "
            "liquidity provider.",
            status_code=409,
            details={"free_units": free, "requested": units},
        )
    if units < plan.units_total:
        installment_service.require_no_overdue(payments)

    sett = await settings_service.get_secondary_settings(session)
    await _check_lockup(session, sett, seller_id, plan.property_id, now)
    _check_price_bounds(sett, prop.unit_price, price)
    entry = await installment_service.holder_entry(session, plan)
    fig = installment_service.part_figures(
        plan, payments, units, price, entry[1] if entry else None
    )
    if fig["equity"] <= 0:
        floor = _q(fig["remaining_principal"] / units)
        raise AppError(
            "PRICE_TOO_LOW",
            f"At {price} a unit the position is worth {fig['value']}, which does not cover the "
            f"{fig['remaining_principal']} still to pay on it. Ask more than {floor} a unit.",
            status_code=422,
            details={
                "remaining_principal": str(fig["remaining_principal"]),
                "minimum_price": str(floor),
            },
        )

    listing = SecondaryListing(
        seller_id=seller_id,
        property_id=plan.property_id,
        investment_id=None,
        plan_id=plan.id,
        units_for_sale=units,
        units_remaining=units,
        price_per_unit=price,
        status="active",
        # a plan the seller bought as a liquidity provider resells under its fees (0045)
        lp_units=units if await plan_bought_as_lp(session, seller_id, plan.id) else 0,
    )
    session.add(listing)
    await session.flush()
    await write_audit(
        session,
        action="secondary.position_listed",
        entity_type="secondary_listing",
        entity_id=str(listing.id),
        actor_id=seller_id,
        after={
            "plan_id": str(plan.id),
            "property_id": str(plan.property_id),
            "units": units,
            "plan_units": plan.units_total,
            "price_per_unit": str(price),
            "value": str(fig["value"]),
            "remaining_principal": str(fig["remaining_principal"]),
            "cash": str(fig["equity"]),
        },
    )
    fee_pct = decimal.Decimal(str(sett["resale_fee_pct"] or "0"))
    return _listing_result(listing, prop, _position_out(fig, fee_pct))


async def _buy_position(
    session: AsyncSession,
    *,
    listing: SecondaryListing,
    buyer_id: uuid.UUID,
    units: int,
    expected_cash: str | None,
    idempotency_key: str,
    expected_fee: str | None = None,
) -> dict:
    """A buyer takes an installment position: the whole plan (it becomes theirs), or (0042)
    some of its units, which become a plan of their own. The caller holds the listing row lock
    and has checked that the listing is active and not the buyer's own."""
    if units > listing.units_remaining:
        raise AppError(
            "INSUFFICIENT_UNITS",
            f"Only {listing.units_remaining} unit(s) of this plan are for sale.",
            status_code=409,
            details={"units_remaining": listing.units_remaining, "requested": units},
        )
    gone = AppError("LISTING_NOT_ACTIVE", "This position is no longer for sale.", status_code=409)
    assert listing.plan_id is not None
    plan, payments = await installment_service._lock_plan_rows(session, listing.plan_id)
    seller_id = listing.seller_id
    if plan is None or plan.status != "active" or plan.investor_id != seller_id:
        raise gone
    prop = (
        await session.execute(
            select(Property).where(Property.id == plan.property_id).with_for_update()
        )
    ).scalar_one()
    if await _nova_pledged(session, plan.id):
        raise AppError("UNITS_PLEDGED", _PLEDGED_MESSAGE, status_code=409)
    if units > plan.units_total:  # the listing outgrew the plan: a guard, not a path
        raise gone
    whole = units == plan.units_total
    if not whole:
        installment_service.require_no_overdue(payments, whose="seller")

    sett = await settings_service.get_secondary_settings(session)
    fee_pct = decimal.Decimal(str(sett["resale_fee_pct"] or "0"))
    # the plan's own figures (what a buyer is shown), not the seller's cost and gain; for part
    # of the plan, that part's share of them
    fig = installment_service.part_figures(plan, payments, units, listing.price_per_unit)
    cash = fig["equity"]
    if cash <= 0:  # the seller only ever pays the remainder down: a guard, not a path
        raise gone
    # the fees (0045) on the cash: a plan a provider bought through the LP market resells
    # under the provider's rules
    fees = _fees(sett, gross=cash, units=units, lp_units=units if listing.lp_units else 0)
    resale_fee, total_charged = fees.buyer_fee, fees.total_charged

    # The buyer agreed to amounts on their screen. The seller may have paid an installment
    # since (more to pay now, less to take over), or the resale fee may have been changed:
    # never charge an amount nobody confirmed.
    def _agreed(value: str | None) -> decimal.Decimal | None:
        try:
            return _q(decimal.Decimal(str(value))) if value is not None else None
        except (decimal.InvalidOperation, ValueError):
            return None

    if _agreed(expected_cash) != cash or (
        expected_fee is not None and _agreed(expected_fee) != resale_fee
    ):
        raise AppError(
            "POSITION_CHANGED",
            "The amounts of this position changed since you opened it. Review them and "
            "confirm again.",
            status_code=409,
            details={"position": _json_ready(_position_out(fig, fee_pct))},
        )
    vested = int((plan.vested_units if whole else fig["vested_units"]) or 0)
    if await _net_holding(session, seller_id, plan.property_id) < vested:
        # the ledger and the plan disagree: refuse rather than move units that are not there
        raise AppError(
            "INVALID_STATE",
            "This position cannot be sold right now. Please contact support.",
            status_code=409,
        )
    # the buyer holds the plan's units at the CURRENT platform management-fee rate (Decision 2)
    buyer_fee_rate = await settings_service.get_management_fee_pct(session)

    for uid in sorted([buyer_id, seller_id], key=str):
        await session.execute(select(Wallet).where(Wallet.user_id == uid).with_for_update())
    lines: list[tuple[TransactionType, decimal.Decimal, str | None]] = [
        (TransactionType.investment, cash, f"Installment position — {prop.title}")
    ]
    if resale_fee > 0:  # a fee of zero (the rate is 0, or it rounds to nothing) is no line
        lines.append((TransactionType.fee, resale_fee, "Resale fee (one-time)"))
    trade_id = uuid.uuid4()  # every wallet entry of this trade names the trade row below
    buyer_wallet = await wallet_service.debit(
        session,
        user_id=buyer_id,
        reference_id=listing.id,
        source_type="secondary_trade",
        source_id=trade_id,
        line_items=lines,
        actor_id=buyer_id,
    )
    buyer_wallet.total_invested = buyer_wallet.total_invested + cash
    await wallet_service.credit(
        session,
        user_id=seller_id,
        amount=cash,
        reference_id=listing.id,
        source_type="secondary_trade",
        source_id=trade_id,
        tx_type=TransactionType.secondary_sale,
        description=f"Installment position sold — {prop.title}",
        actor_id=buyer_id,
    )
    await _seller_fee_lines(session, seller_id, listing.id, trade_id, fees, prop.title, buyer_id)

    now = _utcnow()
    bought_plan = plan
    if not whole:
        # 0042: the part becomes the buyer's own plan; the seller's plan keeps the rest
        bought_plan, _ = await installment_service.split_plan(
            session,
            plan=plan,
            payments=payments,
            units=units,
            to_user_id=buyer_id,
            entry_price=listing.price_per_unit,
            ledger_price=listing.price_per_unit,
            reasons=("secondary_sale", "secondary_purchase"),
            source=("secondary_trade", trade_id),
            actor_id=buyer_id,
        )
    # The units vested so far change hands (Σ per property conserved); the rest vest to the
    # buyer as the buyer pays for them.
    if whole and vested > 0:
        session.add(
            OwnershipLedger(
                user_id=seller_id,
                property_id=plan.property_id,
                investment_id=None,
                units=-vested,
                unit_price=listing.price_per_unit,
                reason="secondary_sale",
                source_type="secondary_trade",
                source_id=trade_id,
            )
        )
        session.add(
            OwnershipLedger(
                user_id=buyer_id,
                property_id=plan.property_id,
                investment_id=None,
                units=vested,
                unit_price=listing.price_per_unit,
                reason="secondary_purchase",
                source_type="secondary_trade",
                source_id=trade_id,
                fee_rate=buyer_fee_rate,
            )
        )

    # The plan is the buyer's from here: the unpaid installments keep their dates and
    # amounts, are charged from the buyer's wallet and remind the buyer.
    if whole:
        plan.investor_id = buyer_id
        plan.management_fee_rate = buyer_fee_rate
        plan.holder_since = now
        plan.entry_price = listing.price_per_unit
        plan.updated_at = now
        for p in payments:
            if p.status != "paid":
                p.status = "scheduled"
                p.reminder_sent_at = None

    listing.units_remaining = listing.units_remaining - units
    if listing.units_remaining == 0:
        listing.status = "sold"
        listing.sold_at = now

    trade = SecondaryTrade(
        id=trade_id,
        listing_id=listing.id,
        property_id=plan.property_id,
        seller_id=seller_id,
        buyer_id=buyer_id,
        units=units,
        price_per_unit=listing.price_per_unit,
        gross=cash,
        resale_fee=resale_fee,
        total_charged=total_charged,
        seller_fee=fees.seller_fee,
        lp_units=fees.lp_units,
        lp_fee_share=fees.lp_fee_share,
        # the plan the buyer got: the seller's (whole), or the part's own (0042)
        plan_id=bought_plan.id,
        position_value=fig["value"],
        paid_principal=fig["paid_principal"],
        assumed_principal=fig["remaining_principal"],
        assumed_fees=fig["remaining_fees"],
        idempotency_key=idempotency_key,
    )
    session.add(trade)
    await session.flush()

    await write_audit(
        session,
        action="secondary.position_traded",
        entity_type="secondary_trade",
        entity_id=str(trade.id),
        actor_id=buyer_id,
        after={
            "listing_id": str(listing.id),
            "plan_id": str(bought_plan.id),
            "from_plan_id": str(plan.id),
            "property_id": str(plan.property_id),
            "seller_id": str(seller_id),
            "units": units,
            "whole": whole,
            "vested_units": vested,
            "price_per_unit": str(listing.price_per_unit),
            "position_value": str(fig["value"]),
            "paid_principal": str(fig["paid_principal"]),
            "assumed_principal": str(fig["remaining_principal"]),
            "cash": str(cash),
            "resale_fee": str(resale_fee),
            "total_charged": str(total_charged),
        },
    )
    left = fig["installments_left"]
    if whole:
        seller_msg = (
            f"You sold your installment position in {prop.title} ({units} unit(s)) "
            f"for {cash}. The buyer pays the remaining installments from now on."
        )
    else:
        seller_msg = (
            f"You sold {units} unit(s) of your installment plan in {prop.title} for {cash}. "
            f"Your plan keeps {plan.units_total} unit(s); each of its remaining installments "
            "is smaller by the part the buyer now pays."
        )
    await notification_service.notify(
        session,
        user_id=seller_id,
        type="secondary",
        title="Installment position sold" if whole else "Part of your installment plan sold",
        message=seller_msg,
        email_category="investment_updates",
    )
    next_due = f" The next one is due on {fig['next_due'].isoformat()}." if fig["next_due"] else ""
    await notification_service.notify(
        session,
        user_id=buyer_id,
        type="secondary",
        title="Installment position bought",
        message=(
            f"You took over an installment position in {prop.title}: {units} "
            f"unit(s), {vested} of them yours already. {left} installment(s) remain "
            f"({fig['remaining_principal']} plus fees), charged from your wallet on their "
            f"dates.{next_due} The plan and its schedule are in your dashboard."
        ),
        email_category="investment_updates",
    )
    return _trade_result(trade)


async def quote_position(
    session: AsyncSession, *, buyer_id: uuid.UUID, listing_id: uuid.UUID, units: int
) -> dict:
    """What buying ``units`` of a listed installment position comes to, before buying (0042):
    the cash to the seller, the resale fee, and the schedule the buyer would take over, at the
    part's amounts. Nothing is held."""
    listing = await session.get(SecondaryListing, listing_id)
    if listing is None or listing.plan_id is None:
        raise AppError("NOT_FOUND", "Listing not found", status_code=404)
    if listing.status != "active":
        raise AppError(
            "LISTING_NOT_ACTIVE", "This listing is no longer available.", status_code=409
        )
    if listing.seller_id == buyer_id:
        raise AppError(
            "CANNOT_BUY_OWN_LISTING", "You cannot buy your own listing.", status_code=409
        )
    plan = await session.get(InstallmentPlan, listing.plan_id)
    if plan is None or plan.status != "active" or plan.investor_id != listing.seller_id:
        raise AppError(
            "LISTING_NOT_ACTIVE", "This position is no longer for sale.", status_code=409
        )
    if not 1 <= units <= min(listing.units_remaining, plan.units_total):
        raise AppError(
            "INSUFFICIENT_UNITS",
            f"Choose between 1 and {listing.units_remaining} unit(s).",
            status_code=422,
            details={"units_remaining": listing.units_remaining, "requested": units},
        )
    payments = await installment_service._payments_for(session, plan.id)
    if units < plan.units_total:
        installment_service.require_no_overdue(payments, whose="seller")
    fig = installment_service.part_figures(plan, payments, units, listing.price_per_unit)
    out = _position_out(fig, await _fee_pct(session))
    out["listing_id"] = listing.id
    out["units_remaining"] = listing.units_remaining
    out["whole"] = units == plan.units_total
    return out


def _json_ready(position: dict) -> dict:
    """The position with its dates as text, for an error's details."""
    out = dict(position)
    out["plan_id"] = str(out["plan_id"])
    out["next_due"] = out["next_due"].isoformat() if out["next_due"] else None
    out["schedule"] = [{**row, "due_date": row["due_date"].isoformat()} for row in out["schedule"]]
    return out


async def cancel_listing(
    session: AsyncSession, *, seller_id: uuid.UUID, listing_id: uuid.UUID
) -> dict:
    listing = (
        await session.execute(
            select(SecondaryListing).where(SecondaryListing.id == listing_id).with_for_update()
        )
    ).scalar_one_or_none()
    if listing is None:
        raise AppError("NOT_FOUND", "Listing not found", status_code=404)
    if listing.seller_id != seller_id:
        raise AppError("FORBIDDEN", "You can only cancel your own listing.", status_code=403)
    if listing.status != "active":
        raise AppError("INVALID_STATE", "Only an active listing can be cancelled.", status_code=409)
    listing.status = "cancelled"
    listing.cancelled_at = _utcnow()
    await write_audit(
        session,
        action="secondary.cancelled",
        entity_type="secondary_listing",
        entity_id=str(listing.id),
        actor_id=seller_id,
    )
    return {"listing_id": listing.id, "status": listing.status}


# --- buy (atomic transfer) -------------------------------------------------- #
async def buy_listing(
    session: AsyncSession,
    *,
    buyer_id: uuid.UUID,
    listing_id: uuid.UUID,
    units: int,
    idempotency_key: str,
    expected_cash: str | None = None,
    expected_fee: str | None = None,
) -> dict:
    """Buy units off a listing. ``expected_cash`` and ``expected_fee`` are only for an
    installment position: what the buyer agreed to pay the seller, and the resale fee they
    were shown on top (see ``_buy_position``)."""
    if units < 1:
        raise AppError("INVALID_UNITS", "You must buy at least one unit.", status_code=422)

    # Idempotency-Key replay -> return the existing trade (no second purchase).
    existing = (
        await session.execute(
            select(SecondaryTrade).where(SecondaryTrade.idempotency_key == idempotency_key)
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.buyer_id != buyer_id:
            raise AppError(
                "IDEMPOTENCY_KEY_REUSED",
                "This request key was already used for another purchase.",
                status_code=409,
            )
        return _trade_result(existing)

    # Lock order #1: the listing row — serializes concurrent buyers (exactly one wins).
    listing = (
        await session.execute(
            select(SecondaryListing).where(SecondaryListing.id == listing_id).with_for_update()
        )
    ).scalar_one_or_none()
    if listing is None:
        raise AppError("NOT_FOUND", "Listing not found", status_code=404)
    if listing.status != "active":
        raise AppError(
            "LISTING_NOT_ACTIVE", "This listing is no longer available.", status_code=409
        )
    if listing.seller_id == buyer_id:
        raise AppError(
            "CANNOT_BUY_OWN_LISTING", "You cannot buy your own listing.", status_code=409
        )
    if listing.plan_id is not None:
        return await _buy_position(
            session,
            listing=listing,
            buyer_id=buyer_id,
            units=units,
            expected_cash=expected_cash,
            expected_fee=expected_fee,
            idempotency_key=idempotency_key,
        )
    if units > listing.units_remaining:
        raise AppError(
            "INSUFFICIENT_UNITS",
            "The listing does not have that many units remaining.",
            status_code=409,
            details={"units_remaining": listing.units_remaining, "requested": units},
        )

    seller_id = listing.seller_id
    property_id = listing.property_id

    # Lock order #2: the property row (freezes ownership/price reference).
    prop = (
        await session.execute(select(Property).where(Property.id == property_id).with_for_update())
    ).scalar_one_or_none()
    if prop is None:
        raise AppError("NOT_FOUND", "Property not found", status_code=404)

    sett = await settings_service.get_secondary_settings(session)
    # Decision 2: the buyer acquires units at the CURRENT platform management-fee rate.
    buyer_fee_rate = await settings_service.get_management_fee_pct(session)
    # the fees (0045): the buyer's on top, the seller's out of the proceeds; units a provider
    # bought through the LP market sell first, with no seller fee and a share of the buyer's
    lp_take = min(units, listing.lp_units - await _lp_units_sold(session, listing.id))
    fees = _fees(sett, gross=_q(listing.price_per_unit * units), units=units, lp_units=lp_take)
    gross, resale_fee, total_charged = fees.gross, fees.buyer_fee, fees.total_charged

    # Lock order #3: both wallets, sorted by user_id (deadlock-free). credit()/debit()
    # re-lock the same rows harmlessly inside this critical section.
    for uid in sorted([buyer_id, seller_id], key=str):
        await session.execute(select(Wallet).where(Wallet.user_id == uid).with_for_update())

    # Debit the buyer: gross (investment) + resale fee (fee). Over-balance -> 422 and
    # the whole purchase rolls back (listing + ledger untouched).
    lines: list[tuple[TransactionType, decimal.Decimal, str | None]] = [
        (TransactionType.investment, gross, f"Secondary purchase — {prop.title}")
    ]
    if resale_fee > 0:  # a resale fee set to zero is no line (the wallet refuses empty ones)
        lines.append((TransactionType.fee, resale_fee, "Resale fee (one-time)"))
    trade_id = uuid.uuid4()  # every wallet entry of this trade names the trade row below
    buyer_wallet = await wallet_service.debit(
        session,
        user_id=buyer_id,
        reference_id=listing.id,
        source_type="secondary_trade",
        source_id=trade_id,
        line_items=lines,
        actor_id=buyer_id,
    )
    buyer_wallet.total_invested = buyer_wallet.total_invested + gross

    # The seller is credited the gross, then pays the seller fee and gets a provider's share.
    await wallet_service.credit(
        session,
        user_id=seller_id,
        amount=gross,
        reference_id=listing.id,
        source_type="secondary_trade",
        source_id=trade_id,
        tx_type=TransactionType.secondary_sale,
        description=f"Secondary sale — {prop.title}",
        actor_id=buyer_id,
    )
    await _seller_fee_lines(session, seller_id, listing.id, trade_id, fees, prop.title, buyer_id)

    # Move ownership: seller -units, buyer +units (Σ per property conserved).
    session.add(
        OwnershipLedger(
            user_id=seller_id,
            property_id=property_id,
            investment_id=None,
            units=-units,
            unit_price=listing.price_per_unit,
            reason="secondary_sale",
            source_type="secondary_trade",
            source_id=trade_id,
        )
    )
    session.add(
        OwnershipLedger(
            user_id=buyer_id,
            property_id=property_id,
            investment_id=None,
            units=units,
            unit_price=listing.price_per_unit,
            reason="secondary_purchase",
            source_type="secondary_trade",
            source_id=trade_id,
            fee_rate=buyer_fee_rate,  # Decision 2: platform rate at acquisition
        )
    )

    # Decrement the live counter; flip to sold on the last unit (DB CHECK >= 0 backstop).
    listing.units_remaining -= units
    if listing.units_remaining == 0:
        listing.status = "sold"
        listing.sold_at = _utcnow()

    trade = SecondaryTrade(
        id=trade_id,
        listing_id=listing.id,
        property_id=property_id,
        seller_id=seller_id,
        buyer_id=buyer_id,
        units=units,
        price_per_unit=listing.price_per_unit,
        gross=gross,
        resale_fee=resale_fee,
        total_charged=total_charged,
        seller_fee=fees.seller_fee,
        lp_units=fees.lp_units,
        lp_fee_share=fees.lp_fee_share,
        idempotency_key=idempotency_key,
    )
    session.add(trade)
    await session.flush()

    await write_audit(
        session,
        action="secondary.traded",
        entity_type="secondary_trade",
        entity_id=str(trade.id),
        actor_id=buyer_id,
        after={
            "listing_id": str(listing.id),
            "property_id": str(property_id),
            "seller_id": str(seller_id),
            "units": units,
            "gross": str(gross),
            "resale_fee": str(resale_fee),
            "total_charged": str(total_charged),
        },
    )
    await notification_service.notify(
        session,
        user_id=seller_id,
        type="secondary",
        title="Units sold",
        message=f"You sold {units} unit(s) of {prop.title} for {gross}.",
    )
    await notification_service.notify(
        session,
        user_id=buyer_id,
        type="secondary",
        title="Units purchased",
        message=f"You bought {units} unit(s) of {prop.title}.",
    )
    return _trade_result(trade)


# --- reads ------------------------------------------------------------------ #
async def _position_of(
    session: AsyncSession,
    listing: SecondaryListing,
    fee_pct: decimal.Decimal,
    *,
    for_seller: bool = False,
) -> dict | None:
    """The position a listing offers, at the listing's price (None for a listing of ordinary
    units, and for one whose plan is no longer the seller's running plan).

    The market shows the PLAN's figures: what has been paid on it and the price change since
    it started, which is all a buyer needs (cash = paid + that change). What the seller paid
    for the position, if they bought it themselves, is theirs alone (``for_seller``)."""
    if listing.plan_id is None:
        return None
    plan = await session.get(InstallmentPlan, listing.plan_id)
    if plan is None or plan.status != "active" or plan.investor_id != listing.seller_id:
        return None
    payments = await installment_service._payments_for(session, plan.id)
    units = min(listing.units_remaining, plan.units_total)
    if units < 1:
        return None
    entry = await installment_service.holder_entry(session, plan) if for_seller else None
    # the units still for sale (0042: a listing can offer part of the plan, and be bought in parts)
    fig = installment_service.part_figures(
        plan, payments, units, listing.price_per_unit, entry[1] if entry else None
    )
    return _position_out(fig, fee_pct)


async def _fee_pct(session: AsyncSession) -> decimal.Decimal:
    sett = await settings_service.get_secondary_settings(session)
    return decimal.Decimal(str(sett["resale_fee_pct"] or "0"))


async def list_active_listings(
    session: AsyncSession, *, property_id: uuid.UUID | None = None
) -> list[dict]:
    stmt = (
        select(SecondaryListing, Property)
        .join(Property, SecondaryListing.property_id == Property.id)
        .where(SecondaryListing.status == "active", SecondaryListing.units_remaining > 0)
        .order_by(SecondaryListing.created_at.desc())
    )
    if property_id is not None:
        stmt = stmt.where(SecondaryListing.property_id == property_id)
    rows = (await session.execute(stmt)).all()
    fee_pct = await _fee_pct(session)
    out: list[dict] = []
    for listing, prop in rows:
        position = await _position_of(session, listing, fee_pct)
        if listing.plan_id is not None and position is None:
            continue  # its plan was paid off or changed hands: nothing left to buy here
        out.append(_listing_result(listing, prop, position))
    return out


async def list_my_listings(session: AsyncSession, seller_id: uuid.UUID) -> list[dict]:
    rows = (
        await session.execute(
            select(SecondaryListing, Property)
            .join(Property, SecondaryListing.property_id == Property.id)
            .where(SecondaryListing.seller_id == seller_id)
            .order_by(SecondaryListing.created_at.desc())
        )
    ).all()
    fee_pct = await _fee_pct(session)
    # what each position that was sold brought its seller
    sold_for = dict(
        (
            await session.execute(
                select(SecondaryTrade.listing_id, func.sum(SecondaryTrade.gross))
                .where(SecondaryTrade.seller_id == seller_id, SecondaryTrade.plan_id.is_not(None))
                .group_by(SecondaryTrade.listing_id)
            )
        ).all()
    )
    # 0045: what the seller gets, after the seller fee (and a provider's share): the trades'
    # own figures for what sold, today's rates for what is still listed
    sett = await settings_service.get_secondary_settings(session)
    sold_fees = {
        lid: (fee, share)
        for lid, fee, share in (
            await session.execute(
                select(
                    SecondaryTrade.listing_id,
                    func.sum(SecondaryTrade.seller_fee),
                    func.sum(SecondaryTrade.lp_fee_share),
                )
                .where(SecondaryTrade.seller_id == seller_id)
                .group_by(SecondaryTrade.listing_id)
            )
        ).all()
    }
    out: list[dict] = []
    for listing, prop in rows:
        position = (
            await _position_of(session, listing, fee_pct, for_seller=True)
            if listing.status == "active"
            else None
        )
        row = _listing_result(listing, prop, position)
        if listing.plan_id is not None and listing.id in sold_for and listing.status != "active":
            row["cash"] = str(sold_for[listing.id])
        if listing.plan_id is not None and listing.id in sold_for:
            row["sold_cash"] = str(sold_for[listing.id])
        if listing.status == "active":
            base = (
                _q(decimal.Decimal(str(row["cash"])))
                if row.get("cash") is not None
                else _q(listing.price_per_unit * listing.units_for_sale)
            )
            est = _fees(
                sett,
                gross=base,
                units=listing.units_for_sale,
                lp_units=listing.lp_units,
            )
            row["seller_fee"], row["seller_net"] = str(est.seller_fee), str(est.seller_net)
        elif listing.id in sold_fees:
            fee, share = sold_fees[listing.id]
            base = (
                decimal.Decimal(str(row["cash"]))
                if row.get("cash") is not None
                else _q(listing.price_per_unit * (listing.units_for_sale - listing.units_remaining))
            )
            row["seller_fee"] = str(_q(decimal.Decimal(fee or 0)))
            row["seller_net"] = str(
                _q(base - decimal.Decimal(fee or 0) + decimal.Decimal(share or 0))
            )
        out.append(row)
    return out


async def position_block(
    session: AsyncSession, plan: InstallmentPlan, listing_id: uuid.UUID | None
) -> tuple[str | None, dt.datetime | None]:
    """What stands in the way of listing a running plan now, and until when: ``pledged`` (its
    units back a Nova Sukuk certificate), ``lockup`` (the resale lock-up, with its end) or
    ``listed`` (it is already for sale). (None, None) = it can be listed."""
    if await _nova_pledged(session, plan.id):
        return "pledged", None
    unlock = await lockup_until(session, plan.investor_id, plan.property_id)
    if unlock is not None:
        return "lockup", unlock
    return ("listed", None) if listing_id is not None else (None, None)


async def my_positions(session: AsyncSession, user_id: uuid.UUID) -> list[dict]:
    """The caller's running installment plans as positions they could sell, valued at each
    property's current unit price: what a buyer would pay them, what the buyer would take
    over, and what stands in the way (a Nova pledge, a lock-up, an existing listing)."""
    plans = (
        (
            await session.execute(
                select(InstallmentPlan)
                .where(InstallmentPlan.investor_id == user_id, InstallmentPlan.status == "active")
                .order_by(InstallmentPlan.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    fee_pct = await _fee_pct(session)
    out: list[dict] = []
    for plan in plans:
        prop = await session.get(Property, plan.property_id)
        if prop is None:
            continue
        payments = await installment_service._payments_for(session, plan.id)
        fig = await installment_service.holder_position(session, plan, payments, prop.unit_price)
        listing_id = await installment_service._active_listing_id(session, plan.id)
        blocked, unlock = await position_block(session, plan, listing_id)
        committed = await installment_service.committed_units(session, plan.id)
        overdue = installment_service.overdue_payments(payments)
        out.append(
            {
                **_position_out(fig, fee_pct),
                # 0042: part of the plan can be sold or sent: how many units are free now
                "free_units": max(0, plan.units_total - committed["listed"] - committed["lp_exit"]),
                "listed_units": committed["listed"],
                "lp_exit_units": committed["lp_exit"],
                "overdue_amount": str(
                    _q(sum((p.total_amount for p in overdue), decimal.Decimal("0")))
                ),
                "property_id": str(plan.property_id),
                "property_title": prop.title,
                "property_location": prop.location,
                "unit_price": str(_q(prop.unit_price)),
                "listing_id": listing_id,
                "blocked": blocked,
                "lockup_until": unlock,
                # bought as a liquidity provider: resold with no seller fee (0045)
                "bought_as_lp": await plan_bought_as_lp(session, user_id, plan.id),
            }
        )
    return out


async def _average_cost(
    session: AsyncSession, user_id: uuid.UUID, property_id: uuid.UUID
) -> decimal.Decimal | None:
    """What the units held now cost per unit, on average (each acquisition at its own price;
    a disposal takes units out at the average so far). None when nothing is held."""
    rows = (
        await session.execute(
            select(OwnershipLedger.units, OwnershipLedger.unit_price)
            .where(OwnershipLedger.user_id == user_id, OwnershipLedger.property_id == property_id)
            .order_by(OwnershipLedger.created_at, OwnershipLedger.id)
        )
    ).all()
    units = 0
    cost = decimal.Decimal("0")
    for moved, price in rows:
        if moved > 0:
            units += moved
            cost += decimal.Decimal(price) * moved
        elif units > 0:
            taken = min(-moved, units)
            cost -= cost / units * taken
            units -= taken
    return _q(cost / units) if units > 0 else None


async def my_holdings(session: AsyncSession, user_id: uuid.UUID) -> list[dict]:
    """The caller's net unit holdings per property (source of truth: ownership_ledger),
    minus the units already reserved in their active listings (sellable units), with the
    property's price now, at launch and what the holding cost."""
    rows = (
        await session.execute(
            select(
                OwnershipLedger.property_id,
                func.coalesce(func.sum(OwnershipLedger.units), 0),
                Property.title,
                Property.unit_price,
                Property.location,
                Property.total_units,
            )
            .join(Property, OwnershipLedger.property_id == Property.id)
            .where(OwnershipLedger.user_id == user_id)
            .group_by(
                OwnershipLedger.property_id,
                Property.title,
                Property.unit_price,
                Property.location,
                Property.total_units,
            )
        )
    ).all()
    held_rows = [r for r in rows if int(r[1] or 0) > 0]
    prices = await price_service.summaries(session, [r[0] for r in held_rows])
    out: list[dict] = []
    for pid, units, title, unit_price, location, total_units in held_rows:
        held = int(units or 0)
        held_back = await reservation_breakdown(session, user_id, pid)
        reserved = sum(held_back.values())
        pledged = held_back["pledged"]
        price = prices.get(pid, {})
        launch = decimal.Decimal(price.get("launch_price", unit_price))
        average = await _average_cost(session, user_id, pid)
        share = certificate_service.ownership_pct(held, int(total_units or 0))
        out.append(
            {
                "property_id": str(pid),
                "title": title,
                "location": location,
                "units": held,
                # the share of the property, written as on the certificate (None: no unit count)
                "ownership_pct": None if share == "-" else share,
                "listed_units": reserved - pledged,
                "pledged_units": pledged,
                "sellable_units": max(0, held - reserved),
                # of those, units bought as a liquidity provider: they sell first, with no
                # seller fee and a share of the buyer's fee (0045)
                "lp_units": min(
                    max(0, held - reserved), await lp_units_free(session, user_id, pid)
                ),
                "unit_price": str(unit_price),
                "held_back": held_back,
                # units vested under a running installment plan: sold with the plan, as a
                # position (see my_positions), never one by one
                "plan_units": held_back["installment_plan"],
                "launch_price": str(_q(launch)),
                "price_change_pct": str(price_service.change_pct(launch, unit_price)),
                "price_updated_at": price.get("updated_at"),
                "average_cost": str(average) if average is not None else None,
            }
        )
    return out


# --- helpers ---------------------------------------------------------------- #
def _listing_result(
    listing: SecondaryListing, prop: Property | None, position: dict | None = None
) -> dict:
    return {
        "listing_id": listing.id,
        # an installment plan position: the whole plan or (0042) some of its units; a buyer
        # can take some of the units still listed
        "plan_id": listing.plan_id,
        "position": position,
        # a position: what the buyer pays the seller (its price is per unit, but the sale is
        # not units x price); once sold, what it was sold for
        "cash": position["cash"] if position else None,
        "property_id": str(listing.property_id) if listing.property_id else None,
        "property_title": prop.title if prop else None,
        "property_location": prop.location if prop else None,
        "seller_id": str(listing.seller_id),
        "units_for_sale": listing.units_for_sale,
        "units_remaining": listing.units_remaining,
        "price_per_unit": str(listing.price_per_unit),
        "unit_price_ref": str(prop.unit_price) if prop else None,
        "status": listing.status,
        # units sold under a liquidity provider's fees (0045)
        "lp_units": listing.lp_units or 0,
        "created_at": listing.created_at.isoformat() if listing.created_at else None,
    }


def _trade_result(trade: SecondaryTrade) -> dict:
    return {
        "trade_id": trade.id,
        "listing_id": trade.listing_id,
        "property_id": str(trade.property_id),
        "units": trade.units,
        "price_per_unit": str(trade.price_per_unit),
        "gross": str(trade.gross),
        "resale_fee": str(trade.resale_fee),
        "total_charged": str(trade.total_charged),
        # 0045: the seller's fee, and a provider-seller's share of the buyer's fee
        "seller_fee": _money(trade.seller_fee),
        "lp_fee_share": _money(trade.lp_fee_share),
        "created_at": trade.created_at.isoformat() if trade.created_at else None,
        # the sale of an installment position: ``gross`` is the cash paid to the seller
        "plan_id": trade.plan_id,
        "position_value": _str(trade.position_value),
        "paid_principal": _str(trade.paid_principal),
        "assumed_principal": _str(trade.assumed_principal),
        "assumed_fees": _str(trade.assumed_fees),
    }


def _str(value: decimal.Decimal | None) -> str | None:
    return str(value) if value is not None else None


# --- market fees (0045, client 2026-11-18) ------------------------------------------------ #
def _fees(
    sett: dict, *, gross: decimal.Decimal, units: int, lp_units: int
) -> market_fees.SecondaryFees:
    return market_fees.secondary_fees(
        gross=gross,
        units=units,
        lp_units=lp_units,
        buyer_pct=decimal.Decimal(str(sett["resale_fee_pct"] or "0")),
        seller_pct=decimal.Decimal(str(sett.get("seller_fee_pct") or "0")),
        share_pct=decimal.Decimal(str(sett.get("lp_fee_share_pct") or "0")),
    )


async def _seller_fee_lines(
    session: AsyncSession,
    seller_id: uuid.UUID,
    listing_id: uuid.UUID,
    trade_id: uuid.UUID,
    fees: market_fees.SecondaryFees,
    title: str,
    actor_id: uuid.UUID,
) -> None:
    """The seller pays the seller fee out of the proceeds; a provider reselling its LP-market
    units gets its share of the buyer's fee instead (once, with the trade)."""
    if fees.seller_fee > 0:
        await wallet_service.debit(
            session,
            user_id=seller_id,
            reference_id=listing_id,
            source_type="secondary_trade",
            source_id=trade_id,
            line_items=[(TransactionType.fee, fees.seller_fee, f"Seller fee — {title}")],
            actor_id=actor_id,
        )
    if fees.lp_fee_share > 0:
        await wallet_service.credit(
            session,
            user_id=seller_id,
            amount=fees.lp_fee_share,
            reference_id=listing_id,
            source_type="secondary_trade",
            source_id=trade_id,
            tx_type=TransactionType.lp_fee_share,
            description=f"Your share of the buyer's fee (liquidity provider) — {title}",
            actor_id=actor_id,
        )


async def _lp_units_sold(session: AsyncSession, listing_id: uuid.UUID) -> int:
    return int(
        await session.scalar(
            select(func.coalesce(func.sum(SecondaryTrade.lp_units), 0)).where(
                SecondaryTrade.listing_id == listing_id
            )
        )
        or 0
    )


async def lp_units_free(session: AsyncSession, user_id: uuid.UUID, property_id: uuid.UUID) -> int:
    """Units of this property the user bought as a liquidity provider through the LP market
    and has not yet sold or listed on the secondary market (they sell first, under the
    provider's fees). Never more than the units the user holds now."""
    from app.models.liquidity import LpPosition

    bought = int(
        await session.scalar(
            select(func.coalesce(func.sum(LpPosition.units), 0)).where(
                LpPosition.lp_user_id == user_id,
                LpPosition.property_id == property_id,
                LpPosition.plan_id.is_(None),
            )
        )
        or 0
    )
    sold = int(
        await session.scalar(
            select(func.coalesce(func.sum(SecondaryTrade.lp_units), 0)).where(
                SecondaryTrade.seller_id == user_id,
                SecondaryTrade.property_id == property_id,
                SecondaryTrade.plan_id.is_(None),
            )
        )
        or 0
    )
    listings = (
        await session.execute(
            select(SecondaryListing.id, SecondaryListing.lp_units).where(
                SecondaryListing.seller_id == user_id,
                SecondaryListing.property_id == property_id,
                SecondaryListing.status == "active",
                SecondaryListing.plan_id.is_(None),
                SecondaryListing.lp_units > 0,
            )
        )
    ).all()
    listed = 0
    for lid, lp in listings:
        listed += max(0, int(lp) - await _lp_units_sold(session, lid))
    holding = await _net_holding(session, user_id, property_id)
    return max(0, min(bought - sold - listed, holding))


async def plan_bought_as_lp(session: AsyncSession, user_id: uuid.UUID, plan_id: uuid.UUID) -> bool:
    """Did the user get this installment plan as a liquidity provider (LP market)?"""
    from app.models.liquidity import LpPosition

    return bool(
        await session.scalar(
            select(func.count()).where(
                LpPosition.lp_user_id == user_id, LpPosition.plan_id == plan_id
            )
        )
    )


def _money(value: decimal.Decimal | None) -> str:
    """A fee as cents, zero included ("0.00", never "0")."""
    return str(_q(decimal.Decimal(value or 0)))
