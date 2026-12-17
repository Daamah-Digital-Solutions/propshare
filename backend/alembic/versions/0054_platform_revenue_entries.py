"""0054 — the platform's revenue, one line per fee event (Control Center DF-05).

``platform_revenue_entries`` is a view: every line is a fee the platform earned (positive) or
a part of one it gave away (negative), named by the event it came from; a line is unique by
``fee_kind`` + ``entry_key``. It is read from the
records that already hold the money (``transactions`` with their 0052 sources, and the fee
fields of payments made outside the wallet), so the payment paths are not touched (owner's
decision L-06) and the view can never drift from them. Customer money (deposits, purchases,
returns, withdrawals) never appears here.

Revenue (+):
  * a fee charged to a wallet: every ``transactions`` row of type ``fee`` (purchase,
    installment, secondary market buyer / seller, liquidity, transfer, gift, family transfer);
    an older fee row whose source 0052 could not tell is ``other_fee``;
  * the purchase fee of a purchase paid by card / crypto / Pronova / Nova Sukuk
    (``investments.platform_fee_amount``: there is no wallet row);
  * the installment fee of a down payment paid outside the wallet
    (``installment_payments.fee_amount``, seq 0, plan not paid from the wallet);
  * the instant-withdrawal fee of a completed withdrawal (``withdrawals.fee``);
  * the management fee kept from a completed distribution (``distribution_items``).
Given away (−):
  * a broker's referral commission (``broker_commissions``);
  * a liquidity provider's share of a market fee (``transactions`` of type ``lp_fee_share``);
  * a transfer fee given back when the transfer was cancelled / expired (it is credited back
    inside the ``transfer`` entry, so it is taken out here).
Promotions the platform bore (−), shown apart from the fees (``revenue_service`` gives the
net before and after them):
  * the Pronova discount on a purchase (``fee_settings_snapshot.pronova_discount_amount``) or on
    an installment plan that started (``installment_plans.discount_amount``; a split shares it
    out and keeps the total);
  * a crypto payment accepted a hair short (``payments.amount - amount_captured`` on a purchase
    or plan that went through; when part of it was first credited to the wallet, the captured
    amount includes that part, so the shortfall can read low, never high);
  * the reinvestment discount: the units' value at the unit price less what the wallet paid.
    A family reinvestment is left out until B-16 (it debits the whole amount) is fixed.
Notes: the instant-withdrawal fee covers the payout provider's cost, so it is gross, not
margin. A down payment's fee line names the plan's current holder (a plan sold or split moves
it), never changing the total or the property.
"""

from __future__ import annotations

from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None

# the property of a wallet fee row, through its source
_FEE_PROPERTY = """
    CASE t.source_type
      WHEN 'investment' THEN (SELECT x.property_id FROM investments x WHERE x.id = t.source_id)
      WHEN 'installment_payment' THEN (
        SELECT p.property_id FROM installment_payments x
          JOIN installment_plans p ON p.id = x.plan_id WHERE x.id = t.source_id)
      WHEN 'secondary_trade' THEN
        (SELECT x.property_id FROM secondary_trades x WHERE x.id = t.source_id)
      WHEN 'lp_position' THEN (SELECT x.property_id FROM lp_positions x WHERE x.id = t.source_id)
      WHEN 'transfer' THEN (SELECT x.property_id FROM transfers x WHERE x.id = t.source_id)
      WHEN 'scheduled_gift' THEN
        (SELECT x.property_id FROM scheduled_gifts x WHERE x.id = t.source_id)
      WHEN 'family_transfer' THEN
        (SELECT x.property_id FROM family_transfers x WHERE x.id = t.source_id)
    END
"""

VIEW = f"""
CREATE VIEW platform_revenue_entries AS
SELECT t.id AS entry_key,
       CASE t.source_type
         WHEN 'investment' THEN 'purchase_fee'
         WHEN 'installment_payment' THEN 'installment_fee'
         WHEN 'secondary_trade' THEN 'secondary_market_fee'
         WHEN 'lp_position' THEN 'liquidity_fee'
         WHEN 'transfer' THEN 'transfer_fee'
         WHEN 'scheduled_gift' THEN 'gift_fee'
         WHEN 'family_transfer' THEN 'family_transfer_fee'
         ELSE 'other_fee'
       END AS fee_kind,
       -t.amount AS amount,
       t.source_type, t.source_id, t.user_id,
       {_FEE_PROPERTY} AS property_id,
       t.id AS transaction_id,
       t.created_at AS occurred_at
  FROM transactions t
 WHERE t.type = 'fee'

UNION ALL
SELECT i.id, 'purchase_fee', i.platform_fee_amount, 'investment', i.id, i.user_id,
       i.property_id, NULL, coalesce(i.confirmed_at, i.updated_at)
  FROM investments i
 WHERE i.status IN ('confirmed', 'active', 'completed') AND i.platform_fee_amount > 0
   AND NOT EXISTS (SELECT 1 FROM transactions t
                    WHERE t.reference_id = i.id AND t.type IN ('investment', 'fee'))

UNION ALL
SELECT x.id, 'installment_fee', x.fee_amount, 'installment_payment', x.id, p.investor_id,
       p.property_id, NULL, x.paid_at
  FROM installment_payments x
  JOIN installment_plans p ON p.id = x.plan_id
 WHERE x.status = 'paid' AND x.seq = 0 AND x.fee_amount > 0
   AND coalesce(p.payment_method, 'wallet') <> 'wallet'

UNION ALL
SELECT w.id, 'withdrawal_fee', w.fee, 'withdrawal', w.id, w.user_id, NULL, NULL,
       coalesce(w.completed_at, w.updated_at)
  FROM withdrawals w
 WHERE w.status = 'completed' AND w.fee > 0

UNION ALL
SELECT di.id, 'management_fee', di.management_fee, 'distribution_item', di.id, di.user_id,
       d.property_id, di.transaction_id, coalesce(d.completed_at, d.created_at)
  FROM distribution_items di
  JOIN distributions d ON d.id = di.distribution_id
 WHERE d.status = 'completed' AND di.management_fee > 0

UNION ALL
SELECT bc.id, 'broker_commission', -bc.commission_amount, 'broker_commission', bc.id,
       bc.broker_id,
       coalesce(
         (SELECT x.property_id FROM investments x WHERE x.id = bc.revenue_event_id),
         (SELECT p.property_id FROM installment_payments x
            JOIN installment_plans p ON p.id = x.plan_id WHERE x.id = bc.revenue_event_id),
         (SELECT d.property_id FROM distribution_items x
            JOIN distributions d ON d.id = x.distribution_id WHERE x.id = bc.revenue_event_id)),
       bc.transaction_id, bc.created_at
  FROM broker_commissions bc

UNION ALL
SELECT t.id, 'lp_fee_share', -t.amount, t.source_type, t.source_id, t.user_id,
       {_FEE_PROPERTY}, t.id, t.created_at
  FROM transactions t
 WHERE t.type = 'lp_fee_share'

UNION ALL
SELECT t.id, 'transfer_fee_refund', -tr.fee, 'transfer', tr.id, tr.sender_id, tr.property_id,
       t.id, t.created_at
  FROM transfers tr
  JOIN transactions t ON t.reference_id = tr.id AND t.user_id = tr.sender_id
   AND t.type = 'transfer' AND t.amount > 0
 WHERE tr.fee > 0

UNION ALL
SELECT i.id, 'pronova_discount',
       -CAST(i.fee_settings_snapshot ->> 'pronova_discount_amount' AS numeric),
       'investment', i.id, i.user_id, i.property_id, NULL, coalesce(i.confirmed_at, i.updated_at)
  FROM investments i
 WHERE i.status IN ('confirmed', 'active', 'completed')
   AND CAST(coalesce(i.fee_settings_snapshot ->> 'pronova_discount_amount', '0') AS numeric) > 0

UNION ALL
SELECT p.id, 'pronova_discount', -p.discount_amount, 'installment_plan', p.id, p.investor_id,
       p.property_id, NULL,
       -- dated by its down payment: a split copies that date, so a period total never moves
       coalesce((SELECT x.paid_at FROM installment_payments x
                  WHERE x.plan_id = p.id AND x.seq = 0), p.created_at)
  FROM installment_plans p
 WHERE p.status IN ('active', 'completed') AND p.discount_amount > 0

UNION ALL
SELECT pay.id, 'crypto_shortfall', pay.amount_captured - pay.amount, 'payment', pay.id,
       pay.user_id,
       coalesce(i.property_id, pl.property_id), NULL, pay.updated_at
  FROM payments pay
  LEFT JOIN investments i ON pay.purpose = 'investment' AND i.id = pay.related_investment_id
       AND i.status IN ('confirmed', 'active', 'completed')
  LEFT JOIN installment_plans pl ON pay.purpose = 'installment' AND pl.id = pay.related_plan_id
       AND pl.status IN ('active', 'completed')
 WHERE pay.status = 'succeeded' AND pay.amount_captured < pay.amount
   AND (i.id IS NOT NULL OR pl.id IS NOT NULL)

UNION ALL
SELECT l.id, 'reinvest_discount', -(l.units * l.unit_price + t.amount), 'ownership_ledger',
       l.id, l.user_id, l.property_id, t.id, l.created_at
  FROM ownership_ledger l
  JOIN transactions t ON t.source_type = 'ownership_ledger' AND t.source_id = l.id
   AND t.type = 'investment'
 WHERE l.reason = 'reinvest' AND l.units * l.unit_price + t.amount > 0
"""


def upgrade() -> None:
    op.execute(VIEW)


def downgrade() -> None:
    op.execute("DROP VIEW platform_revenue_entries")
