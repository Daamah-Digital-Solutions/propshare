/** The words, formats and data hook the investor file's tabs share (S-11). */
import { useQuery } from "@tanstack/react-query";
import { ApiError } from "@/lib/api";
import { ccApi, type CcMe } from "@/lib/controlApi";

export type Tab =
  | "investments"
  | "holdings"
  | "installments"
  | "returns"
  | "certificates"
  | "exits"
  | "wallet"
  | "transfers"
  | "payouts"
  | "support"
  | "audit";

export const KYC_LABEL: Record<string, string> = {
  verified: "Verified",
  submitted: "Submitted",
  rejected: "Rejected",
  pending: "Not started",
  none: "No check",
};

/** The words for the codes the server sends; an unknown code is shown as it is. */
export const WORDS: Record<string, string> = {
  downpayment: "Down payment",
  installment: "Installment",
  final: "Final payment",
  scheduled: "Scheduled",
  paid: "Paid",
  overdue: "Overdue",
  cancelled: "Cancelled",
  active: "Active",
  completed: "Completed",
  pending_payment: "Awaiting payment",
  confirmed: "Confirmed",
  pending: "Pending",
  expired: "Expired",
  card: "Card",
  wallet: "Wallet",
  crypto: "Crypto",
  email: "Email",
  google: "Google",
  apple: "Apple",
  staff: "Opened by staff",
  rental: "Rental",
  valid: "Valid",
  superseded: "Replaced",
  revoked: "Revoked",
  provisional: "Provisional",
  sold: "Sold",
  filled: "Filled",
  delivered: "Delivered",
  waiting: "Waiting",
  failed: "Failed",
  processing: "Processing",
  approved: "Approved",
  rejected: "Rejected",
  open: "Open",
  in_progress: "In progress",
  resolved: "Resolved",
  closed: "Closed",
  sent: "Sent",
  received: "Received",
  units: "Units",
  balance: "Balance",
  plan: "Installment plan",
  bank: "Bank",
  standard: "Standard",
  instant: "Instant",
  manual: "Manual",
  stripe: "Stripe",
  deposit: "Deposit",
  withdrawal: "Withdrawal",
  investment: "Investment",
  return: "Return",
  fee: "Fee",
  refund: "Refund",
  transfer: "Transfer",
  gift: "Gift",
  referral_commission: "Referral commission",
  purchase: "Purchase",
  low: "Low",
  normal: "Normal",
  high: "High",
  urgent: "Urgent",
  fixed: "Fixed",
  no_action_needed: "No action needed",
  refunded: "Refunded",
  reversed: "Reversed",
  duplicate: "Duplicate",
  other: "Other",
  pronova: "Pronova",
  sukuk: "Sukuk",
  nowpayments: "Crypto",
  pending_review: "Awaiting review",
  secondary_sale: "Secondary sale",
  lp_deposit: "Liquidity provider deposit",
  lp_yield: "Liquidity provider yield",
  lp_fee_share: "Liquidity provider fee share",
  family_allocation: "Family allocation",
  estate_transfer: "Estate transfer",
  reinvest: "Reinvested",
  yes: "Yes",
  no: "No",
  visa: "Visa",
  mastercard: "Mastercard",
  apple_pay: "Apple Pay",
  google_pay: "Google Pay",
  pronova_token: "Pronova token",
  nova_sukuk: "Nova Sukuk",
  listing: "Listing",
  listing_editor: "Listing editor",
  content_edit: "Listing content",
  appreciation: "Appreciation",
  executed: "Executed",
  property_shares: "Units",
  waiting_user: "Waiting for the investor",
  returned: "Returned",
  verified: "Verified",
  none: "None",
};
/** The kinds of the platform's revenue lines (S-38, K-19). */
export const REVENUE_WORD: Record<string, string> = {
  purchase_fee: "Purchase fee",
  installment_fee: "Installment fee",
  secondary_market_fee: "Secondary market fee",
  liquidity_fee: "Liquidity provider market fee",
  transfer_fee: "Transfer fee",
  gift_fee: "Gift fee",
  family_transfer_fee: "Family transfer fee",
  withdrawal_fee: "Instant withdrawal fee",
  management_fee: "Management fee",
  other_fee: "Older fee, source not known",
  broker_commission: "Broker commissions",
  lp_fee_share: "Liquidity providers' share of fees",
  transfer_fee_refund: "Transfer fees given back",
  pronova_discount: "Pronova discount",
  crypto_shortfall: "Crypto payments accepted a little short",
  reinvest_discount: "Reinvestment discount",
};

export const word = (code: string | null | undefined) =>
  code ? (WORDS[code] ?? code) : "—";

/** The month that ended last, as YYYY-MM (UTC): the latest a list as at a month end reads. */
export function lastMonth(now = new Date()): string {
  const d = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), 0));
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
}

export const errorText = (e: unknown) =>
  e instanceof ApiError ? e.message : "That did not work. Try again.";

/**
 * Drops the invisible direction marks some locales (Arabic) put inside a formatted date: inside
 * a span of the other direction they shuffle its parts, and a range of two dates turns unreadable.
 */
export const plainDate = (text: string) => text.replace(/[\u200e\u200f\u061c]/g, "");

export const day = (iso: string | null) =>
  iso
    ? plainDate(
        new Date(iso).toLocaleDateString(undefined, {
          dateStyle: "medium",
          timeZone: "UTC",
        }),
      )
    : "—";

/** Amounts are USD strings from the server, shown as they are (no rounding here). */
export const usd = (v: string) => {
  const n = Number(v);
  const text = `$${Math.abs(n).toLocaleString(undefined, { minimumFractionDigits: 2 })}`;
  return n < 0 ? `-${text}` : text;
};

/** An amount in its own currency (a property is priced in one; never added across). */
export const money = (v: string | null | undefined, currency: string) => {
  if (v === null || v === undefined) return "—";
  const n = Number(v);
  const text = Math.abs(n).toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${n < 0 ? "-" : ""}${text} ${currency}`;
};

/** One tab's data, fetched when the tab is first opened. */
export function useTab<T>(
  id: string,
  tab: Tab,
  extra: Record<string, string> = {},
) {
  return useQuery({
    queryKey: ["cc", "investor", id, tab, extra],
    queryFn: () => ccApi.investorTab<T>(id, tab, extra),
  });
}

/** Whether this role gets the statements box (S-12): it downloads from the investor file and
 * sees personal data, since a statement names the investor. */
export function opensStatements(me: CcMe): boolean {
  return me.areas.parties?.export === true && me.sees.includes("personal");
}
