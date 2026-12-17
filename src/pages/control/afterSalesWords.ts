/** Words for the after-sales page (S-42): each kind's tab and its states. */
import type { AfterKind } from "@/lib/controlApi";

export const AFTER_KINDS: AfterKind[] = [
  "installments",
  "returns",
  "certificates",
  "transfers",
  "balances",
  "gifts",
  "family",
  "beneficiaries",
  "claims",
];

export const KIND_WORD: Record<AfterKind, string> = {
  installments: "Installments and collection",
  returns: "Returns (distributions)",
  certificates: "Certificates",
  transfers: "Unit transfers",
  balances: "Balances",
  gifts: "Gifts",
  family: "Family accounts",
  beneficiaries: "Beneficiaries",
  claims: "Claims",
};

/** Who the two people on a record are, per kind. */
export const PARTY_WORD: Record<string, string> = {
  Investor: "Investor",
  Holder: "Holder",
  Sender: "Sender",
  Recipient: "Recipient",
  "Wallet holder": "Wallet holder",
  Giver: "Giver",
  "Family owner": "Family owner",
  Member: "Member",
  Beneficiary: "Beneficiary",
  Claimant: "Claimant",
  "Account holder": "Account holder",
};

/** What the amount is, per kind. */
export const AMOUNT_WORD: Record<string, string> = {
  "Amount due": "Amount due",
  "Net paid": "Net paid",
  Value: "Value",
  Balance: "Balance",
  "Amount given": "Amount given",
  "Transfer fee": "Transfer fee",
};

/** One word per state of each kind (the same English state reads differently per record). */
export const STATE_WORD: Record<AfterKind, Record<string, string>> = {
  installments: {
    scheduled: "Due later",
    overdue: "Past due, not paid",
    paid: "Installment paid",
    cancelled: "Installment cancelled",
  },
  returns: {
    pending: "Return pending",
    completed: "Return paid",
    failed: "Return failed",
  },
  certificates: {
    valid: "In force",
    superseded: "Replaced by a newer one",
    revoked: "Certificate revoked",
  },
  transfers: {
    scheduled: "Transfer scheduled",
    waiting: "Waiting for the recipient",
    delivered: "Transfer delivered",
    cancelled: "Transfer cancelled",
    expired: "Transfer expired",
    failed: "Transfer failed",
  },
  balances: {
    positive: "Has a balance",
    zero: "Zero balance",
    negative: "Below zero",
  },
  gifts: {
    scheduled: "Gift scheduled",
    pending: "Gift waiting for the recipient",
    executed: "Gift delivered",
    failed: "Gift failed",
    cancelled: "Gift cancelled",
    expired: "Gift expired, given back",
  },
  family: {
    completed: "Family move done",
    pending: "Family move pending",
    cancelled: "Family move cancelled",
  },
  beneficiaries: {
    pending: "Beneficiary pending",
    active: "Beneficiary active",
  },
  claims: {
    submitted: "Claim submitted",
    in_review: "Claim in review",
    needs_info: "Claim needs information",
    approved: "Claim approved",
    rejected: "Claim rejected",
  },
};

/** The investor-file tab a record opens in (the overview when none is closer). */
export const FILE_TAB: Record<AfterKind, string> = {
  installments: "installments",
  returns: "returns",
  certificates: "certificates",
  transfers: "transfers",
  balances: "wallet",
  gifts: "transfers",
  family: "transfers",
  beneficiaries: "overview",
  claims: "overview",
};
