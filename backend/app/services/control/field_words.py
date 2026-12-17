"""S-50 (P5-6): what each column of each report means and where its value comes from. Read by
the data dictionary (dictionary.py); a test holds every report column to an entry here."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    meaning: str
    source: str  # the table.column it is read from, or the tables it is worked out from


COLUMNS: dict[str, dict[str, Field]] = {
    "R-01": {
        "Account id": Field(
            meaning="The account's unique id.",
            source="users.id",
        ),
        "Name": Field(
            meaning="The account holder's full name, masked for a role that does not see personal data.",  # noqa: E501
            source="users.full_name",
        ),
        "Email": Field(
            meaning="The account's sign-in email, masked for a role that does not see personal data.",  # noqa: E501
            source="users.email",
        ),
        "Phone": Field(
            meaning="The phone number on the account, masked for a role that does not see personal data; empty when none is recorded.",  # noqa: E501
            source="users.phone",
        ),
        "Country of residence": Field(
            meaning="The country of residence the person gave, as a two-letter code; empty when not recorded, never guessed.",  # noqa: E501
            source="users.country_of_residence",
        ),
        "Identity check": Field(
            meaning="Where the identity check stands: Verified, Submitted, Rejected, Not started, or No check when no verification was ever opened.",  # noqa: E501
            source="kyc_verifications.status",
        ),
        "Signed up through": Field(
            meaning="How the account was opened: Email, Google, Apple or Opened by staff; empty when not recorded.",  # noqa: E501
            source="users.signup_source",
        ),
        "Broker": Field(
            meaning="The broker whose code the investor signed up with (name, email and id); empty when not referred.",  # noqa: E501
            source="broker_referrals.broker_id, users.full_name, users.email",
        ),
        "Joined (UTC)": Field(
            meaning="When the account was created.",
            source="users.created_at",
        ),
        "Closed": Field(
            meaning="Yes when the account is closed.",
            source="users.closed_at",
        ),
        "Test": Field(
            meaning="Yes when the account is marked as a test account, left out of every figure unless asked for.",  # noqa: E501
            source="users.is_test",
        ),
        "Bought": Field(
            meaning="Yes when the investor bought from a listing: a purchase that went through, an installment plan they started, or units bought with reinvested returns.",  # noqa: E501
            source="investments.status, installment_plans.status, ownership_ledger.reason",
        ),
        "Holding": Field(
            meaning="Yes when the investor holds more than zero units of at least one property today: the sum of their ownership ledger lines.",  # noqa: E501
            source="ownership_ledger.units (sum)",
        ),
    },
    "R-03": {
        "Kind": Field(
            meaning="The after-sales kind of the rows, here always Installments and collection.",
            source="the kind chosen in the report (no table)",
        ),
        "Record id": Field(
            meaning="The id of the scheduled installment payment.",
            source="installment_payments.id",
        ),
        "Reference": Field(
            meaning="Always empty: an installment payment has no reference of its own.",
            source="installment_payments (no reference column)",
        ),
        "State": Field(
            meaning="The installment's state (scheduled, paid, cancelled); one still unpaid past its due date on a running plan reads overdue.",  # noqa: E501
            source="installment_payments.status, installment_payments.due_date, installment_plans.status",  # noqa: E501
        ),
        "Date (UTC)": Field(
            meaning="The day the installment is due.",
            source="installment_payments.due_date",
        ),
        "Investor": Field(
            meaning="The plan holder's name and email, masked for a role that does not see personal data.",  # noqa: E501
            source="installment_plans.investor_id, users.full_name, users.email",
        ),
        "Other party": Field(
            meaning="Always empty: an installment has no other party.",
            source="installment_plans (no second party)",
        ),
        "Property": Field(
            meaning="The title of the property the plan is on.",
            source="installment_plans.property_id, properties.title",
        ),
        "Units": Field(
            meaning="The units that vest to the investor when this installment is paid.",
            source="installment_payments.vest_units",
        ),
        "Amount due (USD)": Field(
            meaning="The full amount of this installment: its principal plus its fee.",
            source="installment_payments.total_amount",
        ),
    },
    "R-05": {
        "Reference": Field(
            meaning="The withdrawal's own number, the WD- reference the investor sees.",
            source="withdrawals.reference",
        ),
        "Asked (UTC)": Field(
            meaning="When the investor asked for the withdrawal.",
            source="withdrawals.created_at",
        ),
        "Amount (USD)": Field(
            meaning="The amount taken from the wallet for the withdrawal, the fee included.",
            source="withdrawals.amount",
        ),
        "Fee (USD)": Field(
            meaning="The withdrawal fee, deducted from the amount: the investor receives the amount less the fee.",  # noqa: E501
            source="withdrawals.fee",
        ),
        "Method": Field(
            meaning="How the money is paid out: bank or crypto.",
            source="withdrawals.method",
        ),
        "Speed": Field(
            meaning="The payout speed asked for, standard or instant.",
            source="withdrawals.speed",
        ),
        "Account used": Field(
            meaning="The saved bank account or crypto wallet the money goes to, its number masked for a role that does not see bank data.",  # noqa: E501
            source="withdrawals.bank_account_id, withdrawals.crypto_wallet_id, user_bank_accounts.iban, user_crypto_wallets.address, withdrawals.destination_label",  # noqa: E501
        ),
        "Bank reference": Field(
            meaning="The bank's reference for the transfer, as recorded when it was paid; empty until then.",  # noqa: E501
            source="withdrawals.transfer_reference",
        ),
        "Status": Field(
            meaning="The withdrawal's state: pending_review, approved, processing, completed, failed, rejected or returned.",  # noqa: E501
            source="withdrawals.status",
        ),
        "Failure reason": Field(
            meaning="Why the withdrawal failed or was rejected; empty otherwise.",
            source="withdrawals.failure_reason",
        ),
        "Paid (UTC)": Field(
            meaning="When the withdrawal was completed; empty while it is not.",
            source="withdrawals.completed_at",
        ),
    },
    "R-06": {
        "Property id": Field(
            meaning="The listing's unique id.",
            source="properties.id",
        ),
        "Title": Field(
            meaning="The listing's title.",
            source="properties.title",
        ),
        "Location": Field(
            meaning="The listing's location as written on it.",
            source="properties.location",
        ),
        "Country": Field(
            meaning="The listing's country; empty when not recorded.",
            source="properties.country",
        ),
        "Listing state": Field(
            meaning="Where the listing stands: Draft, Under review, Active, Funded or Closed.",
            source="properties.status",
        ),
        "Construction state": Field(
            meaning="Where the building stands: Planned, Under construction, Completed or Ready; empty when not recorded.",  # noqa: E501
            source="properties.construction_status",
        ),
        "Currency": Field(
            meaning="The currency the listing is priced in; the amounts on the row are in it.",
            source="properties.currency",
        ),
        "Total value": Field(
            meaning="The listing's total value, in its currency.",
            source="properties.total_value",
        ),
        "Approved value": Field(
            meaning="The value approved for the listing, in its currency; empty when none has been approved.",  # noqa: E501
            source="properties.approved_value",
        ),
        "Unit price": Field(
            meaning="The current price of one unit, in the listing's currency.",
            source="properties.unit_price",
        ),
        "Units": Field(
            meaning="The total number of units the listing is split into.",
            source="properties.total_units",
        ),
        "Units still for sale": Field(
            meaning="The units still available to buy from the listing.",
            source="properties.available_units",
        ),
        "Units sold": Field(
            meaning="Units sold on the platform: purchases that went through plus installment plans started; resales between people are not counted.",  # noqa: E501
            source="investments.units, installment_plans.units_total (sum)",
        ),
        "Investors": Field(
            meaning="Different people with a purchase that went through or an installment plan started on the listing; one who bought twice counts once.",  # noqa: E501
            source="investments.user_id, installment_plans.investor_id (distinct)",
        ),
        "Developer": Field(
            meaning="The name of the developer the listing is linked to; empty when none.",
            source="properties.developer_id, saved_developers.name",
        ),
        "Project": Field(
            meaning="The name of the project the listing belongs to; empty when none.",
            source="properties.project_id, projects.name",
        ),
        "SPV document": Field(
            meaning="Yes when an SPV document is on file for the listing.",
            source="documents.type",
        ),
        "Test listing": Field(
            meaning="Yes when it is a test listing: flagged as test or marked as a sample.",
            source="properties.is_test, properties.content",
        ),
    },
    "R-07": {
        "Kind": Field(
            meaning="Purchase for a purchase from the listing, or Installment plan for a plan started on it.",  # noqa: E501
            source="investments, installment_plans",
        ),
        "Record id": Field(
            meaning="The id of the purchase or of the installment plan.",
            source="investments.id, installment_plans.id",
        ),
        "Buyer id": Field(
            meaning="The buyer's account id.",
            source="investments.user_id, installment_plans.investor_id",
        ),
        "Buyer": Field(
            meaning="The buyer's name and email, masked for a role that does not see personal data.",  # noqa: E501
            source="users.full_name, users.email",
        ),
        "Units": Field(
            meaning="The units bought, or the plan's total units.",
            source="investments.units, installment_plans.units_total",
        ),
        "Amount": Field(
            meaning="The purchase amount before fees, or the plan's price (unit price times units, less any discount), in the property's currency.",  # noqa: E501
            source="investments.amount, installment_plans.unit_price * installment_plans.units_total - installment_plans.discount_amount",  # noqa: E501
        ),
        "Paid by": Field(
            meaning="The payment method of the purchase or of the plan; empty when not recorded.",
            source="investments.payment_method, installment_plans.payment_method",
        ),
        "State": Field(
            meaning="The purchase state (confirmed, active, completed) or the plan state (active, completed).",  # noqa: E501
            source="investments.status, installment_plans.status",
        ),
        "Date (UTC)": Field(
            meaning="When the purchase or the plan was made.",
            source="investments.created_at, installment_plans.created_at",
        ),
    },
    "R-08": {
        "Before": Field(
            meaning="The unit price before this change, in the property's currency.",
            source="property_prices.previous_price",
        ),
        "After": Field(
            meaning="The unit price this change set, in the property's currency.",
            source="property_prices.price",
        ),
        "In effect from (UTC)": Field(
            meaning="When the new price takes effect.",
            source="property_prices.effective_from",
        ),
        "Reason": Field(
            meaning="The label given to the change; empty when none.",
            source="property_prices.label",
        ),
        "Set by": Field(
            meaning="The email of the person who set the price, masked for a role that does not see personal data.",  # noqa: E501
            source="property_prices.created_by, users.email",
        ),
        "Set at (UTC)": Field(
            meaning="When the change was recorded.",
            source="property_prices.created_at",
        ),
    },
    "R-09": {
        "Distribution id": Field(
            meaning="The distribution's unique id.",
            source="distributions.id",
        ),
        "Kind": Field(
            meaning="The kind of distribution: rental, appreciation or other.",
            source="distributions.kind",
        ),
        "Period start": Field(
            meaning="The first day of the period the distribution covers.",
            source="distributions.period_start",
        ),
        "Period end": Field(
            meaning="The last day of the period the distribution covers.",
            source="distributions.period_end",
        ),
        "Collected": Field(
            meaning="The pool shared out, before the management fee, in the property's currency.",
            source="distributions.gross_pool",
        ),
        "Paid to holders": Field(
            meaning="The total paid to the holders, net of the management fee, in the property's currency.",  # noqa: E501
            source="distributions.total_net",
        ),
        "Management fee": Field(
            meaning="The platform's management fee taken from the pool, in the property's currency.",  # noqa: E501
            source="distributions.total_management_fee",
        ),
        "Left over": Field(
            meaning="What remains of the pool: collected less paid to holders less the management fee.",  # noqa: E501
            source="distributions.gross_pool - distributions.total_net - distributions.total_management_fee",  # noqa: E501
        ),
        "Holders paid": Field(
            meaning="The number of different holders with a line in the distribution.",
            source="distribution_items.user_id (distinct count)",
        ),
        "State": Field(
            meaning="The distribution's state; completed once paid.",
            source="distributions.status",
        ),
    },
    "R-10": {
        "Developer": Field(
            meaning="The name of the developer the listing is linked to; empty when none.",
            source="properties.developer_id, saved_developers.name",
        ),
        "Owner": Field(
            meaning="The name of the owner who listed the property, masked for a role that does not see personal data; empty for the platform's own listings.",  # noqa: E501
            source="properties.owner_id, users.full_name",
        ),
        "Owner email": Field(
            meaning="The owner's email, masked for a role that does not see personal data; empty for the platform's own listings.",  # noqa: E501
            source="properties.owner_id, users.email",
        ),
        "Project": Field(
            meaning="The name of the project the listing belongs to; empty when none.",
            source="properties.project_id, projects.name",
        ),
        "Listing": Field(
            meaning="The listing's title.",
            source="properties.title",
        ),
        "Listing state": Field(
            meaning="The listing's state: draft, under_review, active, funded or closed.",
            source="properties.status",
        ),
        "Currency": Field(
            meaning="The listing's currency; the sales and collected amounts are in it.",
            source="properties.currency",
        ),
        "Units offered": Field(
            meaning="The listing's total units once published (active, funded or closed); 0 otherwise.",  # noqa: E501
            source="properties.total_units",
        ),
        "Units sold in the period": Field(
            meaning="Units of the purchases that went through and the installment plans started on the listing in the period.",  # noqa: E501
            source="investments.units, installment_plans.units_total (sum)",
        ),
        "Units for sale": Field(
            meaning="The units still for sale while the listing is active; 0 otherwise.",
            source="properties.available_units",
        ),
        "Investors in the period": Field(
            meaning="Different people who bought from the listing or started a plan on it in the period.",  # noqa: E501
            source="investments.user_id, installment_plans.investor_id (distinct)",
        ),
        "Sales in the period": Field(
            meaning="Purchase amounts (fees apart) plus the price of the plans started, less any plan discount, in the period.",  # noqa: E501
            source="investments.amount, installment_plans.unit_price * installment_plans.units_total - installment_plans.discount_amount",  # noqa: E501
        ),
        "Collected in the period": Field(
            meaning="Cash received in the period: purchases made plus installment principal paid, less a plan's discount on its first payment.",  # noqa: E501
            source="investments.amount, installment_payments.base_amount, installment_plans.discount_amount",  # noqa: E501
        ),
    },
    "R-11": {
        "Section": Field(
            meaning="The part of the statement the row is in: Investor referral, Invited client, Property referral, Commission or Withdrawal.",  # noqa: E501
            source="broker_referrals, broker_leads, broker_commissions, withdrawals",
        ),
        "Record id": Field(
            meaning="The id of the referral, lead or commission, or the withdrawal's WD- reference.",  # noqa: E501
            source="broker_referrals.id, broker_leads.id, broker_commissions.id, withdrawals.reference",  # noqa: E501
        ),
        "Date (UTC)": Field(
            meaning="When the referral, lead, commission or withdrawal was made.",
            source="broker_referrals.created_at, broker_leads.created_at, broker_commissions.created_at, withdrawals.created_at",  # noqa: E501
        ),
        "Party": Field(
            meaning="The referred client's name and email, or the name on a lead; empty for a withdrawal.",  # noqa: E501
            source="broker_referrals.client_id, broker_commissions.client_id, broker_leads.name, users.full_name, users.email",  # noqa: E501
        ),
        "Property": Field(
            meaning="The property a lead or a commission is about; empty otherwise.",
            source="broker_leads.property_id, broker_commissions.revenue_event_id, properties.title",  # noqa: E501
        ),
        "Kind": Field(
            meaning="The code used for a referral, the lead kind (client, property, project), what a commission came from, or the withdrawal method.",  # noqa: E501
            source="broker_codes.code, broker_leads.kind, broker_commissions.revenue_event_type, withdrawals.method",  # noqa: E501
        ),
        "State": Field(
            meaning="A referral is signed_up, dealt or closed; a lead, a commission or a withdrawal shows its own status.",  # noqa: E501
            source="broker_leads.status, broker_commissions.status, withdrawals.status, users.closed_at",  # noqa: E501
        ),
        "Basis (USD)": Field(
            meaning="For a commission, the amount it was worked out on; for a referral, the value of the client's purchases and plans of all time.",  # noqa: E501
            source="broker_commissions.revenue_amount, investments.amount, installment_plans",
        ),
        "Rate %": Field(
            meaning="The commission rate applied, in percent.",
            source="broker_commissions.commission_rate",
        ),
        "Amount (USD)": Field(
            meaning="The commission amount; for a referral, the client's commissions in the period; for a withdrawal, the amount withdrawn.",  # noqa: E501
            source="broker_commissions.commission_amount (sum for a referral), withdrawals.amount",
        ),
        "Paid / done (UTC)": Field(
            meaning="When a commission was paid, a lead decided, or a withdrawal completed.",
            source="broker_commissions.paid_at, broker_leads.decided_at, withdrawals.completed_at",
        ),
        "Wallet entry / account": Field(
            meaning="The wallet entry that paid a commission, or the account a withdrawal went to, masked for a role that does not see bank data.",  # noqa: E501
            source="broker_commissions.transaction_id, user_bank_accounts, user_crypto_wallets, withdrawals.destination_label",  # noqa: E501
        ),
        "Bank reference": Field(
            meaning="The bank's reference for a withdrawal's transfer; empty on other rows.",
            source="withdrawals.transfer_reference",
        ),
    },
    "R-12": {
        "Broker id": Field(
            meaning="The broker's account id.",
            source="users.id",
        ),
        "Name": Field(
            meaning="The account holder's full name, masked for a role that does not see personal data.",  # noqa: E501
            source="users.full_name",
        ),
        "Email": Field(
            meaning="The account's sign-in email, masked for a role that does not see personal data.",  # noqa: E501
            source="users.email",
        ),
        "Account": Field(
            meaning="Active, or closed when the account has been closed.",
            source="users.closed_at",
        ),
        "Codes": Field(
            meaning="The broker's referral codes, oldest first.",
            source="broker_codes.code",
        ),
        "Investor referrals": Field(
            meaning="Investors who signed up with the broker's code in the period.",
            source="broker_referrals (count)",
        ),
        "Invited, not joined": Field(
            meaning="Clients the broker invited in the period who have not signed up yet.",
            source="broker_leads.kind, broker_leads.status (count)",
        ),
        "Property referrals": Field(
            meaning="Property and project leads the broker brought in the period.",
            source="broker_leads.kind (count)",
        ),
        "Commissions": Field(
            meaning="The number of commissions earned in the period.",
            source="broker_commissions (count)",
        ),
        "Basis (USD)": Field(
            meaning="The total amount the commissions of the period were worked out on.",
            source="broker_commissions.revenue_amount (sum)",
        ),
        "Accrued (USD)": Field(
            meaning="Commissions of the period still accrued, not yet approved.",
            source="broker_commissions.commission_amount (sum), broker_commissions.status",
        ),
        "Approved (USD)": Field(
            meaning="Commissions of the period approved and not yet paid.",
            source="broker_commissions.commission_amount (sum), broker_commissions.status",
        ),
        "Paid (USD)": Field(
            meaning="Commissions of the period paid into the broker's wallet.",
            source="broker_commissions.commission_amount (sum), broker_commissions.status",
        ),
        "Remaining (USD)": Field(
            meaning="Commissions due and not yet paid: accrued plus approved.",
            source="broker_commissions.commission_amount (sum), broker_commissions.status",
        ),
    },
    "R-13": {
        "Trade id": Field(
            meaning="The trade's unique id.",
            source="secondary_trades.id",
        ),
        "Date (UTC)": Field(
            meaning="When the trade executed.",
            source="secondary_trades.created_at",
        ),
        "Property": Field(
            meaning="The title of the property traded.",
            source="secondary_trades.property_id, properties.title",
        ),
        "Seller": Field(
            meaning="The seller's name and email, masked for a role that does not see personal data.",  # noqa: E501
            source="secondary_trades.seller_id, users.full_name, users.email",
        ),
        "Buyer": Field(
            meaning="The buyer's name and email, masked for a role that does not see personal data.",  # noqa: E501
            source="secondary_trades.buyer_id, users.full_name, users.email",
        ),
        "Units offered": Field(
            meaning="The units the seller put up for sale in the offer this trade came from.",
            source="secondary_listings.units_for_sale",
        ),
        "Units sold": Field(
            meaning="The units sold in this trade.",
            source="secondary_trades.units",
        ),
        "Hours from offer to trade": Field(
            meaning="Hours from when the offer was posted to this trade.",
            source="secondary_trades.created_at - secondary_listings.created_at",
        ),
        "Price per unit": Field(
            meaning="The price paid per unit.",
            source="secondary_trades.price_per_unit",
        ),
        "Installment position": Field(
            meaning="Yes when the trade sold an installment plan position rather than fully paid units.",  # noqa: E501
            source="secondary_trades.plan_id",
        ),
        "Value (cash paid for a plan position)": Field(
            meaning="The trade's gross value; for a plan position, the cash the buyer paid the seller, not the position's full value.",  # noqa: E501
            source="secondary_trades.gross",
        ),
        "Buyer fee": Field(
            meaning="The resale fee charged to the buyer.",
            source="secondary_trades.resale_fee",
        ),
        "Seller fee": Field(
            meaning="The fee taken from the seller.",
            source="secondary_trades.seller_fee",
        ),
        "Units from providers": Field(
            meaning="Of the units sold, those sold under a liquidity provider's rules.",
            source="secondary_trades.lp_units",
        ),
        "Provider share": Field(
            meaning="The liquidity provider's share of the buyer's fee on those units.",
            source="secondary_trades.lp_fee_share",
        ),
        "Charged to buyer": Field(
            meaning="The total charged to the buyer for the trade, the fee included.",
            source="secondary_trades.total_charged",
        ),
        "Settlement": Field(
            meaning="Always Settled at execution: the wallets and the units move in the same step as the trade.",  # noqa: E501
            source="secondary_trades (no column, fixed)",
        ),
    },
    "R-14": {
        "Section": Field(
            meaning="Bought (request filled) for a position the provider took, or Sold (secondary market) for units they sold on.",  # noqa: E501
            source="lp_positions, secondary_trades",
        ),
        "Record id": Field(
            meaning="The id of the provider's position or of the secondary trade.",
            source="lp_positions.id, secondary_trades.id",
        ),
        "Request id": Field(
            meaning="The exit request the position filled; empty for a sale.",
            source="lp_positions.exit_request_id",
        ),
        "Date (UTC)": Field(
            meaning="When the position was settled or the trade executed.",
            source="lp_positions.created_at, secondary_trades.created_at",
        ),
        "Property": Field(
            meaning="The title of the property.",
            source="lp_positions.property_id, secondary_trades.property_id, properties.title",
        ),
        "Seller / buyer": Field(
            meaning="The seller whose request the provider filled, or the buyer of the provider's units, masked for a role that does not see personal data.",  # noqa: E501
            source="lp_exit_requests.seller_id, secondary_trades.buyer_id, users.full_name, users.email",  # noqa: E501
        ),
        "Units": Field(
            meaning="The units bought or sold.",
            source="lp_positions.units, secondary_trades.units",
        ),
        "Unit price": Field(
            meaning="The unit price at the time of the deal.",
            source="lp_positions.unit_price_snapshot, secondary_trades.price_per_unit",
        ),
        "Discount %": Field(
            meaning="The discount off the unit price the provider bought at; empty for a sale.",
            source="lp_positions.discount_pct",
        ),
        "Paid / value": Field(
            meaning="What the provider paid for the position, or the gross value of the sale.",
            source="lp_positions.principal_amount, secondary_trades.gross",
        ),
        "Liquidity fee / provider's fee share": Field(
            meaning="The liquidity fee on a position (its request's, pro rata, for older ones), or the provider's share of the buyer's fee on a sale.",  # noqa: E501
            source="lp_positions.liquidity_fee, lp_exit_requests.liquidity_fee, secondary_trades.lp_fee_share",  # noqa: E501
        ),
        "Installment position": Field(
            meaning="Yes when the deal was over an installment plan position.",
            source="lp_positions.plan_id, secondary_trades.plan_id",
        ),
        "State": Field(
            meaning="The position's state (active), or settled for a sale.",
            source="lp_positions.status",
        ),
    },
    "R-15": {
        "Request id": Field(
            meaning="The exit request's unique id.",
            source="lp_exit_requests.id",
        ),
        "Made (UTC)": Field(
            meaning="When the seller made the exit request.",
            source="lp_exit_requests.created_at",
        ),
        "Property": Field(
            meaning="The title of the property.",
            source="lp_exit_requests.property_id, properties.title",
        ),
        "Seller": Field(
            meaning="The seller's name and email, masked for a role that does not see personal data.",  # noqa: E501
            source="lp_exit_requests.seller_id, users.full_name, users.email",
        ),
        "Provider": Field(
            meaning="The liquidity providers who filled the request, in the order they filled it; empty while it is unfilled.",  # noqa: E501
            source="lp_positions.lp_user_id, users.full_name, users.email",
        ),
        "Units": Field(
            meaning="The units the seller asked to sell.",
            source="lp_exit_requests.units",
        ),
        "Unit price": Field(
            meaning="The unit price when the request was made.",
            source="lp_exit_requests.unit_price_snapshot",
        ),
        "Discount %": Field(
            meaning="The discount off the unit price when the request was made.",
            source="lp_exit_requests.discount_pct_snapshot",
        ),
        "Value": Field(
            meaning="The request's gross value, as worked out when it was made.",
            source="lp_exit_requests.gross",
        ),
        "Liquidity fee": Field(
            meaning="The liquidity fee on the request, as worked out when it was made.",
            source="lp_exit_requests.liquidity_fee",
        ),
        "Paid to seller": Field(
            meaning="What the seller receives: the liquidity price less the liquidity fee, fixed when the request was made.",  # noqa: E501
            source="lp_exit_requests.seller_net",
        ),
        "Installment position": Field(
            meaning="Yes when the request sells an installment plan position.",
            source="lp_exit_requests.plan_id",
        ),
        "State": Field(
            meaning="The request's state: open, filled, cancelled or expired; an open request past its expiry reads expired.",  # noqa: E501
            source="lp_exit_requests.status, lp_exit_requests.expires_at",
        ),
        "Filled (UTC)": Field(
            meaning="When the request was filled; empty while it is not.",
            source="lp_exit_requests.filled_at",
        ),
        "Expires (UTC)": Field(
            meaning="When the request lapses if it is not filled.",
            source="lp_exit_requests.expires_at",
        ),
    },
    "R-16": {
        "Payment id": Field(
            meaning="The payment's unique id.",
            source="payments.id",
        ),
        "Party": Field(
            meaning="The payer's name and email, masked for a role that does not see personal data.",  # noqa: E501
            source="payments.user_id, users.full_name, users.email",
        ),
        "Method": Field(
            meaning="How it was paid: card, crypto, bank_transfer, pronova or other, read from the method or the provider.",  # noqa: E501
            source="payments.payment_method, payments.provider",
        ),
        "Provider": Field(
            meaning="The payment provider: stripe, nowpayments or manual_bank.",
            source="payments.provider",
        ),
        "Purpose": Field(
            meaning="What the payment was for: deposit, investment or installment.",
            source="payments.purpose",
        ),
        "Amount asked": Field(
            meaning="The amount the payment was made for, in its currency.",
            source="payments.amount",
        ),
        "Amount taken": Field(
            meaning="The amount actually captured, in its currency; empty when nothing was captured.",  # noqa: E501
            source="payments.amount_captured",
        ),
        "Currency": Field(
            meaning="The payment's currency; only USD payments are added up.",
            source="payments.currency",
        ),
        "State": Field(
            meaning="The payment's state: requires_action, pending, succeeded, failed or cancelled.",  # noqa: E501
            source="payments.status",
        ),
        "Reference": Field(
            meaning="The provider's payment id, or for a bank transfer the reference given, masked for a role that does not see bank data.",  # noqa: E501
            source="payments.provider_payment_id, payments.raw_payload",
        ),
        "Bank": Field(
            meaning="For a bank transfer, the platform bank account it was sent to; empty otherwise.",  # noqa: E501
            source="payments.raw_payload, platform_bank_accounts.bank_name",
        ),
        "Made (UTC)": Field(
            meaning="When the payment was made.",
            source="payments.created_at",
        ),
        "Credited to the wallet (UTC)": Field(
            meaning="When the payment's first wallet entry was written; empty when it left none.",
            source="transactions.created_at (first, source_type payment)",
        ),
        "Bank statement match": Field(
            meaning="For a bank transfer, how a bank statement line was matched to it (reference, amount_date, manual) or none; empty for other methods.",  # noqa: E501
            source="reconciliation_matches.method",
        ),
        "Purchase": Field(
            meaning="The id of the purchase the payment funded; empty when none.",
            source="payments.related_investment_id",
        ),
        "Plan": Field(
            meaning="The id of the installment plan the payment funded; empty when none.",
            source="payments.related_plan_id",
        ),
    },
    "R-17": {
        "Line id": Field(
            meaning="The statement line's unique id.",
            source="bank_statement_lines.id",
        ),
        "Account": Field(
            meaning="The platform bank account: bank, account number (masked for a role that does not see bank data) and currency.",  # noqa: E501
            source="platform_bank_accounts.bank_name, platform_bank_accounts.iban, platform_bank_accounts.account_number, platform_bank_accounts.currency",  # noqa: E501
        ),
        "Statement": Field(
            meaning="The file name of the imported statement the line came from.",
            source="bank_statement_imports.file_name",
        ),
        "Row": Field(
            meaning="The line's row number in the statement file.",
            source="bank_statement_lines.row_no",
        ),
        "Booked on": Field(
            meaning="The day the bank booked the movement.",
            source="bank_statement_lines.booked_on",
        ),
        "Amount": Field(
            meaning="The amount as the bank wrote it, in the account's currency: positive for money in, negative for money out.",  # noqa: E501
            source="bank_statement_lines.amount",
        ),
        "Description": Field(
            meaning="The bank's description of the movement, masked for a role that does not see bank data.",  # noqa: E501
            source="bank_statement_lines.description",
        ),
        "Reference": Field(
            meaning="The bank's reference for the movement, masked for a role that does not see bank data.",  # noqa: E501
            source="bank_statement_lines.reference",
        ),
        "Counterparty": Field(
            meaning="Who paid or was paid, as the bank names them, masked for a role that does not see personal data.",  # noqa: E501
            source="bank_statement_lines.counterparty",
        ),
        "Balance after": Field(
            meaning="The account balance after the movement, as the bank wrote it; empty when the statement does not give it.",  # noqa: E501
            source="bank_statement_lines.balance_after",
        ),
        "Result": Field(
            meaning="The line's result: unmatched, matched, duplicate, reversed or excluded.",
            source="bank_statement_lines.status",
        ),
        "Matched to": Field(
            meaning="The record the line is matched to (a bank transfer deposit or a withdrawal) with its amount; empty when not matched.",  # noqa: E501
            source="reconciliation_matches.target_id, payments.amount, withdrawals.amount - withdrawals.fee",  # noqa: E501
        ),
        "Matched how": Field(
            meaning="How the match was made: reference, amount_date or manual.",
            source="reconciliation_matches.method",
        ),
        "Note": Field(
            meaning="The note written on the line, such as why it was excluded.",
            source="bank_statement_lines.note",
        ),
        "Reviewed by": Field(
            meaning="The email of the person who last reviewed the line.",
            source="bank_statement_lines.reviewed_by, users.email",
        ),
        "Reviewed (UTC)": Field(
            meaning="When the line was last reviewed.",
            source="bank_statement_lines.reviewed_at",
        ),
    },
    "R-18": {
        "When (UTC)": Field(
            meaning="When the revenue line occurred.",
            source="platform_revenue_entries.occurred_at",
        ),
        "Group": Field(
            meaning="Earned, Given away, Promotion or Other, read from the line's kind.",
            source="platform_revenue_entries.fee_kind",
        ),
        "Kind": Field(
            meaning="The kind of revenue line, such as a purchase fee, a market fee or a broker commission.",  # noqa: E501
            source="platform_revenue_entries.fee_kind",
        ),
        "Amount (USD)": Field(
            meaning="The amount of the revenue line: positive for a fee earned, negative for a part given away or a promotion.",  # noqa: E501
            source="platform_revenue_entries.amount",
        ),
        "Source": Field(
            meaning="The type of record the line came from.",
            source="platform_revenue_entries.source_type",
        ),
        "Source id": Field(
            meaning="The id of the record the line came from.",
            source="platform_revenue_entries.source_id",
        ),
        "Listing": Field(
            meaning="The title of the listing the line is about; empty when none.",
            source="platform_revenue_entries.property_id, properties.title",
        ),
        "Member": Field(
            meaning="The name of the member on the line, masked for a role that does not see personal data.",  # noqa: E501
            source="platform_revenue_entries.user_id, users.full_name",
        ),
        "Member email": Field(
            meaning="The email of the member on the line, masked for a role that does not see personal data.",  # noqa: E501
            source="platform_revenue_entries.user_id, users.email",
        ),
        "Line": Field(
            meaning="The line's unique key in the revenue record.",
            source="platform_revenue_entries.entry_key",
        ),
    },
    "R-19": {
        "Line": Field(
            meaning="What the row is: a Wallet, a Transfer not delivered, a Cash gift in escrow, or Family returns kept in an owner's wallet.",  # noqa: E501
            source="wallets, transfers, scheduled_gifts, family_members",
        ),
        "Member": Field(
            meaning="The wallet holder, the sender or giver, or the family account owner, masked for a role that does not see personal data.",  # noqa: E501
            source="wallets.user_id, transfers.sender_id, scheduled_gifts.giver_id, family_groups.owner_id, users.full_name",  # noqa: E501
        ),
        "Member email": Field(
            meaning="That member's email, masked for a role that does not see personal data.",
            source="users.email",
        ),
        "Reference": Field(
            meaning="The transfer's reference or the gift's id; empty on other lines.",
            source="transfers.reference, scheduled_gifts.id",
        ),
        "For": Field(
            meaning="Who the money is for: the transfer's recipient, the gift's recipient or the family member, masked for a role that does not see personal data.",  # noqa: E501
            source="transfers.recipient_email, scheduled_gifts.recipient_name, family_members.name",
        ),
        "Available (USD)": Field(
            meaning="The wallet's available balance now.",
            source="wallets.balance",
        ),
        "Held (USD)": Field(
            meaning="Money held in the wallet for withdrawals not finished.",
            source="wallets.pending_balance",
        ),
        "Owed (USD)": Field(
            meaning="Money that has left the sender's wallet and is owed to a recipient: a transfer not delivered or a cash gift in escrow.",  # noqa: E501
            source="transfers.amount, scheduled_gifts.amount",
        ),
        "Promised from the wallet (USD)": Field(
            meaning="A family member's returns kept in the owner's wallet until they verify; part of that wallet, never added to the dues.",  # noqa: E501
            source="family_members.pending_returns",
        ),
        "State": Field(
            meaning="The transfer or gift state (scheduled, waiting, pending), or kept for family returns.",  # noqa: E501
            source="transfers.status, scheduled_gifts.status",
        ),
        "Since": Field(
            meaning="The day the transfer or the gift was made; empty on other lines.",
            source="transfers.created_at, scheduled_gifts.created_at",
        ),
    },
    "R-20": {
        "Section": Field(
            meaning="Certificate for a row of the register, or Watchlist with the reason the holding needs a look.",  # noqa: E501
            source="investment_certificates, ownership_ledger",
        ),
        "Certificate number": Field(
            meaning="The certificate's number; empty on a watchlist row with no valid certificate.",
            source="investment_certificates.number",
        ),
        "Holder": Field(
            meaning="The holder's name and email, masked for a role that does not see personal data.",  # noqa: E501
            source="investment_certificates.user_id, users.full_name, users.email",
        ),
        "Property": Field(
            meaning="The property's title, as printed on the certificate.",
            source="investment_certificates.property_title, properties.title",
        ),
        "Units": Field(
            meaning="The units the certificate states; on a watchlist row, the units held today by the ownership ledger.",  # noqa: E501
            source="investment_certificates.units, ownership_ledger.units (sum)",
        ),
        "Share": Field(
            meaning="The share the certificate states, as printed on it; empty on a watchlist row.",
            source="investment_certificates.ownership",
        ),
        "Value (USD)": Field(
            meaning="The value on the certificate: units times the unit price when it was issued; empty on a watchlist row.",  # noqa: E501
            source="investment_certificates.value",
        ),
        "State": Field(
            meaning="The certificate's state: Valid, Superseded or Revoked; empty on a watchlist row.",  # noqa: E501
            source="investment_certificates.status",
        ),
        "Final / provisional": Field(
            meaning="Final when fully paid, Provisional while a plan on the property is being paid, Not recorded on older certificates. On a watchlist row the raw value: final, provisional or unknown.",  # noqa: E501
            source="investment_certificates.payment_status",
        ),
        "Source": Field(
            meaning="The kind of record behind the holding's last unit movement when it was issued (a purchase, trade, gift or transfer); empty when unknown.",  # noqa: E501
            source="investment_certificates.source_type",
        ),
        "Source id": Field(
            meaning="The id of that record; empty when unknown.",
            source="investment_certificates.source_id",
        ),
        "Issued (UTC)": Field(
            meaning="When the certificate was issued.",
            source="investment_certificates.issued_at",
        ),
        "Superseded / revoked (UTC)": Field(
            meaning="When the certificate was revoked or superseded; empty while it is valid.",
            source="investment_certificates.revoked_at, investment_certificates.superseded_at",
        ),
        "Verifications": Field(
            meaning="How many times the certificate was checked on the public verification page.",
            source="investment_certificates.verification_count",
        ),
        "Last verified (UTC)": Field(
            meaning="When the certificate was last checked on the verification page; empty when never.",  # noqa: E501
            source="investment_certificates.last_verified_at",
        ),
        "Why on the watchlist": Field(
            meaning="For an outdated certificate, what no longer agrees: other units, final or provisional changed, or the holder's name changed.",  # noqa: E501
            source="investment_certificates.units, investment_certificates.payment_status, investment_certificates.holder_name, ownership_ledger.units, installment_plans.status, users.full_name",  # noqa: E501
        ),
    },
    "R-21": {
        "Kind": Field(
            meaning="The after-sales kind the rows belong to, such as Installments and collection, Returns, Gifts or Claims.",  # noqa: E501
            source="the kind chosen in the report (no table)",
        ),
        "Record id": Field(
            meaning="The id of the row's own record: the installment payment, return line, certificate, transfer, wallet, gift, family transfer, beneficiary or claim.",  # noqa: E501
            source="installment_payments.id, distribution_items.id, investment_certificates.id, transfers.id, wallets.id, scheduled_gifts.id, family_transfers.id, estate_beneficiaries.id, estate_claims.id",  # noqa: E501
        ),
        "Reference": Field(
            meaning="The record's own reference where it has one: a certificate number, a transfer reference or a claim reference; empty otherwise.",  # noqa: E501
            source="investment_certificates.number, transfers.reference, estate_claims.reference",
        ),
        "State": Field(
            meaning="The record's state in its own table; an unpaid installment past due on a running plan reads overdue, a wallet reads positive, zero or negative.",  # noqa: E501
            source="installment_payments.status, distributions.status, investment_certificates.status, transfers.status, wallets.balance, scheduled_gifts.status, family_transfers.status, estate_beneficiaries.status, estate_claims.status",  # noqa: E501
        ),
        "Date (UTC)": Field(
            meaning="The date the row is counted on: an installment's due date, a return's payment, a wallet's last change, otherwise when the record was made.",  # noqa: E501
            source="installment_payments.due_date, distribution_items.created_at, wallets.updated_at, investment_certificates.created_at, estate_beneficiaries.created_at, transfers.created_at, scheduled_gifts.created_at, family_transfers.created_at, estate_claims.created_at",  # noqa: E501
        ),
        "Investor": Field(
            meaning="The investor the installment or the return belongs to, masked for a role that does not see personal data.",  # noqa: E501
            source="installment_plans.investor_id, distribution_items.user_id, users.full_name, users.email",  # noqa: E501
        ),
        "Other party": Field(
            meaning="Always empty for this kind: the record has only one party.",
            source="no column (always empty)",
        ),
        "Property": Field(
            meaning="The title of the property the record is about; empty for balances, beneficiaries and claims.",  # noqa: E501
            source="installment_plans.property_id, distributions.property_id, investment_certificates.property_id, transfers.property_id, scheduled_gifts.property_id, family_transfers.property_id, properties.title",  # noqa: E501
        ),
        "Units": Field(
            meaning="The units the record moves or covers (vesting, paid on, certified, transferred or given); empty where the kind has none.",  # noqa: E501
            source="installment_payments.vest_units, distribution_items.units, investment_certificates.units, transfers.units, scheduled_gifts.units, family_transfers.units",  # noqa: E501
        ),
        "Amount due (USD)": Field(
            meaning="The full amount of this installment: its principal plus its fee.",
            source="installment_payments.total_amount",
        ),
        "Net paid (USD)": Field(
            meaning="The return paid to the holder after the management fee.",
            source="distribution_items.net_amount",
        ),
        "Holder": Field(
            meaning="The certificate holder, or the account holder who named the beneficiary, masked for a role that does not see personal data.",  # noqa: E501
            source="investment_certificates.user_id, estate_beneficiaries.owner_id, users.full_name, users.email",  # noqa: E501
        ),
        "Amount (USD)": Field(
            meaning="Always empty for this kind: certificates, beneficiaries and claims carry no amount here.",  # noqa: E501
            source="no column (always empty)",
        ),
        "Sender": Field(
            meaning="The person who sent the transfer, masked for a role that does not see personal data.",  # noqa: E501
            source="transfers.sender_id, users.full_name, users.email",
        ),
        "Recipient": Field(
            meaning="The person who receives the transfer or the gift, once they have an account; empty until then.",  # noqa: E501
            source="transfers.recipient_id, scheduled_gifts.recipient_user_id, users.full_name, users.email",  # noqa: E501
        ),
        "Value (USD)": Field(
            meaning="The transfer's value: the balance sent, the units' value at the unit price when sent, or a plan part's worth less the installments with it.",  # noqa: E501
            source="transfers.amount",
        ),
        "Wallet holder": Field(
            meaning="The member whose wallet it is, masked for a role that does not see personal data.",  # noqa: E501
            source="wallets.user_id, users.full_name, users.email",
        ),
        "Balance (USD)": Field(
            meaning="The wallet's available balance now, money held for withdrawals apart.",
            source="wallets.balance",
        ),
        "Giver": Field(
            meaning="The person who made the gift, masked for a role that does not see personal data.",  # noqa: E501
            source="scheduled_gifts.giver_id, users.full_name, users.email",
        ),
        "Amount given (USD)": Field(
            meaning="The cash amount of a wallet gift; empty for a gift of property units.",
            source="scheduled_gifts.amount",
        ),
        "Family owner": Field(
            meaning="The owner of the family account the transfer was made in.",
            source="family_transfers.family_group_id, family_groups.owner_id, users.full_name, users.email",  # noqa: E501
        ),
        "Member": Field(
            meaning="The family member who received the units, when they have their own account; empty otherwise.",  # noqa: E501
            source="family_transfers.to_member_id, family_members.user_id, users.full_name, users.email",  # noqa: E501
        ),
        "Transfer fee (USD)": Field(
            meaning="The fee charged for the family transfer.",
            source="family_transfers.transfer_fee",
        ),
        "Beneficiary": Field(
            meaning="The beneficiary's own account, once they have one; empty until then.",
            source="estate_beneficiaries.beneficiary_user_id, users.full_name, users.email",
        ),
        "Claimant": Field(
            meaning="The account of the person who made the estate claim; empty for a claim made without an account.",  # noqa: E501
            source="estate_claims.claimant_user_id, users.full_name, users.email",
        ),
        "Account holder": Field(
            meaning="The account holder the estate claim is about; empty while the claim is not tied to an account.",  # noqa: E501
            source="estate_claims.subject_user_id, users.full_name, users.email",
        ),
    },
    "R-22": {
        "Ticket": Field(
            meaning="The request's ticket number.",
            source="support_tickets.ticket_no",
        ),
        "Requester": Field(
            meaning="Who asked: the customer's name and email, or the contact email when there is no account, masked for a role that does not see personal data.",  # noqa: E501
            source="support_tickets.user_id, support_tickets.contact_email, users.full_name, users.email",  # noqa: E501
        ),
        "Opened (UTC)": Field(
            meaning="When the request was opened.",
            source="support_tickets.created_at",
        ),
        "State": Field(
            meaning="The request's state: open, in_progress, waiting_user, resolved or closed.",
            source="support_tickets.status",
        ),
        "Priority": Field(
            meaning="The request's priority.",
            source="support_tickets.priority",
        ),
        "Category": Field(
            meaning="The request's category; empty when none was set.",
            source="support_tickets.category",
        ),
        "Subject": Field(
            meaning="The request's subject, masked for a role that does not see personal data.",
            source="support_tickets.subject",
        ),
        "Assigned to": Field(
            meaning="The staff member who has the request; empty when no one has it.",
            source="support_tickets.assigned_to, users.full_name, users.email",
        ),
        "Assigned (UTC)": Field(
            meaning="When the request was assigned; empty when it is not.",
            source="support_tickets.assigned_at",
        ),
        "Resolved (UTC)": Field(
            meaning="When the request was resolved; empty while it is not.",
            source="support_tickets.resolved_at",
        ),
        "Handling hours": Field(
            meaning="Hours from opening to resolution, or for an open request the hours it has been open so far.",  # noqa: E501
            source="support_tickets.created_at, support_tickets.resolved_at",
        ),
        "Linked record": Field(
            meaning="The record the request is about (its type and id or reference), such as a payment, a purchase or a withdrawal; empty when none.",  # noqa: E501
            source="support_tickets.linked_type, support_tickets.linked_id, support_tickets.linked_ref, support_tickets.context",  # noqa: E501
        ),
    },
    "R-23": {
        "Case": Field(
            meaning="The case's ticket number.",
            source="support_tickets.ticket_no",
        ),
        "Type": Field(
            meaning="What opened the case, such as an overdue installment, a withdrawal not paid or a ledger difference; Other for a case made by hand.",  # noqa: E501
            source="support_tickets.context (case_key)",
        ),
        "Subject": Field(
            meaning="The case's subject, masked for a role that does not see personal data.",
            source="support_tickets.subject",
        ),
        "State": Field(
            meaning="The case's state: open, in_progress, waiting_user, resolved or closed.",
            source="support_tickets.status",
        ),
        "Opened (UTC)": Field(
            meaning="When the case was opened.",
            source="support_tickets.created_at",
        ),
        "Closed (UTC)": Field(
            meaning="When the case was last resolved; empty while it is open. A reopened case can keep the time of its earlier resolution.",  # noqa: E501
            source="support_tickets.resolved_at",
        ),
        "Age hours": Field(
            meaning="Hours the case has been open so far, or for a closed case how long it took to close.",  # noqa: E501
            source="support_tickets.created_at, support_tickets.resolved_at",
        ),
        "Assigned to": Field(
            meaning="The staff member who has the case; empty when no one has it.",
            source="support_tickets.assigned_to, users.full_name, users.email",
        ),
        "Action taken": Field(
            meaning="What was done about the case.",
            source="support_tickets.action_taken",
        ),
        "Outcome": Field(
            meaning="How the case ended.",
            source="support_tickets.outcome",
        ),
        "Linked record": Field(
            meaning="The record the case is about (its type and id or reference); empty when none.",
            source="support_tickets.linked_type, support_tickets.linked_id, support_tickets.linked_ref, support_tickets.context",  # noqa: E501
        ),
    },
    "R-24": {
        "Check": Field(
            meaning="The check's number and name.",
            source="the data quality checks (Q-01 … Q-13)",
        ),
        "Kind": Field(
            meaning="Missing field, Duplicate or Not linked.",
            source="the data quality checks (Q-01 … Q-13)",
        ),
        "What it finds": Field(
            meaning="What the check looks for and why it matters to the figures.",
            source="the data quality checks (Q-01 … Q-13)",
        ),
        "Table": Field(
            meaning="The table the check reads.",
            source="the data quality checks (Q-01 … Q-13)",
        ),
        "Field": Field(
            meaning="The field the check reads, as table.column.",
            source="the data quality checks (Q-01 … Q-13)",
        ),
        "Records now": Field(
            meaning="How many records the check finds now, test data left out.",
            source="the check's own query over its table",
        ),
        "A week ago": Field(
            meaning="The count kept seven days ago (or on the closest day before); empty when none was kept yet.",  # noqa: E501
            source="data_quality_counts.count",
        ),
        "A month ago": Field(
            meaning="The count kept thirty days ago (or on the closest day before); empty when none was kept yet.",  # noqa: E501
            source="data_quality_counts.count",
        ),
        "Corrections recorded": Field(
            meaning="Corrections the team recorded against the check's records.",
            source="data_corrections",
        ),
        "Corrections in effect": Field(
            meaning="Of those, the ones whose record the check no longer finds.",
            source="data_corrections.fixed_at",
        ),
        "Reports affected": Field(
            meaning="The reports with a column read from the check's field (or its table).",
            source="the report field registry behind this dictionary",
        ),
    },
    "R-28": {
        "Account id": Field(
            meaning="The account's unique id.",
            source="users.id",
        ),
        "Name": Field(
            meaning="The account holder's full name, masked for a role that does not see personal data.",  # noqa: E501
            source="users.full_name",
        ),
        "Email": Field(
            meaning="The account's sign-in email, masked for a role that does not see personal data.",  # noqa: E501
            source="users.email",
        ),
        "Roles": Field(
            meaning="The account's roles among investor, owner, broker and liquidity provider.",
            source="user_roles.role",
        ),
        "State": Field(
            meaning="The verification state: none (no verification row), pending (Sumsub never opened), submitted, verified or rejected.",  # noqa: E501
            source="kyc_verifications.status",
        ),
        "Sumsub applicant": Field(
            meaning="The applicant's id at Sumsub, masked for a role that does not see identity documents; empty when none.",  # noqa: E501
            source="kyc_verifications.provider_applicant_id",
        ),
        "Started (UTC)": Field(
            meaning="When the verification row was made, at sign-up.",
            source="kyc_verifications.created_at",
        ),
        "Opened at Sumsub (UTC)": Field(
            meaning="When the person was given a Sumsub session; empty while they were not.",
            source="kyc_verifications.submitted_at",
        ),
        "Documents sent (UTC)": Field(
            meaning="When Sumsub last said the documents had reached it; empty when it never did.",
            source="kyc_webhook_events.created_at (latest applicantPending)",
        ),
        "Verified (UTC)": Field(
            meaning="When the identity was verified; empty while it is not.",
            source="kyc_verifications.verified_at",
        ),
        "Rejection reason": Field(
            meaning="Why the verification was rejected, masked for a role that does not see identity documents.",  # noqa: E501
            source="kyc_verifications.rejection_reason",
        ),
        "Review answer": Field(
            meaning="The last review answer Sumsub gave.",
            source="kyc_verifications.last_review_answer",
        ),
        "Manual review": Field(
            meaning="Yes when a person must review the file; empty when not.",
            source="kyc_verifications.manual_review_required",
        ),
        "Needs attention": Field(
            meaning="Why the account needs a look: no verification started, rejected, waiting for a manual review, or documents sent over 7 days ago and undecided.",  # noqa: E501
            source="kyc_verifications, kyc_webhook_events",
        ),
    },
    "R-29": {
        "Account id": Field(
            meaning="The member's account id, the same in every month, to follow one member from month to month.",  # noqa: E501
            source="snapshot_holdings.user_id, snapshot_wallet_balances.user_id, snapshot_installment_arrears.user_id",  # noqa: E501
        ),
        "Member": Field(
            meaning="The member's name today, masked for a role that does not see personal data.",
            source="users.full_name",
        ),
        "Member email": Field(
            meaning="The member's email today, masked for a role that does not see personal data.",
            source="users.email",
        ),
        "Property": Field(
            meaning="The property's name today.",
            source="properties.title",
        ),
        "Units": Field(
            meaning="The units the member held in the property at the end of the month: every unit movement up to that moment added up.",  # noqa: E501
            source="snapshot_holdings.units, rebuilt from ownership_ledger.units before the first snapshot",  # noqa: E501
        ),
        "Unit price at the month end (USD)": Field(
            meaning="The unit price in force at the end of the month: the last price change before it, else the price the first later change replaced, else today's price.",  # noqa: E501
            source="snapshot_holdings.unit_price, property_prices.price, property_prices.previous_price, properties.unit_price",  # noqa: E501
        ),
        "Value (USD)": Field(
            meaning="Units times the unit price at the end of the month.",
            source="worked out from the two columns before it",
        ),
        "Wallet balance (USD)": Field(
            meaning="The member's wallet balance at the end of the month: today's balance less every wallet movement after that moment, as in an investor's statement.",  # noqa: E501
            source="snapshot_wallet_balances.balance, rebuilt from wallets.balance and transactions.amount before the first snapshot",  # noqa: E501
        ),
        "Plan": Field(
            meaning="The installment plan the overdue installment belongs to.",
            source="snapshot_installment_arrears.plan_id",
        ),
        "Installment": Field(
            meaning="Which installment of the plan: Down payment, or its number.",
            source="snapshot_installment_arrears.seq",
        ),
        "Due": Field(
            meaning="The day the installment was due.",
            source="snapshot_installment_arrears.due_date",
        ),
        "Amount (USD)": Field(
            meaning="The installment's amount with its fee, due and not paid at the end of the month.",  # noqa: E501
            source="snapshot_installment_arrears.amount",
        ),
        "Days late at the month end": Field(
            meaning="Days from the due day to the month's last day.",
            source="worked out from snapshot_installment_arrears.due_date",
        ),
    },
    "R-27": {
        "Screen": Field(
            meaning="The executive dashboard screen that shows the indicator, or the Control Center page for one the dashboard shows on no screen of its own.",  # noqa: E501
            source="the executive dashboard's screens",
        ),
        "Indicator code": Field(
            meaning="The indicator's code in the indicator register (K-01 … K-26).",
            source="the indicator register (S-50)",
        ),
        "Indicator": Field(
            meaning="The figure's name, as on its dashboard card.",
            source="the executive dashboard's figures",
        ),
        "Measured": Field(
            meaning="Over the period: counted between the period's two dates and compared with the period just before, of the same length. As it stands now: as at the moment the file was made, with no comparison.",  # noqa: E501
            source="the figure's definition",
        ),
        "Currency": Field(
            meaning="The currency of a money figure, one line per currency; amounts in different currencies are never added together. Empty for a count, units, hours or a share of a count; a share of money keeps its currency.",  # noqa: E501
            source="the currency of the records counted",
        ),
        "This period": Field(
            meaning="The figure for the period chosen, worked out over the same records its card opens; for a share, the percentage.",  # noqa: E501
            source="the figure's records (each figure's tables in the indicator register)",
        ),
        "The period before": Field(
            meaning="The same figure for the period just before, of the same length; empty for a figure of what stands now.",  # noqa: E501
            source="the figure's records in the period before",
        ),
        "Difference": Field(
            meaning="This period less the period before; for a share, in percentage points.",
            source="worked out from the two columns before it",
        ),
        "Difference (%)": Field(
            meaning="The difference as a percentage of the period before; empty when the period before is zero, or for hours and shares.",  # noqa: E501
            source="worked out from the columns before it",
        ),
        "What it counts": Field(
            meaning="What the figure counts, in words, as the dashboard explains it.",
            source="the figure's definition",
        ),
    },
    "R-25": {
        "Section": Field(
            meaning="The part of the pack the line is in: growth, sales, collection and revenue; the property portfolio; investor activity; installments and arrears; the secondary market, liquidity and brokerage; the financial and the ownership reconciliation; then the attachments.",  # noqa: E501
            source="the funding pack's sections (REQ-116, REQ-117)",
        ),
        "Item": Field(
            meaning="The indicator, check or document: each listing and each document of a listing by name, and each approved report by its code.",  # noqa: E501
            source="the executive dashboard's figures, the reconciliation checks, the data quality checks and the listings' documents",  # noqa: E501
        ),
        "Indicator code": Field(
            meaning="The indicator's code in the indicator register (K-01 … K-30); empty for a check or a document.",  # noqa: E501
            source="the indicator register",
        ),
        "Measured": Field(
            meaning="Over the period: counted between the period's two dates. As it stands now: as at the moment the file was made, the reconciliation and completion checks included.",  # noqa: E501
            source="the figure's definition",
        ),
        "Currency": Field(
            meaning="The currency of a money figure, one line per currency; amounts in different currencies are never added together. Empty for a count.",  # noqa: E501
            source="the currency of the records counted",
        ),
        "Value": Field(
            meaning="The figure, or for a check the records that break its rule (none is the expected answer), for a group of documents how many there are, and for an approved report its rows.",  # noqa: E501
            source="the figure's records, reconciliation_service and the data quality checks",
        ),
        "The period before": Field(
            meaning="For an indicator over the period, the same figure for the period just before, of the same length; empty otherwise.",  # noqa: E501
            source="the figure's records in the period before",
        ),
        "Difference": Field(
            meaning="The value less the period before; for a share, in percentage points.",
            source="worked out from the two columns before it",
        ),
        "Difference (%)": Field(
            meaning="The difference as a percentage of the period before; empty when the period before is zero, or for hours and shares.",  # noqa: E501
            source="worked out from the columns before it",
        ),
        "Details": Field(
            meaning="What the line counts, in words; for a listing its units, country, developer and state; for a document its listing, kind, issuer and dates; for an approved report its title, date and fingerprint.",  # noqa: E501
            source="the figure's definition and the records it reads",
        ),
    },
    "R-26": {
        "Section": Field(
            meaning="The part of the pack the line is in: growth, sales, collection and revenue; the property portfolio; investor activity; installments and arrears; the secondary market, liquidity and brokerage; the financial and the ownership reconciliation; then the attachments.",  # noqa: E501
            source="the funding pack's sections (REQ-116, REQ-117)",
        ),
        "Item": Field(
            meaning="The indicator, check or group of documents, in totals: no listing, person or document by name.",  # noqa: E501
            source="the executive dashboard's figures, the reconciliation checks, the data quality checks and the listings' documents",  # noqa: E501
        ),
        "Indicator code": Field(
            meaning="The indicator's code in the indicator register (K-01 … K-30); empty for a check or a document.",  # noqa: E501
            source="the indicator register",
        ),
        "Measured": Field(
            meaning="Over the period: counted between the period's two dates. As it stands now: as at the moment the file was made, the reconciliation and completion checks included.",  # noqa: E501
            source="the figure's definition",
        ),
        "Currency": Field(
            meaning="The currency of a money figure, one line per currency; amounts in different currencies are never added together. Empty for a count.",  # noqa: E501
            source="the currency of the records counted",
        ),
        "Value": Field(
            meaning="The figure, or for a check the records that break its rule (none is the expected answer), for a group of documents how many there are, and for an approved report its rows.",  # noqa: E501
            source="the figure's records, reconciliation_service and the data quality checks",
        ),
        "The period before": Field(
            meaning="For an indicator over the period, the same figure for the period just before, of the same length; empty otherwise.",  # noqa: E501
            source="the figure's records in the period before",
        ),
        "Difference": Field(
            meaning="The value less the period before; for a share, in percentage points.",
            source="worked out from the two columns before it",
        ),
        "Difference (%)": Field(
            meaning="The difference as a percentage of the period before; empty when the period before is zero, or for hours and shares.",  # noqa: E501
            source="worked out from the columns before it",
        ),
        "Details": Field(
            meaning="What the line counts, in words. The file is checked before it is made: no name, email, bank account, phone number, record id or link.",  # noqa: E501
            source="the figure's definition and the records it reads",
        ),
    },
    "R-30": {
        "Reference": Field(
            meaning="The expense's number (EXP-).",
            source="expenses.ref",
        ),
        "Date": Field(
            meaning="The day the expense was incurred; the period filter reads it.",
            source="expenses.expense_date",
        ),
        "Description": Field(
            meaning="What the expense is for, as entered.",
            source="expenses.description",
        ),
        "Category": Field(
            meaning="The expense's category from the records lists.",
            source="cc_lists.name (by the record's expenses.category_id)",
        ),
        "Paid to": Field(
            meaning="Who is paid, as entered (a person, a company or a service).",
            source="expenses.beneficiary",
        ),
        "Provider": Field(
            meaning="The service provider the expense is with, when it is one.",
            source="providers.name (by expenses.provider_id)",
        ),
        "Requested by": Field(
            meaning="Who asked for the expense, as entered.",
            source="expenses.requested_by",
        ),
        "Platform": Field(
            meaning="The platform that bears the expense (PropShare, BRX or shared).",
            source="cc_lists.name (by the record's expenses.platform_id)",
        ),
        "Legal entity": Field(
            meaning="The company that bears the expense.",
            source="cc_lists.name (by the record's expenses.entity_id)",
        ),
        "Department": Field(
            meaning="The department the expense belongs to.",
            source="cc_lists.name (by the record's expenses.department_id)",
        ),
        "Property": Field(
            meaning="The property the expense is for, when it is for one.",
            source="properties.title (by expenses.property_id)",
        ),
        "Project": Field(
            meaning="The project the expense is for, as entered.",
            source="expenses.project",
        ),
        "Currency": Field(
            meaning="The currency of the amount, tax and total.",
            source="expenses.currency",
        ),
        "Amount": Field(
            meaning="The amount before tax, in the expense's currency.",
            source="expenses.amount",
        ),
        "Tax": Field(
            meaning="The tax on the expense, in its currency.",
            source="expenses.tax",
        ),
        "Total": Field(
            meaning="The amount plus the tax, in the expense's currency.",
            source="expenses.total",
        ),
        "Rate to USD": Field(
            meaning="The exchange rate used to turn the total into US dollars.",
            source="expenses.fx_rate",
        ),
        "Rate date": Field(
            meaning="The day of the exchange rate used.",
            source="expenses.fx_date",
        ),
        "Total (USD)": Field(
            meaning="The total in US dollars at that rate; empty while no rate is known.",
            source="expenses.total_usd",
        ),
        "Paid": Field(
            meaning="What was paid so far, in the expense's currency.",
            source="sum of expense_payments.amount",
        ),
        "Remaining": Field(
            meaning="The total less what was paid, in the expense's currency.",
            source="expenses.total less the payments",
        ),
        "Paid (USD)": Field(
            meaning="What was paid so far, in US dollars at the expense's rate.",
            source="sum of expense_payments.amount times expenses.fx_rate",
        ),
        "Remaining (USD)": Field(
            meaning="What is still to pay, in US dollars at the expense's rate.",
            source="expenses.total_usd less Paid (USD)",
        ),
        "Due date": Field(
            meaning="The day the expense must be paid by.",
            source="expenses.due_date",
        ),
        "Last paid on": Field(
            meaning="The day of the latest payment.",
            source="max of expense_payments.paid_on",
        ),
        "Status": Field(
            meaning="Where the expense stands: draft, in review, approved, partly paid, paid, rejected or cancelled.",  # noqa: E501
            source="expenses.status",
        ),
        "Reason": Field(
            meaning="Why it was rejected, cancelled or corrected, as written by the person who did it.",  # noqa: E501
            source="expenses.status_reason",
        ),
        "Source": Field(
            meaning="How the expense was made: by hand, from a recurring template, from provider fees or from a renewal.",  # noqa: E501
            source="expenses.source",
        ),
        "Documents": Field(
            meaning="How many documents the record has now; an older version replaced by a newer one is not counted.",  # noqa: E501
            source="cc_files (is_current, section expense)",
        ),
    },
    "R-31": {
        "Expense": Field(
            meaning="The number of the expense the payment is for (EXP-).",
            source="expenses.ref (by expense_payments.expense_id)",
        ),
        "Description": Field(
            meaning="What the expense is for.",
            source="expenses.description",
        ),
        "Paid on": Field(
            meaning="The day of the payment; the period filter reads it (cash basis).",
            source="expense_payments.paid_on",
        ),
        "Currency": Field(
            meaning="The expense's currency, in which the payment is made.",
            source="expenses.currency",
        ),
        "Amount": Field(
            meaning="The amount paid, in the expense's currency.",
            source="expense_payments.amount",
        ),
        "Amount (USD)": Field(
            meaning="The amount paid in US dollars at the expense's rate; empty while no rate is known.",  # noqa: E501
            source="expense_payments.amount times expenses.fx_rate",
        ),
        "Method": Field(
            meaning="How it was paid (bank transfer, card, cash and so on).",
            source="cc_lists.name (by the record's expense_payments.method_id)",
        ),
        "Account": Field(
            meaning="The account it was paid from, masked for a role that does not see bank details.",  # noqa: E501
            source="expense_payments.account",
        ),
        "Transfer reference": Field(
            meaning="The bank transfer number or transaction reference.",
            source="expense_payments.transfer_ref",
        ),
        "Due date": Field(
            meaning="The expense's due date, beside the payment to compare.",
            source="expenses.due_date",
        ),
        "Platform": Field(
            meaning="The platform that bears the expense.",
            source="cc_lists.name (by the record's expenses.platform_id)",
        ),
        "Legal entity": Field(
            meaning="The company that bears the expense.",
            source="cc_lists.name (by the record's expenses.entity_id)",
        ),
        "Category": Field(
            meaning="The expense's category.",
            source="cc_lists.name (by the record's expenses.category_id)",
        ),
    },
    "R-32": {
        "Group": Field(
            meaning="The category, platform, entity, provider, department or month the line adds up; Not set for expenses without one.",  # noqa: E501
            source="the expense column chosen to group by",
        ),
        "Expenses": Field(
            meaning="How many approved, partly paid or paid expenses are in the group.",
            source="count of expenses",
        ),
        "Due (USD)": Field(
            meaning="Their totals in US dollars.",
            source="sum of expenses.total_usd",
        ),
        "Paid (USD)": Field(
            meaning="What was paid on them, in US dollars at each expense's rate.",
            source="sum of expense_payments.amount times expenses.fx_rate",
        ),
        "Remaining (USD)": Field(
            meaning="Due less paid.",
            source="worked out from the two columns before it",
        ),
        "Without a rate": Field(
            meaning="How many of them have no exchange rate yet and are therefore not in the US dollar figures.",  # noqa: E501
            source="count of expenses with no expenses.total_usd",
        ),
    },
    "R-33": {
        "Reference": Field(
            meaning="The fee's number (FEE-).",
            source="provider_fees.ref",
        ),
        "Provider": Field(
            meaning="The service provider that charged the fee.",
            source="providers.name (by provider_fees.provider_id)",
        ),
        "Service": Field(
            meaning="The provider's service the fee is for.",
            source="provider_fees.service",
        ),
        "Kind": Field(
            meaning="Fee, refund, adjustment or reversal; a refund or a reversal lowers the cost.",
            source="provider_fees.kind",
        ),
        "Charged": Field(
            meaning="How the fee is charged: per operation, a percentage, monthly, yearly or by usage.",  # noqa: E501
            source="provider_fees.basis",
        ),
        "Platform": Field(
            meaning="The platform the fee belongs to.",
            source="cc_lists.name (by the record's provider_fees.platform_id)",
        ),
        "Legal entity": Field(
            meaning="The company that bears the fee.",
            source="cc_lists.name (by the record's provider_fees.entity_id)",
        ),
        "Fee date": Field(
            meaning="The day the fee was taken; the period filter reads it.",
            source="provider_fees.fee_date",
        ),
        "Invoice date": Field(
            meaning="The day of the provider's invoice.",
            source="provider_fees.invoice_date",
        ),
        "Due date": Field(
            meaning="The day the fee must be paid by, when it is invoiced.",
            source="provider_fees.due_date",
        ),
        "Paid on": Field(
            meaning="The day it was paid.",
            source="provider_fees.paid_date",
        ),
        "Payment state": Field(
            meaning="Whether the fee was paid, is due, or was taken from the payment itself.",
            source="provider_fees.payment_status",
        ),
        "Currency": Field(
            meaning="The currency of the fee, tax and total.",
            source="provider_fees.currency",
        ),
        "Fee": Field(
            meaning="The fee before tax, in its currency.",
            source="provider_fees.amount",
        ),
        "Tax": Field(
            meaning="The tax on the fee.",
            source="provider_fees.tax",
        ),
        "Total": Field(
            meaning="The fee plus the tax, in its currency.",
            source="provider_fees.total",
        ),
        "Rate to USD": Field(
            meaning="The exchange rate used to turn the total into US dollars.",
            source="provider_fees.fx_rate",
        ),
        "Rate date": Field(
            meaning="The day of the exchange rate used.",
            source="provider_fees.fx_date",
        ),
        "Total (USD)": Field(
            meaning="The total in US dollars at that rate; empty while no rate is known.",
            source="provider_fees.total_usd",
        ),
        "Cost (USD)": Field(
            meaning="The total in US dollars as a cost: negative for a refund or a reversal.",
            source="provider_fees.total_usd, signed by provider_fees.kind",
        ),
        "Gross amount": Field(
            meaning="The amount of the operation the fee was taken from.",
            source="provider_fees.gross_amount",
        ),
        "Net received": Field(
            meaning="What arrived after the fee.",
            source="provider_fees.net_amount",
        ),
        "Borne by": Field(
            meaning="Who bears the fee: the platform, the investor, the owner or shared.",
            source="provider_fees.borne_by",
        ),
        "Operation reference": Field(
            meaning="The provider's reference of the operation.",
            source="provider_fees.operation_ref",
        ),
        "Investor": Field(
            meaning="The email of the investor whose payment it was, masked for a role that does not see personal data.",  # noqa: E501
            source="users.email (by provider_fees.investor_id)",
        ),
        "Property": Field(
            meaning="The property the payment was for.",
            source="properties.title (by provider_fees.property_id)",
        ),
        "Source": Field(
            meaning="How the fee was recorded: by hand, from a provider's file, from Stripe, or estimated from operations.",  # noqa: E501
            source="provider_fees.source",
        ),
        "Source reference": Field(
            meaning="The fee's reference at its source; the same reference twice is one fee.",
            source="provider_fees.source_ref",
        ),
        "Estimated": Field(
            meaning="Yes while the fee is an estimate waiting for the provider's invoice.",
            source="provider_fees.estimated",
        ),
        "Expense": Field(
            meaning="The expense the fee was posted to (EXP-); a posted fee is counted through that expense only.",  # noqa: E501
            source="expenses.ref (by provider_fees.expense_id)",
        ),
        "Voided": Field(
            meaning="Why the fee was voided, when it was; a voided fee is not counted.",
            source="provider_fees.void_reason",
        ),
        "Documents": Field(
            meaning="How many documents the record has now; an older version replaced by a newer one is not counted.",  # noqa: E501
            source="cc_files (is_current, section fee)",
        ),
    },
    "R-34": {
        "Provider": Field(
            meaning="The service provider.",
            source="providers.name",
        ),
        "Service": Field(
            meaning="The provider's service; All services is the provider's whole line.",
            source="provider_fees.service",
        ),
        "Fees": Field(
            meaning="How many fees are counted.",
            source="count of provider_fees, voided ones left out",
        ),
        "Cost (USD)": Field(
            meaning="Their cost in US dollars, refunds and reversals taken off.",
            source="sum of provider_fees.total_usd, signed by provider_fees.kind",
        ),
        "Revenue lines": Field(
            meaning="The platform's fee lines this provider serves, as set on the provider.",
            source="providers.revenue_kinds",
        ),
        "Revenue (USD)": Field(
            meaning="The platform revenue of those lines in the period.",
            source="the platform revenue lines (view 0054) of those kinds",
        ),
        "Revenue less cost (USD)": Field(
            meaning="The revenue less the cost.",
            source="worked out from the columns before it",
        ),
    },
    "R-35": {
        "Reference": Field(
            meaning="The asset's number (AST-).",
            source="tech_assets.ref",
        ),
        "Name": Field(
            meaning="The asset's name (a domain, a server, a service and so on).",
            source="tech_assets.name",
        ),
        "Category": Field(
            meaning="The kind of asset.",
            source="cc_lists.name (by the record's tech_assets.category_id)",
        ),
        "Provider": Field(
            meaning="The provider of the asset or service.",
            source="providers.name (by tech_assets.provider_id)",
        ),
        "Platforms": Field(
            meaning="The platforms that use it.",
            source="cc_lists.name (by the record's tech_assets.platform_ids)",
        ),
        "Importance": Field(
            meaning="How critical it is: low, medium, high or critical.",
            source="tech_assets.criticality",
        ),
        "Legal entity": Field(
            meaning="The company that holds it.",
            source="cc_lists.name (by the record's tech_assets.entity_id)",
        ),
        "Responsible": Field(
            meaning="The email of the person responsible for it.",
            source="users.email (by tech_assets.owner_id)",
        ),
        "Administrators": Field(
            meaning="Who manages it, as entered.",
            source="tech_assets.administrators",
        ),
        "Subscription / contract no.": Field(
            meaning="The subscription or contract number with the provider.",
            source="tech_assets.subscription_no",
        ),
        "Start date": Field(
            meaning="The day the subscription or contract started.",
            source="tech_assets.start_date",
        ),
        "End date": Field(
            meaning="The day it ends.",
            source="tech_assets.end_date",
        ),
        "Renewal date": Field(
            meaning="The day it renews, when different from the end date.",
            source="tech_assets.renewal_date",
        ),
        "Billing cycle": Field(
            meaning="How often it is billed: monthly, yearly or other.",
            source="tech_assets.billing_cycle",
        ),
        "Currency": Field(
            meaning="The currency of the cost.",
            source="tech_assets.currency",
        ),
        "Cost": Field(
            meaning="The cost of one billing cycle, in its currency.",
            source="tech_assets.cost",
        ),
        "Auto renewal": Field(
            meaning="Yes when it renews by itself.",
            source="tech_assets.auto_renew",
        ),
        "Status": Field(
            meaning="Active, due (inside the alert window), overdue, suspended or cancelled.",
            source="tech_assets.status, with due and overdue worked out from the next renewal",
        ),
        "Days left": Field(
            meaning="Days until the next renewal; negative when it is late.",
            source="tech_renewals.due_date less today",
        ),
        "Next renewal": Field(
            meaning="The due date of the next open renewal.",
            source="tech_renewals.due_date",
        ),
        "Assignee": Field(
            meaning="The email of the person who must do the next renewal.",
            source="users.email (by tech_renewals.assignee_id)",
        ),
        "Secrets kept in": Field(
            meaning="Where its passwords are kept (the vault's name only; no password is kept here).",  # noqa: E501
            source="tech_assets.secret_vault",
        ),
        "May open the secrets": Field(
            meaning="Who may open them, as entered.",
            source="tech_assets.secret_holders",
        ),
        "Backup owner": Field(
            meaning="Who looks after its backups.",
            source="tech_assets.backup_owner",
        ),
        "Backup location": Field(
            meaning="Where the backups are kept.",
            source="tech_assets.backup_location",
        ),
        "Backup frequency": Field(
            meaning="How often a backup is made.",
            source="tech_assets.backup_frequency",
        ),
        "Last restore test": Field(
            meaning="The day a backup was last restored as a test.",
            source="tech_assets.last_restore_test",
        ),
        "Restore result": Field(
            meaning="How that test went.",
            source="tech_assets.last_restore_result",
        ),
        "Documents": Field(
            meaning="How many documents the record has now; an older version replaced by a newer one is not counted.",  # noqa: E501
            source="cc_files (is_current, section asset)",
        ),
    },
    "R-36": {
        "Renewal": Field(
            meaning="The renewal's number (RNW-).",
            source="tech_renewals.ref",
        ),
        "Asset": Field(
            meaning="The number of the asset to renew (AST-).",
            source="tech_assets.ref (by tech_renewals.asset_id)",
        ),
        "Name": Field(
            meaning="The asset's name.",
            source="tech_assets.name",
        ),
        "Importance": Field(
            meaning="How critical the asset is.",
            source="tech_assets.criticality",
        ),
        "Due date": Field(
            meaning="The day the renewal is due.",
            source="tech_renewals.due_date",
        ),
        "Days left": Field(
            meaning="Days until it is due; negative when it is late.",
            source="tech_renewals.due_date less today",
        ),
        "Overdue": Field(
            meaning="Yes when the due date has passed and it was not done.",
            source="tech_renewals.due_date and tech_renewals.status",
        ),
        "Amount": Field(
            meaning="The expected amount of the renewal.",
            source="tech_renewals.amount",
        ),
        "Currency": Field(
            meaning="The currency of the amount.",
            source="tech_renewals.currency",
        ),
        "Auto renewal": Field(
            meaning="Yes when the asset renews by itself.",
            source="tech_assets.auto_renew",
        ),
        "Assignee": Field(
            meaning="The email of the person who must do it.",
            source="users.email (by tech_renewals.assignee_id)",
        ),
        "Alerts sent": Field(
            meaning="The alerts already sent, by days before the due date.",
            source="tech_renewals.alerts_sent",
        ),
    },
    "R-37": {
        "Reference": Field(
            meaning="The right's number (RGT-).",
            source="rights_records.ref",
        ),
        "Covers": Field(
            meaning="What the right is over: a platform, a domain, a trademark, code, content and so on.",  # noqa: E501
            source="rights_records.subject_type",
        ),
        "Title": Field(
            meaning="The right's title.",
            source="rights_records.title",
        ),
        "Kind of right": Field(
            meaning="Ownership, licence, use, management and so on.",
            source="rights_records.right_type",
        ),
        "Holder": Field(
            meaning="Who holds the right.",
            source="rights_records.holder",
        ),
        "Contracting party": Field(
            meaning="The other party of the contract.",
            source="rights_records.contracting_party",
        ),
        "Delegate": Field(
            meaning="Who acts for the holder, when someone does.",
            source="rights_records.delegate",
        ),
        "Platform": Field(
            meaning="The platform it concerns.",
            source="cc_lists.name (by the record's rights_records.platform_id)",
        ),
        "Asset": Field(
            meaning="The technical asset it is over (AST-).",
            source="tech_assets.ref (by rights_records.asset_id)",
        ),
        "Provider": Field(
            meaning="The provider involved.",
            source="providers.name (by rights_records.provider_id)",
        ),
        "Document no.": Field(
            meaning="The number of the document that proves the right.",
            source="rights_records.document_no",
        ),
        "Document date": Field(
            meaning="The date of that document.",
            source="rights_records.document_date",
        ),
        "Version": Field(
            meaning="The version of that document.",
            source="rights_records.document_version",
        ),
        "Status": Field(
            meaning="Active, expiring, expired, in dispute or ended.",
            source="rights_records.status, with expiring and expired worked out from rights_records.expires_on",  # noqa: E501
        ),
        "Starts on": Field(
            meaning="The day the right starts.",
            source="rights_records.starts_on",
        ),
        "Expires on": Field(
            meaning="The day it expires.",
            source="rights_records.expires_on",
        ),
        "Renews on": Field(
            meaning="The day it must be renewed.",
            source="rights_records.renews_on",
        ),
        "Repository": Field(
            meaning="Where the code is kept, for a right over code.",
            source="rights_records.repository",
        ),
        "Code version": Field(
            meaning="The version of the code handed over.",
            source="rights_records.code_version",
        ),
        "Backup location": Field(
            meaning="Where a copy is kept.",
            source="rights_records.backup_location",
        ),
        "Backup custodian": Field(
            meaning="Who keeps that copy.",
            source="rights_records.backup_custodian",
        ),
        "Handover minutes": Field(
            meaning="The reference of the handover minutes.",
            source="rights_records.handover_ref",
        ),
        "May modify": Field(
            meaning="Who may change it.",
            source="rights_records.may_modify",
        ),
        "May operate": Field(
            meaning="Who may run it.",
            source="rights_records.may_operate",
        ),
        "May transfer": Field(
            meaning="Who may transfer it.",
            source="rights_records.may_transfer",
        ),
        "Review": Field(
            meaning="Where the right's review stands: not sent, waiting, verified or with issues.",
            source="rights_records.review_status",
        ),
        "Reviewer": Field(
            meaning="The email of the person it was sent to for review.",
            source="users.email (by rights_records.reviewer_id)",
        ),
        "File complete": Field(
            meaning="Yes when every document its kind needs is approved and in force.",
            source="cc_files (section right) against the documents the kind of right needs",
        ),
        "Documents approved": Field(
            meaning="How many of the needed documents are approved, of how many.",
            source="cc_files.review_status (section right, current versions)",
        ),
        "Missing or waiting": Field(
            meaning="The needed documents not approved yet, each with where it stands.",
            source="cc_files.review_status (section right, current versions)",
        ),
        "Responsible": Field(
            meaning="The email of the person responsible for the right.",
            source="users.email (by rights_records.responsible_id)",
        ),
    },
    "R-38": {
        "Line": Field(
            meaning="Revenue, expenses, service providers' fees, the operating result, promotions, or what is incomplete.",  # noqa: E501
            source="the operating result's definition",
        ),
        "Group": Field(
            meaning="The revenue kind, the expense category, the provider, or the record's number for an incomplete line.",  # noqa: E501
            source="the platform revenue lines, expenses.category_id, provider_fees.provider_id",
        ),
        "Records": Field(
            meaning="How many records the line adds up.",
            source="count of expenses or provider_fees",
        ),
        "Amount (USD)": Field(
            meaning="The line's amount in US dollars; costs are negative.",
            source="the platform revenue lines (view 0054), expenses.total_usd or expense_payments, provider_fees.total_usd",  # noqa: E501
        ),
    },
}
