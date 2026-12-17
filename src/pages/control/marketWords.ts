/** Words for the market pages (S-27 … S-31). */

export const OFFER_STATE: Record<string, string> = {
  active: "Offer open",
  sold: "Sold out",
  cancelled: "Offer cancelled",
  all: "All",
};

export const REQUEST_STATE: Record<string, string> = {
  open: "Open request",
  filled: "Request filled",
  cancelled: "Request cancelled",
  expired: "Request expired",
  all: "All",
};

export const ENTRY_TYPE: Record<string, string> = {
  investment: "Paid for units",
  secondary_sale: "Sale proceeds",
  fee: "Fee",
  lp_fee_share: "Provider's share of the fees",
};

export const MOVE_REASON: Record<string, string> = {
  secondary_sale: "Sold on the secondary market",
  secondary_purchase: "Bought on the secondary market",
  lp_buyback: "Sold to a liquidity provider",
  lp_acquire: "Bought by a liquidity provider",
};

export const POSITION_STATE: Record<string, string> = {
  active: "Open",
  closed: "Closed",
};
