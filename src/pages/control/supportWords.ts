/** Words for the requests and exceptions pages (S-43 / S-44). */

export const DESK_STATES = ["open", "in_progress", "waiting_user", "resolved", "closed"] as const;

export const DESK_STATE_WORD: Record<string, string> = {
  open: "Open",
  in_progress: "Being handled",
  waiting_user: "Waiting for the customer",
  resolved: "Handled and resolved",
  closed: "Closed",
};

export const PRIORITY_WORD: Record<string, string> = {
  low: "Low priority",
  normal: "Normal priority",
  high: "High priority",
  urgent: "Urgent priority",
};

/** The trigger that opened an exception (the server's ``TYPES``). */
export const EXCEPTION_TYPES = [
  "payment_unlinked",
  "installment",
  "withdrawal",
  "payout_failed",
  "bank_claim",
  "provider_payment",
  "reconciliation",
  "other",
] as const;

export const EXCEPTION_WORD: Record<string, string> = {
  payment_unlinked: "Confirmed payment not applied to a purchase",
  installment: "Overdue installment",
  withdrawal: "Withdrawal not paid",
  payout_failed: "Payout failed",
  bank_claim: "Bank transfer not confirmed",
  provider_payment: "Payment stuck at the provider",
  reconciliation: "Ledger difference",
  other: "Other cases",
};

export const OUTCOME_WORD: Record<string, string> = {
  fixed: "Problem fixed",
  no_action_needed: "No action needed",
  refunded: "Money refunded",
  reversed: "Operation reversed",
  duplicate: "Duplicate case",
  other: "Other outcome",
};

export const LINK_WORD: Record<string, string> = {
  payment: "Payment record",
  withdrawal: "Withdrawal record",
  installment_payment: "Installment record",
  investment: "Purchase record",
  secondary_listing: "Market offer",
  installment_plan: "Installment plan",
  reconciliation_check: "Reconciliation check",
};
