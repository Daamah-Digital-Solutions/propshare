"""The event behind a money or unit movement (Control Center DF-03 / DF-04).

Every wallet entry (``transactions``) and every unit movement (``ownership_ledger``) names
the one event that caused it: ``source_type`` (a key below) and ``source_id`` (that row's
id). ``reference_id`` / ``ref_id`` keep their older meanings (for some flows they point at a
listing, a plan, a group or a property, shared by several rows); the pair always names the
exact event, so a report can follow any movement back to it.
"""

from __future__ import annotations

SOURCES: dict[str, str] = {
    # source_type -> its table
    "payment": "payments",  # card / crypto / bank deposits, refunds of a purchase payment
    "investment": "investments",  # a purchase paid from the wallet
    "installment_payment": "installment_payments",  # an installment paid from the wallet
    "ownership_ledger": "ownership_ledger",  # a reinvestment (no investments row exists)
    "secondary_trade": "secondary_trades",  # a secondary-market trade
    "lp_position": "lp_positions",  # a liquidity-provider buyback
    "transfer": "transfers",  # a person-to-person transfer
    "scheduled_gift": "scheduled_gifts",  # a gift's escrow, fee, payout or refund
    "family_transfer": "family_transfers",  # the fee of a family unit transfer
    "family_return_allocation": "family_return_allocations",  # an allocation to a member
    "family_member": "family_members",  # returns released to a member on verification
    "estate_transfer": "estate_transfers",  # a share paid to a beneficiary
    "withdrawal": "withdrawals",  # the hold and its release
    "broker_commission": "broker_commissions",  # a referral commission
    "distribution_item": "distribution_items",  # a return paid to an investor
}

# the sources a unit movement can have (DF-04, migration 0053). A reinvestment has no event
# row of its own: its ledger row names itself.
UNIT_SOURCES: frozenset[str] = frozenset(
    {
        "investment",
        "installment_payment",
        "ownership_ledger",
        "secondary_trade",
        "lp_position",
        "transfer",
        "scheduled_gift",
        "family_transfer",
        "estate_transfer",
    }
)
