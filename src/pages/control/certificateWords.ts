/** Words for the certificates register (S-41). */

export const CERT_STATE_WORD: Record<string, string> = {
  valid: "In force",
  superseded: "Replaced by a newer one",
  revoked: "Certificate revoked",
  all: "All",
};

export const CERT_PAYMENT_WORD: Record<string, string> = {
  final: "Final (fully paid)",
  provisional: "Provisional (plan running)",
  unknown: "Not recorded",
};

export const WATCH_WORD: Record<string, string> = {
  missing: "Units held, no valid certificate",
  outdated: "The valid certificate no longer states the holding",
  no_units: "Valid certificate, no unit held",
};

export const WHY_WORD: Record<string, string> = {
  units: "Other units",
  payment: "Final or provisional changed",
  name: "Holder's name changed",
};

/** What the holding's last unit movement came from (DF-14). */
export const CERT_SOURCE_WORD: Record<string, string> = {
  investment: "Purchase",
  installment_payment: "Installment paid",
  ownership_ledger: "Unit record",
  secondary_trade: "Secondary market trade",
  lp_position: "Liquidity provider deal",
  transfer: "Unit transfer",
  scheduled_gift: "Gift",
  family_transfer: "Family transfer",
  estate_transfer: "Estate transfer",
};
