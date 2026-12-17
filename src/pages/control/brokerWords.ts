/** Words for the brokers' pages (S-24 / S-25 / S-26). */

export const COMMISSION_STATE: Record<string, string> = {
  accrued: "Accrued",
  approved: "Approved",
  paid: "Paid",
};

/** What a commission came from. */
export const COMMISSION_EVENT: Record<string, string> = {
  investment: "Purchase",
  installment_payment: "Installment paid",
  investment_platform_fee: "Purchase (older rule)",
  distribution_mgmt_fee: "Distribution (older rule)",
};

/** Where a referred investor stands. */
export const REFERRAL_STATE: Record<string, string> = {
  signed_up: "Signed up, no dealing yet",
  dealt: "Dealt",
  closed: "Account closed",
};

/** A lead the broker brought: an invited client, a property or a project. */
export const LEAD_KIND: Record<string, string> = {
  client: "Client",
  property: "Property",
  project: "Project",
};

export const LEAD_STATE: Record<string, string> = {
  invited: "Invited, not signed up",
  joined: "Signed up",
  cancelled: "Cancelled",
  new: "New",
  contacted: "Contacted",
  listed: "Listed",
  declined: "Declined",
  withdrawn: "Withdrawn by the broker",
};
