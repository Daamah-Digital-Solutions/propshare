/** The report library's words, shared by the library (S-46) and the report builder (S-47). */
import type { ExportFormat } from "@/lib/controlApi";
import { countryName } from "@/lib/residence";
import { KIND_WORD } from "./afterSalesWords";
import { REQUEST_STATE } from "./marketWords";

export const GROUPS: [string, string][] = [
  ["Management", "Management and funding"],
  ["Parties", "Investors and brokers"],
  ["Properties", "Properties"],
  ["Markets", "Markets"],
  ["Finance", "Finance"],
  ["After-sales", "After-sales"],
  ["Service", "Service and data"],
  ["Compliance", "Compliance"],
];

/** The library's report titles, as the server names them. */
export const TITLE: Record<string, string> = {
  "R-01": "Investors",
  "R-02": "An investor's investments (units statement)",
  "R-03": "An investor's installments",
  "R-04": "A wallet statement",
  "R-05": "An investor's withdrawals",
  "R-06": "Properties",
  "R-07": "A property's buyers",
  "R-08": "A property's prices and valuations",
  "R-09": "A property's rental returns and distributions",
  "R-10": "Developer and owner sales",
  "R-11": "A broker's statement",
  "R-12": "All brokers",
  "R-13": "Secondary market trades",
  "R-14": "A liquidity provider's statement",
  "R-15": "Liquidity market",
  "R-16": "Payments register",
  "R-17": "Reconciliation result",
  "R-18": "Platform revenue",
  "R-19": "Client money and the parties' dues",
  "R-20": "Certificates and the watchlist",
  "R-21": "After-sales",
  "R-22": "Requests and support",
  "R-23": "Exceptions",
  "R-24": "Data quality",
  "R-25": "Funding pack (internal)",
  "R-26": "Funding pack (external)",
  "R-27": "Executive summary",
  "R-28": "Documents and verification",
  "R-29": "As at the end of a month",
};

export const SCOPE: Record<string, string> = {
  investor: "Investor account id",
  property: "Property id",
  broker: "Broker account id",
  provider: "Liquidity provider account id",
};

export const FORMAT: Record<ExportFormat, string> = {
  csv: "CSV",
  xlsx: "Excel",
  pdf: "PDF",
};

export const CHOICE_WORD: Record<string, Record<string, string>> = {
  kind: {
    ...KIND_WORD,
    holdings: "Holdings",
    wallets: "Wallet balances",
    arrears: "Overdue installments",
  },
  state: REQUEST_STATE,
};

export const CHOICE_LABEL: Record<string, string> = {
  Kind: "Kind",
  State: "State",
  "Which list": "Which list",
  Month: "Month",
  "Country of the property": "Country of the property",
  "Investor's country of residence": "Investor's country of residence",
};

/** The country choices (R-27): every country, or one ISO code named in the reader's language. */
const COUNTRY_CHOICE = new Set(["property_country", "investor_country"]);

export function choiceWord(name: string, value: string): string {
  if (COUNTRY_CHOICE.has(name)) return value === "all" ? "Every country" : countryName(value);
  return CHOICE_WORD[name]?.[value] ?? value;
}

/** A list's choices in the order they read: countries by name, every country first. */
export function choiceOrder(name: string, values: string[]): string[] {
  if (!COUNTRY_CHOICE.has(name)) return values;
  const first = values.filter((v) => v === "all");
  const rest = values
    .filter((v) => v !== "all")
    .sort((a, b) => choiceWord(name, a).localeCompare(choiceWord(name, b)));
  return [...first, ...rest];
}
