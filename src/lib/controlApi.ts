/**
 * Control Center API (/api/v1/cc, staff only). The server decides every right and masks every
 * value it may not show; these types only describe what comes back.
 */
import { toast } from "sonner";

import { ApiError, apiRequest, fetchBlob } from "@/lib/api";

export type CcAccess = "none" | "view" | "act";

export type CcArea =
  | "overview"
  | "reports"
  | "parties"
  | "properties"
  | "finance"
  | "after_sales"
  | "compliance"
  | "support"
  | "audit"
  | "staff"
  | "costs"
  | "tech"
  | "rights";

/** What a role may do in one area. Approve and preview count only where it views the area. */
export interface CcAreaRights {
  access: CcAccess;
  export: boolean;
  /** approves records (expenses, rights, documents) in the area */
  approve?: boolean;
  /** opens documents on screen (not only downloads them) */
  preview?: boolean;
  /** the approval ceiling in USD, when there is one */
  limit?: string | null;
}

export interface CcMe {
  user_id: string;
  email: string;
  roles: { key: string; name: string }[];
  areas: Record<CcArea, CcAreaRights>;
  /** kinds of data shown unmasked: personal, bank, documents */
  sees: string[];
  /** two-factor sign-in on for the account (off: the center suggests turning it on) */
  two_factor?: boolean;
}

/** Area names and what each covers, in the order the menu shows them. */
export const CC_AREAS: { key: CcArea; label: string; covers: string }[] = [
  {
    key: "overview",
    label: "Executive dashboard",
    covers: "The platform's numbers at a glance",
  },
  {
    key: "reports",
    label: "Reports",
    covers: "Report library, history and the funding pack",
  },
  {
    key: "parties",
    label: "Investors and parties",
    covers: "Investor, owner, broker and provider files",
  },
  {
    key: "properties",
    label: "Properties and listings",
    covers: "Listings, projects, developers and owners",
  },
  {
    key: "finance",
    label: "Finance",
    covers: "Payments, wallets, withdrawals, reconciliation and revenue",
  },
  {
    key: "after_sales",
    label: "After-sales",
    covers: "Installments, certificates, transfers and the markets",
  },
  {
    key: "compliance",
    label: "Compliance",
    covers: "Verification status and documents",
  },
  { key: "support", label: "Support", covers: "Tickets and operational cases" },
  { key: "audit", label: "Audit log", covers: "Who did what, and when" },
  {
    key: "staff",
    label: "Roles and rights",
    covers: "Staff roles and what each may see",
  },
  {
    key: "costs",
    label: "Costs",
    covers: "Expenses, service providers and their fees, the operating result",
  },
  {
    key: "tech",
    label: "Technical assets",
    covers: "Domains, hosting, subscriptions, renewals and access records",
  },
  {
    key: "rights",
    label: "Ownership and rights",
    covers: "Who owns or may use each asset, and the documents that prove it",
  },
];

export const ACCESS_LABEL: Record<CcAccess, string> = {
  none: "No access",
  view: "View",
  act: "View and act",
};

export interface AuditFilters {
  actor?: string;
  action?: string;
  entity_type?: string;
  entity_id?: string;
  from?: string;
  to?: string;
  /** every balance change and the staff actions that move money */
  money?: boolean;
}

export interface AuditRow {
  id: string;
  created_at: string;
  actor_id: string | null;
  actor_email: string | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  ip: string | null;
  has_changes: boolean;
}

export interface AuditEntry extends AuditRow {
  before: unknown;
  after: unknown;
}

export interface AuditPage {
  total: number;
  rows: AuditRow[];
  limit: number;
  offset: number;
}

/** The filters as a query string; empty ones are left out. */
export function auditQuery(
  f: AuditFilters | InvestorFilters | PropertyFilters,
  extra: Record<string, string | number> = {},
): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(f)) {
    if (v === undefined || v === "" || v === false) continue;
    q.set(k, String(v));
  }
  for (const [k, v] of Object.entries(extra)) q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
}

// ------------------------------------------------------------------ properties (S-18 … S-20)
export type PropertySegment =
  "all" | "contracted" | "published" | "open" | "sold_out";

export interface PropertyFilters {
  status?: string;
  construction?: string;
  country?: string;
  developer?: string;
  project?: string;
  q?: string;
  include_test?: boolean;
}

export interface PropertyCount {
  key: string;
  segment: PropertySegment;
  label: string;
  definition: string;
  value: number;
}

export interface StateCount {
  status: string;
  label: string;
  value: number;
}

export interface PropertyCounts {
  counts: PropertyCount[];
  by_status: StateCount[];
  by_construction: StateCount[];
  offered: { currency: string; value: string }[];
  test_excluded: boolean;
}

export interface PropertyRow {
  id: string;
  title: string;
  slug: string | null;
  location: string;
  country: string | null;
  status: string;
  construction: string;
  currency: string;
  total_value: string;
  approved_value: string | null;
  unit_price: string;
  total_units: number;
  available_units: number;
  sold_units: number;
  investors: number;
  developer: { id: string; name: string | null } | null;
  project: { id: string; name: string | null } | null;
  spv_document: boolean;
  test: boolean;
  entered_investors: number;
  created_at: string | null;
}

export interface PropertyPage {
  segment: PropertySegment;
  key: string;
  label: string;
  definition: string;
  total: number;
  rows: PropertyRow[];
}

export interface PropertyFacets {
  countries: string[];
  developers: { id: string; name: string }[];
  projects: { id: string; name: string }[];
  statuses: { value: string; label: string }[];
  construction: { value: string; label: string }[];
}

export interface PropertyPerson {
  id: string | null;
  name: string | null;
  email: string | null;
}

export interface PropertyValuation {
  id: string;
  value: string;
  valued_on: string | null;
  report_date: string | null;
  provider: string | null;
  source: string;
  document_id: string | null;
  added_at: string | null;
}

export interface PropertyOverview {
  id: string;
  title: string;
  slug: string | null;
  location: string;
  city: string | null;
  country: string | null;
  property_type: string;
  model: string;
  status: string;
  construction: string;
  expected_completion: string | null;
  test: boolean;
  developer: { id: string; name: string } | null;
  project: { id: string; name: string; stage: string } | null;
  owner: PropertyPerson | null;
  spv: {
    name: string | null;
    registration: string | null;
    legal_structure: string | null;
  };
  currency: string;
  total_value: string;
  approved_value: string | null;
  approved_value_at: string | null;
  unit_price: string;
  minimum_investment: string;
  expected_yield: string | null;
  total_return: string | null;
  created_at: string | null;
  reviewed_at: string | null;
  dealings: {
    units_offered: number;
    units_sold: number;
    units_for_sale: number;
    buyers: number;
    entered_investors: number;
    holders: number;
    units_held: number;
  };
  documents: {
    id: string;
    type: string;
    title: string;
    issuer: string | null;
    issued_on: string | null;
    added_at: string | null;
    investor_document: boolean;
  }[];
  valuations: PropertyValuation[];
}

export interface PropertyBuyers {
  purchases: number;
  plans: number;
  total: number;
  people: number;
  include_test: boolean;
  /** Test accounts among the buyers: left out unless asked for, still in the card's count. */
  test_people: number;
  rows: {
    kind: "purchase" | "plan";
    id: string;
    buyer: PropertyPerson | null;
    units: number;
    amount: string | null;
    charged: string | null;
    method: string | null;
    status: string;
    at: string | null;
  }[];
}

export interface PropertyOverdue {
  total: number;
  amount: string;
  plans: number;
  rows: {
    id: string;
    plan_id: string;
    investor: PropertyPerson | null;
    seq: number;
    kind: string;
    due_date: string;
    days_late: number;
    amount: string;
    status: string;
    reminded_at: string | null;
  }[];
}

export interface PropertyTransfers {
  total: number;
  rows: {
    id: string;
    reference: string;
    from: PropertyPerson | null;
    to: PropertyPerson;
    asset: string;
    plan: boolean;
    units: number | null;
    unit_price: string | null;
    fee: string | null;
    status: string;
    created_at: string | null;
    delivered_at: string | null;
  }[];
}

export interface PropertySecondary {
  listings_total: number;
  active: number;
  plan_trades: number;
  trades_total: number;
  units_traded: number;
  value_traded: string;
  listings: {
    id: string;
    seller: PropertyPerson | null;
    plan: boolean;
    units: number;
    sold: number;
    price_per_unit: string;
    status: string;
    created_at: string | null;
    sold_at: string | null;
  }[];
  trades: {
    id: string;
    listing_id: string;
    seller: PropertyPerson | null;
    buyer: PropertyPerson | null;
    units: number;
    price_per_unit: string;
    gross: string;
    fees: string;
    liquidity_units: number;
    plan: boolean;
    at: string | null;
  }[];
}

export interface PropertyLiquidity {
  requests_total: number;
  positions_total: number;
  units_bought_by_providers: number;
  requests: {
    id: string;
    seller: PropertyPerson | null;
    plan: boolean;
    units: number;
    filled: number;
    unit_price: string;
    discount_pct: string;
    lp_price: string;
    status: string;
    created_at: string | null;
    filled_at: string | null;
  }[];
  positions: {
    id: string;
    provider: PropertyPerson | null;
    units: number | null;
    principal: string;
    unit_price: string | null;
    discount_pct: string | null;
    liquidity_fee: string;
    status: string;
    opened_at: string | null;
    closed_at: string | null;
  }[];
}

export interface PropertyPrices {
  currency: string;
  unit_price: string;
  launch_price: string | null;
  history: {
    id: string;
    previous_price: string;
    price: string;
    label: string | null;
    note: string | null;
    effective_from: string | null;
    set_at: string | null;
    set_by: string | null;
  }[];
  valuations: PropertyValuation[];
  trades: { at: string | null; units: number; price_per_unit: string }[];
}

export interface PropertyReturns {
  currency: string;
  expected_yield: string | null;
  realised_yield_12m: string | null;
  collected: string;
  paid: string;
  management_fee: string;
  left: string;
  rows: {
    id: string;
    kind: string;
    period: string;
    start: string;
    end: string;
    collected: string;
    paid: string;
    management_fee: string;
    left: string;
    beneficiaries: number;
    status: string;
    completed_at: string | null;
  }[];
}

export interface ProjectRow {
  id: string;
  name: string;
  stage: string;
  currency: string;
  value: string | null;
  developer: { id: string; name: string | null } | null;
  listings: number;
  published: number;
  created_at: string | null;
}

export interface ProjectFile extends Omit<
  ProjectRow,
  "listings" | "published"
> {
  listings: PropertyRow[];
  listings_total: number;
  units: number;
  units_sold: number;
}

// ------------------------------------------------------------------ developers and owners (S-21 … S-23)
export interface ListerFigures {
  units_offered: number;
  units_for_sale: number;
  units_sold: number;
  investors: number;
  /** per currency, never added across currencies */
  sales: { currency: string; value: string }[];
  collected: { currency: string; value: string }[];
}

export interface ListerDocument {
  id: string;
  property_id: string | null;
  type: string;
  title: string;
  issuer: string | null;
  issued_on: string | null;
  added_at: string | null;
}

export interface Settlements {
  managed: boolean;
  note: string;
}

export interface DeveloperRow {
  id: string;
  name: string;
  projects: number;
  listings: number;
  published: number;
  updated_at: string | null;
}

export interface DeveloperFile {
  id: string;
  name: string;
  slug: string;
  profile: Record<string, string>;
  created_at: string | null;
  updated_at: string | null;
  figures: ListerFigures;
  offered: { currency: string; value: string }[];
  projects: {
    id: string;
    name: string;
    stage: string;
    currency: string;
    value: string | null;
    listings: PropertyRow[];
  }[];
  without_project: PropertyRow[];
  documents: ListerDocument[];
  settlements: Settlements;
}

export interface OwnerRow {
  id: string;
  name: string | null;
  email: string | null;
  submitted: number;
  waiting: number;
  published: number;
  joined_at: string | null;
}

export type SubmissionState =
  | "waiting_review"
  | "changes_requested"
  | "not_submitted"
  | "draft"
  | "listed"
  | "listed_funded"
  | "declined"
  | "closed";

export interface OwnerListing extends PropertyRow {
  state: SubmissionState;
  submitted_at: string | null;
  reviewed_at: string | null;
}

export interface OwnerFile {
  id: string;
  name: string | null;
  email: string | null;
  phone: string | null;
  kyc: string | null;
  joined_at: string | null;
  figures: ListerFigures;
  offered: { currency: string; value: string }[];
  listings: OwnerListing[];
  documents: ListerDocument[];
  settlements: Settlements;
}

export type SubmissionShow =
  "review" | "changes" | "drafts" | "decided" | "all";

export interface SubmissionList {
  show: SubmissionShow;
  counts: Record<SubmissionShow, number>;
  rows: {
    id: string;
    title: string;
    location: string;
    state: SubmissionState;
    owner: { id: string; name: string | null; email: string | null };
    submitted_at: string | null;
    reviewed_at: string | null;
    created_at: string | null;
    test: boolean;
  }[];
}

export type SubmissionDecision = "approve" | "request_changes" | "decline";
export interface SubmissionFile {
  id: string;
  title: string;
  location: string;
  state: SubmissionState;
  status: string;
  submitted_at: string | null;
  reviewed_at: string | null;
  documents: number;
  photos: number;
  owner: { id: string; name: string | null; email: string | null; kyc: string | null };
  test: boolean;
  can_decide: boolean;
  waiting: boolean;
  history: { at: string | null; action: string; by: string | null; note: string | null }[];
}

export interface SearchItem {
  id: string;
  title: string;
  detail: string | null;
  account_id?: string | null;
  test?: boolean;
  /** a records document: the record it belongs to and its section */
  record_id?: string;
  section?: string;
}

export interface SearchGroup {
  type: string;
  label: string;
  area: CcArea;
  items: SearchItem[];
  more: boolean;
}

export type InvestorSegment = "registered" | "verified" | "bought" | "holding";

export interface InvestorFilters {
  country?: string;
  kyc?: string;
  source?: string;
  broker?: string;
  q?: string;
  include_test?: boolean;
  include_closed?: boolean;
}

export interface InvestorCount {
  key: string;
  segment: InvestorSegment;
  label: string;
  definition: string;
  value: number;
}

export interface PersonShown {
  name: string | null;
  email: string | null;
}

export interface InvestorRow extends PersonShown {
  id: string;
  phone: string | null;
  country: string | null;
  kyc: string;
  source: string | null;
  broker: ({ id: string } & PersonShown) | null;
  joined_at: string | null;
  closed: boolean;
  test: boolean;
  bought: boolean;
  holding: boolean;
}

export interface InvestorPage {
  segment: InvestorSegment;
  key: string;
  label: string;
  definition: string;
  total: number;
  rows: InvestorRow[];
}

export interface InvestorFacets {
  countries: string[];
  sources: string[];
  brokers: ({ id: string } & PersonShown)[];
  kyc: string[];
}

export interface InvestorOverview {
  id: string;
  name: string | null;
  email: string | null;
  phone: string | null;
  country: string | null;
  joined_at: string | null;
  source: string | null;
  roles: string[];
  investor: boolean;
  staff: boolean;
  closed: boolean;
  closed_at: string | null;
  closed_reason: string | null;
  test: boolean;
  two_factor: boolean;
  kyc: {
    status: string;
    submitted_at: string | null;
    verified_at: string | null;
    provider: string | null;
    manual_review: boolean;
    rejection_reason: string | null;
  };
  broker: ({ id: string; since: string | null } & PersonShown) | null;
  figures: {
    purchases: number;
    properties_bought: number;
    invested: string;
    plans: number;
    properties_held: number;
    units_held: number;
    returns_paid: string;
  };
}

export interface InvestorPurchase {
  id: string;
  at: string | null;
  property_id: string;
  property_title: string | null;
  channel: string | null;
  units: number;
  unit_price: string;
  value: string;
  platform_fee: string;
  charged: string;
  status: string;
  went_through: boolean;
  reference: string | null;
}

export interface InvestorInvestments {
  summary: {
    properties: { id: string; title: string | null; invested: string }[];
    invested: string;
    direct: string;
    charged: string;
    plans: string;
    reinvested: string;
  };
  total: number;
  purchases: InvestorPurchase[];
}

export interface InvestorHoldings {
  positions: {
    property_id: string;
    title: string | null;
    test: boolean;
    units: number;
    unit_price: string;
    value: string;
  }[];
  value: string;
  movements: {
    id: string;
    at: string | null;
    property_id: string;
    property_title: string | null;
    units: number;
    direction: "in" | "out";
    reason: string;
    label: string;
    counterparty: string | null;
  }[];
  movements_shown: number;
  movements_total: number;
}

export interface InvestorPlan {
  id: string;
  property_id: string;
  property_title: string | null;
  status: string;
  started_at: string | null;
  taken_over_at: string | null;
  entry_price: string | null;
  part_of_another: boolean;
  units: number;
  vested_units: number;
  unit_price: string;
  down_payment: {
    amount: string;
    pct: number;
    status: string;
    paid_at: string | null;
  } | null;
  paid: string;
  remaining: string;
  remaining_fees: string;
  next_due: string | null;
  installments_left: number;
  late: number;
  late_amount: string;
  schedule: {
    seq: number;
    kind: string;
    due_date: string | null;
    amount: string;
    status: string;
    paid_at: string | null;
    late: boolean;
    by_previous_holder: boolean;
  }[];
}

export interface InvestorReturns {
  lines: {
    id: string;
    property_id: string;
    property_title: string | null;
    kind: string;
    period: string;
    period_start: string | null;
    period_end: string | null;
    units: number;
    gross: string;
    management_fee: string;
    net: string;
    paid: boolean;
    wallet_entry: string | null;
  }[];
  paid: string;
}

/** S-12: the statements staff download from an investor's file. */
export type StatementKind = "units" | "installments" | "wallet" | "withdrawals";

/** A person shown by the file, as the role sees them. */
export interface FilePerson {
  id: string | null;
  name: string | null;
  email: string | null;
}

export interface InvestorCertificates {
  valid: number;
  certificates: {
    id: string;
    number: string;
    verification_code: string;
    property_id: string;
    property_title: string;
    units: number;
    ownership: string;
    unit_price: string;
    value: string;
    status: string;
    payment_status: string | null;
    source: string | null;
    issued_at: string | null;
    superseded_at: string | null;
    revoked_at: string | null;
    revocation_reason: string | null;
    verifications: number;
    last_verified_at: string | null;
  }[];
}

export interface InvestorExits {
  listings: {
    id: string;
    property_id: string | null;
    property_title: string | null;
    plan: boolean;
    units: number;
    sold: number;
    price_per_unit: string;
    status: string;
    created_at: string | null;
    sold_at: string | null;
    cancelled_at: string | null;
  }[];
  liquidity_requests: {
    id: string;
    property_id: string;
    property_title: string | null;
    plan: boolean;
    units: number;
    filled: number;
    gross: string;
    liquidity_fee: string;
    seller_net: string;
    status: string;
    created_at: string | null;
    expires_at: string | null;
    filled_at: string | null;
    cancelled_at: string | null;
  }[];
}

export interface InvestorWallet {
  wallet: {
    balance: string;
    pending: string;
    invested: string;
    returns: string;
  } | null;
  total: number;
  entries: {
    id: string;
    at: string | null;
    type: string;
    amount: string;
    status: string;
    method: string | null;
    description: string | null;
    source_type: string | null;
    source_id: string | null;
  }[];
}

export interface InvestorTransfers {
  transfers: {
    id: string;
    reference: string;
    direction: "sent" | "received";
    other: FilePerson | null;
    asset: string;
    property_title: string | null;
    units: number | null;
    amount: string;
    fee: string;
    status: string;
    deliver_on: string | null;
    delivered_at: string | null;
    closed_reason: string | null;
    created_at: string | null;
  }[];
  gifts: {
    id: string;
    direction: "sent" | "received";
    other: FilePerson | null;
    asset: string;
    property_title: string | null;
    units: number | null;
    amount: string | null;
    occasion: string | null;
    scheduled_for: string | null;
    recurring: boolean;
    status: string;
    executed_at: string | null;
    failure_reason: string | null;
  }[];
  family: { id: string; name: string; owner: boolean; members: number }[];
  family_moves: {
    id: string;
    from: string | null;
    to: string | null;
    property_title: string | null;
    units: number;
    fee: string;
    status: string;
    created_at: string | null;
  }[];
}

export interface InvestorPayouts {
  bank_accounts: {
    id: string;
    label: string | null;
    bank_name: string;
    holder: string;
    number: string | null;
    swift: string | null;
    country: string | null;
    currency: string;
    default: boolean;
    added_at: string | null;
    withdrawals: number;
    last_used_at: string | null;
  }[];
  crypto_wallets: {
    id: string;
    label: string | null;
    network: string;
    address: string;
    default: boolean;
    added_at: string | null;
    withdrawals: number;
    last_used_at: string | null;
  }[];
  stripe: {
    status: string;
    payouts_enabled: boolean;
    details_submitted: boolean;
  } | null;
  total: number;
  withdrawals: {
    id: string;
    reference: string | null;
    created_at: string | null;
    amount: string;
    fee: string;
    method: string;
    speed: string;
    provider: string;
    status: string;
    account: string | null;
    account_id: string | null;
    bank_reference: string | null;
    failure_reason: string | null;
    reviewed_by: string | null;
    reviewed_at: string | null;
    completed_at: string | null;
  }[];
}

export interface InvestorSupport {
  open: number;
  total: number;
  tickets: {
    id: string;
    ticket_no: string;
    kind: string;
    category: string | null;
    priority: string;
    status: string;
    subject: string | null;
    source: string;
    assigned_to: string | null;
    linked: string | null;
    action_taken: string | null;
    outcome: string | null;
    messages: number;
    csat: number | null;
    created_at: string | null;
    resolved_at: string | null;
  }[];
}

export interface InvestorAudit {
  total: number;
  rows: (AuditRow & { by_them: boolean })[];
}

export interface StaffRoleRights {
  key: string;
  name: string;
  name_ar: string;
  locked: boolean;
  sees: string[];
  areas: Record<CcArea, CcAreaRights>;
  /** the approval ceiling in USD per area it approves in (no entry: none) */
  limits?: Partial<Record<CcArea, string | null>>;
  members: number;
}

export interface StaffMemberRow {
  grant_id: string | null;
  user_id: string;
  email: string;
  name: string | null;
  role_key: string;
  closed: boolean;
  granted_at: string | null;
  /** a platform admin: the admin role, given in the admin panel */
  from_admin_panel: boolean;
}

// ------------------------------------------------------------------ brokers (S-24 / S-25 / S-26)
export type CommissionState = "accrued" | "approved" | "paid";
export interface CcPerson {
  id: string;
  name: string | null;
  email: string | null;
}
export interface BrokerFigures {
  investors: number;
  invited: number;
  cancelled_invitations: number;
  properties: number;
  codes: string[];
  commissions: Record<CommissionState, string>;
  commission_count: number;
  basis: string;
  remaining: string;
}
export interface BrokerRow extends CcPerson, BrokerFigures {
  account: "active" | "closed";
  role: boolean;
  test: boolean;
  joined_at: string | null;
}
export interface BrokerList {
  currency: string;
  scope: string;
  total: number;
  with_referrals: number;
  referrals: { investors: number; properties: number };
  commissions: Record<CommissionState, string>;
  remaining: string;
  rows: BrokerRow[];
}
export interface BrokerFile extends BrokerRow {
  phone: string | null;
  currency: string;
  /** Only for a role that sees finance. */
  settlement: {
    wallet_balance: string;
    withdrawn: string;
    withdrawals: number;
    in_progress: string;
    withdrawals_in_progress: number;
  } | null;
}
export interface BrokerInvestorReferral {
  id: string;
  client: CcPerson | null;
  code: string | null;
  at: string | null;
  state: "signed_up" | "dealt" | "closed";
  operations: number;
  operations_value: string;
  commission: string;
  test: boolean;
}
export interface BrokerLeadRow {
  id: string;
  kind: "client" | "property" | "project";
  state: string;
  name: string | null;
  email: string | null;
  phone: string | null;
  client_id: string | null;
  property_id: string | null;
  property: string | null;
  at: string | null;
  decided_at: string | null;
}
export interface BrokerReferrals {
  currency: string;
  investors_total: number;
  investors: BrokerInvestorReferral[];
  invited_total: number;
  invited: BrokerLeadRow[];
  cancelled_total: number;
  cancelled: BrokerLeadRow[];
  properties_total: number;
  properties: BrokerLeadRow[];
}
export interface BrokerCommissionRow {
  id: string;
  client: CcPerson | null;
  event: string;
  event_id: string;
  property_id: string | null;
  property: string | null;
  basis: string;
  rate: string;
  amount: string;
  state: CommissionState;
  approved_at: string | null;
  paid_at: string | null;
  wallet_entry: string | null;
  at: string | null;
}
export interface BrokerCommissions {
  currency: string;
  state: CommissionState | null;
  total: number;
  rows: BrokerCommissionRow[];
}

// ------------------------------------------------------------------ markets (S-27 … S-31)
export type OfferState = "active" | "sold" | "cancelled" | "all";
export type RequestState = "open" | "filled" | "cancelled" | "expired" | "all";
export interface Period {
  start?: string;
  end?: string;
}
/** A broker's file follows the list: its period and whether test data is in. */
export interface BrokerScope extends Period {
  includeTest?: boolean;
}
const scopeExtra = (p: BrokerScope): Record<string, string> =>
  p.includeTest ? { include_test: "true" } : {};
export interface SecondarySummary {
  currency: string;
  start: string;
  end: string;
  property_id: string | null;
  trades: number;
  sellers: number;
  buyers: number;
  units: number;
  value: string;
  plan_trades: number;
  plan_cash: string;
  buyer_fees: string;
  seller_fees: string;
  provider_share: string;
  avg_hours_to_trade: string | null;
  offers: Record<"active" | "sold" | "cancelled", number>;
  open_now: number;
  by_property: {
    property_id: string;
    property: string | null;
    trades: number;
    units: number;
    value: string;
    fees: string;
  }[];
  by_month: {
    month: string;
    trades: number;
    units: number;
    value: string;
    fees: string;
  }[];
}
export interface OfferRow {
  id: string;
  seller: CcPerson | null;
  property_id: string | null;
  property: string | null;
  plan: boolean;
  units: number;
  remaining: number;
  sold: number;
  price: string;
  state: string;
  at: string | null;
  sold_at: string | null;
  cancelled_at: string | null;
}
export interface TradeRow {
  id: string;
  at: string | null;
  property_id: string;
  property: string | null;
  seller: CcPerson | null;
  buyer: CcPerson | null;
  units: number;
  price: string;
  plan: boolean;
  value: string;
  buyer_fee: string;
  seller_fee: string;
  provider_units: number;
  provider_share: string;
  total_charged: string;
  settlement: string;
}
export interface TradeFile extends TradeRow {
  offer: {
    id: string;
    units: number;
    remaining: number;
    state: string;
    at: string | null;
  } | null;
  hours_to_trade: string | null;
  seller_held_after: number;
  seller_holds_now: number;
  plan_position: {
    id: string;
    whole: boolean;
    holder_now: CcPerson | null;
    buyer_plan_id: string | null;
    seller_plan_id: string | null;
    position_value: string;
    paid_principal: string;
    assumed_principal: string;
    assumed_fees: string;
  } | null;
  wallet_entries: {
    id: string;
    who: CcPerson | null;
    type: string;
    amount: string;
    status: string;
    at: string | null;
  }[];
  unit_movements: {
    id: string;
    who: CcPerson | null;
    units: number;
    reason: string;
    at: string | null;
  }[];
}
type MarketEntry = TradeFile["wallet_entries"][number];
type MarketMove = TradeFile["unit_movements"][number];
/** S-31: one exit request, each fill of it and what each fill moved. */
export interface LpRequestFile extends Omit<LpRequestRow, "providers"> {
  units_remaining: number;
  cancelled_at: string | null;
  hours_to_fill: string | null;
  fills: {
    id: string;
    provider: CcPerson | null;
    units: number;
    paid: string;
    fee: string;
    state: string;
    at: string | null;
    wallet_entries: MarketEntry[];
    unit_movements: MarketMove[];
  }[];
}
export interface LiquiditySummary {
  currency: string;
  start: string;
  end: string;
  providers: number;
  active_providers: number;
  incoming: number;
  filled: number;
  fills: number;
  open_now: number;
  incoming_by_state: Record<
    "open" | "filled" | "cancelled" | "expired",
    number
  >;
  units: number;
  value: string;
  fees: string;
  paid_to_sellers: string;
  avg_hours_to_fill: string | null;
}
export interface LpRequestRow {
  id: string;
  seller: CcPerson | null;
  /** A request can be filled in parts, by more than one provider. */
  providers: (CcPerson | null)[];
  property_id: string;
  property: string | null;
  plan: boolean;
  units: number;
  unit_price: string;
  discount_pct: string;
  gross: string;
  fee: string;
  seller_net: string;
  state: string;
  at: string | null;
  expires_at: string | null;
  filled_at: string | null;
}
export interface ProviderRow extends CcPerson {
  role: boolean;
  account: "active" | "closed";
  test: boolean;
  positions: number;
  active_positions: number;
  bought: string;
  available: string;
  joined_at: string | null;
}
export interface ProviderFile extends CcPerson {
  phone: string | null;
  role: boolean;
  account: "active" | "closed";
  test: boolean;
  joined_at: string | null;
  currency: string;
  liquidity: {
    available: string;
    committed: string | null;
    committed_note: string;
    bought: string;
    fees: string;
    sold_units: number;
    sold_value: string;
    fee_share: string;
  };
  sales_total: number;
  sales: {
    id: string;
    at: string | null;
    property_id: string;
    property: string | null;
    buyer: CcPerson | null;
    units: number;
    provider_units: number;
    price: string;
    plan: boolean;
    value: string;
    fee_share: string;
  }[];
  holdings: { property_id: string; property: string | null; units: number }[];
  positions_total: number;
  positions: {
    id: string;
    classification: string;
    property_id: string | null;
    property: string | null;
    units: number | null;
    unit_price: string | null;
    discount_pct: string | null;
    paid: string;
    fee: string;
    plan: boolean;
    seller: CcPerson | null;
    request_id: string | null;
    state: string;
    settled_at: string | null;
  }[];
}

// ------------------------------------------------------------------ certificates (S-41)
export type CertState = "valid" | "superseded" | "revoked" | "all";
export type CertPayment = "final" | "provisional" | "unknown";
export type WatchKind = "missing" | "outdated" | "no_units";
export interface CertFilters {
  state: CertState;
  payment?: CertPayment;
  property?: string;
  includeTest?: boolean;
}
export interface CertificateRow {
  id: string;
  number: string;
  holder: CcPerson | null;
  property_id: string;
  property: string;
  units: number;
  ownership: string;
  value: string;
  state: Exclude<CertState, "all">;
  payment: CertPayment;
  source_type: string | null;
  source_id: string | null;
  issued_at: string | null;
  superseded_at: string | null;
  revoked_at: string | null;
  revocation_reason: string | null;
  verifications: number;
  last_verified_at: string | null;
}
export interface CertificateRegister {
  state: CertState;
  payment: CertPayment | null;
  property_id: string | null;
  counts: Record<CertState, number>;
  valid_by_payment: Record<CertPayment, number>;
  verified_once_or_more: number;
  total: number;
  rows: CertificateRow[];
  /** The properties a filter can name (with a certificate or a unit held). */
  properties: { id: string; title: string }[];
}
export interface WatchRow {
  holder: CcPerson | null;
  property_id: string;
  property: string | null;
  units_held: number;
  certificate: {
    id: string;
    number: string;
    units: number;
    payment: CertPayment;
    issued_at: string | null;
  } | null;
  why: ("units" | "payment" | "name")[];
}
export interface Watchlist {
  kind: WatchKind;
  counts: Record<WatchKind, number>;
  total: number;
  rows: WatchRow[];
}

function periodQuery(p: Period, extra: Record<string, string> = {}): string {
  const q = new URLSearchParams();
  if (p.start) q.set("start", p.start);
  if (p.end) q.set("end", p.end);
  for (const [k, v] of Object.entries(extra)) q.set(k, v);
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** S-38: client money, the parties' dues and the platform's revenue. */
export interface MoneyFilters extends Period {
  includeTest?: boolean;
}
export interface RevenueLine {
  kind: string;
  count: number;
  amount: string;
}
type Due = { count: number; amount: string };
export interface MoneyOverview {
  start: string | null;
  end: string | null;
  client_money: {
    wallets: number;
    available: string;
    held: string;
    total: string;
  };
  dues: { transfers: Due; gifts: Due; total: string };
  promised_from_wallets: { family_returns: Due };
  revenue: {
    earned: RevenueLine[];
    given_away: RevenueLine[];
    promotions: RevenueLine[];
    other: RevenueLine[];
    earned_total: string;
    given_away_total: string;
    promotions_total: string;
    net: string;
    net_after_promotions: string;
    checks: {
      lines_twice: number;
      counted_twice: number;
      counted_twice_amount: string;
      ok: boolean;
    };
  };
}

/** S-35 / S-36: bank statements, their lines and the money differences. */
export type LineState =
  "unmatched" | "matched" | "duplicate" | "reversed" | "excluded";
export interface ReconAccount {
  id: string;
  label: string | null;
  currency: string;
  active: boolean;
  auto_match: boolean;
}
export interface StatementRow {
  id: string;
  account: string | null;
  account_id: string;
  file_name: string;
  file_format: string;
  period_from: string | null;
  period_to: string | null;
  lines: number;
  by_state: Record<LineState, number>;
  skipped_rows: number;
  imported_by: string | null;
  imported_at: string | null;
}
export interface StatementList {
  accounts: ReconAccount[];
  total: number;
  rows: StatementRow[];
}
export interface ImportResult {
  id: string;
  lines: number;
  by_state: Record<LineState, number>;
  skipped_rows: number;
}
export interface ReconRecord {
  type: "payment" | "withdrawal";
  id: string;
  label: string;
  reference: string | null;
  sender: string | null;
  amount: string;
  state: string;
  date: string | null;
  party: CcPerson | null;
  in_window?: boolean;
}
export interface StatementLine {
  id: string;
  account: string | null;
  account_id: string;
  statement: string | null;
  statement_id: string;
  row_no: number;
  booked_on: string;
  amount: string;
  currency: string;
  description: string | null;
  reference: string | null;
  counterparty: string | null;
  balance_after: string | null;
  state: LineState;
  note: string | null;
  duplicate_of: string | null;
  reversal_of: string | null;
  reviewed_at: string | null;
  reviewed_by?: string | null;
  match?: {
    method: string;
    matched_by: string | null;
    matched_at: string | null;
    record: ReconRecord | null;
  } | null;
}
export interface LineFilters extends Period {
  account?: string;
  statement?: string;
  state?: LineState;
  direction?: "in" | "out";
}
export interface LineList {
  counts: Record<LineState, number>;
  total: number;
  rows: StatementLine[];
}
export interface LineCandidates {
  line: StatementLine;
  other_currency: boolean;
  records: ReconRecord[];
  reversals: StatementLine[];
}
export type LineAction = "match" | "unmatch" | "exclude" | "reverse" | "reopen";
export interface LineActionBody {
  target_type?: string;
  target_id?: string;
  other_line_id?: string;
  text?: string;
}
type LineSum = {
  count: number;
  oldest: string | null;
  by_currency: { currency: string; money_in: string; money_out: string }[];
};
export interface Differences {
  lines: Record<"unmatched" | "duplicate" | "reversed" | "excluded", LineSum>;
  deposits_not_on_statement: {
    count: number;
    amount: string;
    rows: ReconRecord[];
  };
  withdrawals_not_on_statement: {
    count: number;
    amount: string;
    rows: ReconRecord[];
  };
}

function lineQuery(f: LineFilters, limit?: number, offset?: number): string {
  const q = new URLSearchParams();
  for (const k of [
    "account",
    "statement",
    "state",
    "direction",
    "start",
    "end",
  ] as const) {
    const v = f[k];
    if (v) q.set(k, v);
  }
  if (limit !== undefined) q.set("limit", String(limit));
  if (offset) q.set("offset", String(offset));
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** S-32 / S-37: bank accounts and the withdrawals desk. */
type Who = { id: string; name: string | null; email: string | null };
export interface BankAccounts {
  platform: {
    id: string;
    bank_name: string;
    holder: string;
    number: string | null;
    swift: string | null;
    currency: string;
    country: string | null;
    active: boolean;
    deposits_claimed: number;
    deposits_confirmed: number;
    confirmed_amount: string;
    statements_imported: number;
    last_import_at: string | null;
  }[];
  deposits_without_account: number;
  party_banks_total: number;
  party_wallets_total: number;
  party_banks: {
    id: string;
    party: Who | null;
    label: string | null;
    bank_name: string;
    holder: string | null;
    number: string | null;
    swift: string | null;
    country: string | null;
    currency: string;
    default: boolean;
    added_at: string | null;
    withdrawals: number;
    last_used_at: string | null;
  }[];
  party_wallets: {
    id: string;
    party: Who | null;
    label: string | null;
    network: string;
    address: string | null;
    default: boolean;
    added_at: string | null;
    withdrawals: number;
    last_used_at: string | null;
  }[];
}
export interface WithdrawalFilters extends Period {
  state?: string;
  method?: string;
  party?: string;
  includeTest?: boolean;
}
export interface WithdrawalRow {
  id: string;
  reference: string | null;
  party: Who | null;
  created_at: string | null;
  amount: string;
  fee: string;
  net: string;
  method: string;
  speed: string;
  provider: string;
  state: string;
  account: string | null;
  transfer_reference: string | null;
  failure_reason: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  completed_at: string | null;
}
export interface WithdrawalList {
  state: string | null;
  counts: Record<string, number>;
  in_flight: string;
  paid_out: string;
  total: number;
  rows: WithdrawalRow[];
}
export type WithdrawalStep = "processing" | "paid" | "failed";
export interface WithdrawalFile extends WithdrawalRow {
  pay_to: { key: string; label: string; value: string }[];
  with_provider: boolean;
  steps: Record<WithdrawalStep, boolean>;
  history: { at: string | null; action: string; by: string | null }[];
}
function withdrawalQuery(f: WithdrawalFilters): string {
  const q = new URLSearchParams();
  for (const k of ["state", "method", "party", "start", "end"] as const) {
    const v = f[k];
    if (v) q.set(k, v);
  }
  if (f.includeTest) q.set("include_test", "true");
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** S-39 / S-40: the wallets and a wallet's statement (AC-17). */
export interface WalletFilters {
  has?: string;
  includeTest?: boolean;
}
export interface WalletRow {
  id: string;
  name: string | null;
  email: string | null;
  available: string;
  held: string;
  invested: string;
  returns: string;
  ledger: string;
  difference: string;
  in_flight: string;
  held_difference: string;
  unknown_entries: number;
  last_entry_at: string | null;
  test: boolean;
}
export interface WalletList {
  has: string | null;
  wallets: number;
  available: string;
  held: string;
  lists: Record<string, number>;
  total: number;
  rows: WalletRow[];
}
export interface WalletEntry {
  id: string;
  at: string | null;
  type: string;
  amount: string;
  running: string;
  status: string;
  description: string | null;
  source_type: string | null;
  source_id: string | null;
}
export interface WalletStatement {
  party: { id: string; name: string | null; email: string | null };
  start: string | null;
  end: string | null;
  opening: string;
  money_in: string;
  money_out: string;
  closing: string;
  after_period: string;
  balance_now: string;
  held_now: string;
  ties_to_wallet: boolean;
  difference: string;
  unknown_entries: number;
  entries: WalletEntry[];
}
function walletQuery(f: WalletFilters): string {
  const q = new URLSearchParams();
  if (f.has) q.set("has", f.has);
  if (f.includeTest) q.set("include_test", "true");
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** S-33 / S-34: the payments register and the payment-gateway messages. */
export interface PayFilters extends Period {
  state?: string;
  purpose?: string;
  method?: string;
  party?: string;
  includeTest?: boolean;
}
export interface PayRow {
  id: string;
  party: { id: string; name: string | null; email: string | null } | null;
  provider: string;
  method: string;
  purpose: string;
  amount: string;
  captured: string | null;
  currency: string;
  state: string;
  reference: string | null;
  bank: string | null;
  created_at: string | null;
  credited_at: string | null;
  bank_match: string | null;
  investment_id: string | null;
  plan_id: string | null;
}
export interface PayRegister {
  state: string | null;
  counts: Record<string, number>;
  succeeded_by_purpose: Record<string, { count: number; amount: string }>;
  succeeded_other_currency: number;
  total: number;
  rows: PayRow[];
}
export interface GatewayFilters extends Period {
  provider?: string;
  channel?: string;
  kind?: string;
}
export interface GatewayRow {
  id: string;
  provider: string;
  channel: string;
  received_at: string | null;
  event_key: string | null;
  bytes: number;
  truncated: boolean;
  kind: string;
  outcome: string | null;
  error: string | null;
  handled_at: string | null;
  payment_key: string | null;
  payment_id: string | null;
}
export interface GatewayList {
  counts: Record<string, number>;
  total: number;
  rows: GatewayRow[];
  opens_body: boolean;
}
export interface GatewayBody {
  id: string;
  body: string;
  truncated: boolean;
  sha256: string;
  result: unknown;
}
function payQuery(f: PayFilters): string {
  const q = new URLSearchParams();
  for (const k of [
    "state",
    "purpose",
    "method",
    "party",
    "start",
    "end",
  ] as const) {
    const v = f[k];
    if (v) q.set(k, v);
  }
  if (f.includeTest) q.set("include_test", "true");
  const s = q.toString();
  return s ? `?${s}` : "";
}
function gatewayQuery(f: GatewayFilters): string {
  const q = new URLSearchParams();
  for (const k of ["provider", "channel", "kind", "start", "end"] as const) {
    const v = f[k];
    if (v) q.set(k, v);
  }
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** S-13 / S-15 / S-17: the verification register. */
export interface VerifFilters {
  role?: string;
  state?: string;
  attention?: string;
  includeTest?: boolean;
}
export interface VerifRow {
  id: string;
  name: string | null;
  email: string | null;
  roles: string[];
  state: string;
  provider: string | null;
  applicant_id: string | null;
  started_at: string | null;
  submitted_at: string | null;
  documents_sent_at: string | null;
  verified_at: string | null;
  rejection_reason: string | null;
  review_answer: string | null;
  manual_review: boolean;
  why: string[];
  joined_at: string | null;
  test: boolean;
}
export interface VerifRegister {
  role: string | null;
  state: string | null;
  attention: string | null;
  stuck_days: number;
  counts: Record<string, number>;
  needs_attention: Record<string, number>;
  total: number;
  opens_sumsub: boolean;
  rows: VerifRow[];
}
function verifQuery(f: VerifFilters): string {
  const q = new URLSearchParams();
  if (f.role) q.set("role", f.role);
  if (f.state) q.set("state", f.state);
  if (f.attention) q.set("attention", f.attention);
  if (f.includeTest) q.set("include_test", "true");
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** S-43 / S-44: customers' requests and the exceptions watchlist. */
export interface DeskFilters {
  state?: string;
  start?: string;
  end?: string;
  assignee?: string;
  type?: string;
  includeTest?: boolean;
}
export interface DeskLink {
  type: string | null;
  id: string | null;
  ref: string | null;
}
export interface DeskPerson {
  id: string | null;
  name: string | null;
  email: string | null;
}
interface DeskRowBase {
  id: string;
  ticket_no: string;
  state: string;
  priority: string;
  subject: string | null;
  created_at: string | null;
  resolved_at: string | null;
  hours: number | null;
  open: boolean;
  assignee: DeskPerson | null;
  assigned_at: string | null;
  linked: DeskLink | null;
  /** the ticket's file in the Control Center */
  file_url: string;
}
export interface TicketFile {
  id: string;
  ticket_no: string;
  kind: "support" | "ops_case";
  requester: DeskPerson | null;
  created_at: string | null;
  updated_at: string | null;
  state: string;
  open: boolean;
  priority: string;
  category: string | null;
  source: string;
  subject: string | null;
  summary: string | null;
  assignee: DeskPerson | null;
  assigned_at: string | null;
  mine: boolean;
  resolved_at: string | null;
  csat: number | null;
  linked: DeskLink | null;
  action_taken: string | null;
  outcome: string | null;
  messages: {
    at: string | null;
    author_type: "user" | "staff" | "system";
    author: DeskPerson | null;
    internal: boolean;
    body: string;
  }[];
  history: { at: string | null; action: string; by: string | null; status: string | null }[];
  can: { reply: boolean; status: boolean; take: boolean; release: boolean };
  statuses: string[];
  outcomes: string[];
}
export interface TicketReplyInput {
  body: string;
  internal?: boolean;
  status?: string;
  action_taken?: string;
  outcome?: string;
}
export interface RequestRow extends DeskRowBase {
  requester: DeskPerson | null;
  category: string | null;
}
export interface ExceptionRow extends DeskRowBase {
  type: string;
  action_taken: string | null;
  outcome: string | null;
  /** The viewer may record the action and outcome, and close it (REQ-094). */
  can_handle: boolean;
}
/** What assigning or handling an exception returns. */
export interface HandledCase {
  id: string;
  state: string;
  open: boolean;
  assignee: DeskPerson | null;
  assigned_at: string | null;
  action_taken: string | null;
  outcome: string | null;
  resolved_at: string | null;
}
interface DeskListBase {
  state: string | null;
  counts: Record<string, number>;
  open_now: number;
  open_unassigned: number;
  total: number;
  assignees: DeskPerson[];
}
export interface RequestList extends DeskListBase {
  resolved: number;
  avg_hours_to_resolve: number | null;
  rows: RequestRow[];
}
export interface ExceptionList extends DeskListBase {
  type: string | null;
  types: Record<string, { open: number; all: number }>;
  scope: "all" | "assigned to me";
  /** The viewer gives cases out, to one of the handlers. */
  can_assign: boolean;
  handlers: DeskPerson[];
  outcomes: string[];
  rows: ExceptionRow[];
}

function deskQuery(f: DeskFilters): string {
  const q: Record<string, string> = {};
  if (f.state) q.state = f.state;
  if (f.assignee) q.assignee = f.assignee;
  if (f.type) q.type = f.type;
  if (f.includeTest) q.include_test = "true";
  return periodQuery({ start: f.start, end: f.end }, q);
}

/** S-42 after-sales: one tab per kind. */
export type AfterKind =
  | "installments"
  | "returns"
  | "certificates"
  | "transfers"
  | "balances"
  | "gifts"
  | "family"
  | "beneficiaries"
  | "claims";
export interface AfterFilters {
  start?: string;
  end?: string;
  party?: string;
  property?: string;
  includeTest?: boolean;
}
export interface AfterRow {
  id: string;
  ref: string | null;
  state: string;
  at: string | null;
  party: CcPerson | null;
  other: CcPerson | null;
  property_id: string | null;
  property: string | null;
  units: number | null;
  amount: string | null;
}
export interface AfterList {
  kind: AfterKind;
  title: string;
  party_is: string;
  other_is: string | null;
  amount_is: string | null;
  dated: boolean;
  state: string | null;
  counts: Record<string, number>;
  total: number;
  rows: AfterRow[];
}
export interface AfterSummary {
  kinds: Record<AfterKind, number>;
  properties: { id: string; title: string }[];
  party: CcPerson | null;
}

function afterQuery(
  f: AfterFilters,
  extra: Record<string, string> = {},
): string {
  const q: Record<string, string> = { ...extra };
  if (f.party) q.party = f.party;
  if (f.property) q.property = f.property;
  if (f.includeTest) q.include_test = "true";
  return periodQuery({ start: f.start, end: f.end }, q);
}

function testQ(includeTest: boolean): Record<string, string> {
  return includeTest ? { include_test: "true" } : {};
}

function certQuery(f: CertFilters): string {
  const q = new URLSearchParams({ state: f.state });
  if (f.payment) q.set("payment", f.payment);
  if (f.property) q.set("property", f.property);
  if (f.includeTest) q.set("include_test", "true");
  return `?${q.toString()}`;
}

/** P5-1 (S-49): a download prepared in the background, as `GET /cc/exports` lists it. */
export interface ExportJob {
  id: string;
  list: string;
  address: string;
  format: ExportFormat;
  status: "queued" | "running" | "done" | "failed" | "expired";
  columns: string[];
  picked: number;
  /** a report built in the report builder (S-47) */
  built: { dataset: string; name: string | null } | null;
  rows: number | null;
  file_name: string | null;
  file_bytes: number | null;
  error: string | null;
  created_at: string;
  finished_at: string | null;
  expires_at: string | null;
  /** the approved copy of this file (S-53), when it was approved */
  approved: string | null;
  /** the person may approve it: the right to act in an area the file came from */
  may_approve?: boolean;
}

export type ExportFormat = "csv" | "xlsx" | "pdf";

/** S-53 (P5-9): a later data correction that touches an approved report's figures. */
export interface ArchiveCorrection {
  check_key: string;
  label: string;
  field: string;
  reason: string;
  corrected_at: string;
  fixed_at: string | null;
}

/** S-53 (P5-9): an approved report, kept for good with its file's hash and data fingerprint. */
export interface ArchiveRun {
  id: string;
  code: string | null;
  title: string;
  filters: string;
  format: ExportFormat;
  file_name: string;
  rows: number;
  sha256: string;
  fingerprint: string;
  approved_by: string | null;
  approved_at: string;
  note: string;
  checked_at: string | null;
  /** the last "run again and compare": the same figures (true), changed (false), never run */
  check_same: boolean | null;
  check_exact: boolean | null;
  check_rows: number | null;
  corrections: ArchiveCorrection[];
}

export interface ArchiveCheck {
  same: boolean;
  exact: boolean;
  rows_then: number;
  rows_now: number;
  checked_at: string;
}

/** REQ-103: only these columns, and only the records whose value in a column is one of these. */
export interface ExportChoice {
  columns?: string[];
  pick_column?: string;
  pick_values?: string[];
}

/** S-46: a ready report of the library. */
export interface ReportParam {
  name: string;
  kind: "period" | "test" | "choice" | "id" | "month";
  label: string;
  choices: string[];
  default: string;
  /** always sent: an investor's statement covers a chosen period */
  required: boolean;
}

/** S-45 (P5-3): a category the platform records, counted. */
export interface StatCategory {
  key: string;
  title: string;
  group: string;
  area: CcArea;
  words: string;
  dated: boolean;
  by: ("state" | "country" | "month")[];
  party_kind: string | null;
  active_words: string | null;
  screen: string | null;
  total: number;
  parties: number | null;
  active: number | null;
}
export interface StatGroup {
  value: string | null;
  count: number;
}
export interface StatDetail extends StatCategory {
  breakdown: Partial<Record<"state" | "country" | "month", StatGroup[]>>;
  /** the breakdowns cut at their largest 200 values */
  cut: ("state" | "country" | "month")[];
  test_excluded: boolean;
}
export interface StatRow {
  id: string;
  label: string | null;
  record_kind: string | null;
  party: { id: string; name: string | null; email: string | null } | null;
  state: string | null;
  country: string | null;
  at: string | null;
  property: { id: string; title: string | null } | null;
}
export interface StatQuery {
  start?: string;
  end?: string;
  includeTest?: boolean;
  state?: string;
  country?: string;
  month?: string;
  offset?: number;
}
function statQs(f: StatQuery): string {
  const q = new URLSearchParams();
  if (f.start) q.set("start", f.start);
  if (f.end) q.set("end", f.end);
  if (f.includeTest) q.set("include_test", "true");
  if (f.state !== undefined) q.set("state", f.state);
  if (f.country !== undefined) q.set("country", f.country);
  if (f.month !== undefined) q.set("month", f.month);
  if (f.offset) q.set("offset", String(f.offset));
  const t = q.toString();
  return t ? `?${t}` : "";
}

export interface ReportDef {
  code: string;
  title: string;
  group: string;
  address: string;
  scope: "investor" | "property" | "broker" | "provider" | null;
  statement: StatementKind | null;
  params: ReportParam[];
  formats: ExportFormat[];
  columns: string[];
  columns_by: Record<string, string[]>;
  screen: string | null;
  waits: string | null;
}

/** S-47 (P5-4): the report builder's choices, as the server checks them. */
export type BuildOp =
  | "is"
  | "is_not"
  | "contains"
  | "not_contains"
  | "starts_with"
  | "gte"
  | "lte"
  | "empty"
  | "not_empty";
export interface BuildCondition {
  column: string;
  op: BuildOp;
  value: string;
}
export interface BuildSpec {
  dataset: string;
  record?: string | null;
  choice?: Record<string, string>;
  start?: string | null;
  end?: string | null;
  include_test?: boolean;
  /** a list as at a month end: YYYY-MM (none = the month that ended last) */
  as_of?: string | null;
  columns?: string[];
  conditions?: BuildCondition[];
  group_by?: string[];
  totals?: string[];
}
export interface BuildTemplate {
  id: string;
  name: string;
  dataset: string;
  dataset_title: string;
  spec: BuildSpec;
  shared: boolean;
  mine: boolean;
  /** this role still downloads the template's dataset */
  usable: boolean;
  created_at: string;
  updated_at: string;
}
export interface BuilderPage {
  datasets: ReportDef[];
  ops: { op: BuildOp; label: string }[];
  no_value: BuildOp[];
  limits: {
    conditions: number;
    group_by: number;
    totals: number;
    preview_rows: number;
    preview_max: number;
  };
  templates: BuildTemplate[];
}
export interface BuildPreview {
  spec: BuildSpec;
  title: string;
  filters: string;
  header: string[];
  rows: (string | number | null)[][];
  total: number;
  shown: number;
  source_rows: number;
  fingerprint: string;
  formats: ExportFormat[];
  template?: BuildTemplate;
}

/** S-48 (P5-5): a template run on a schedule. */
export type ScheduleFrequency = "daily" | "weekly" | "monthly";
export interface ScheduleInput {
  template_id: string;
  frequency: ScheduleFrequency;
  hour: number;
  weekday: number | null;
  month_day: number | null;
  file_format: ExportFormat;
  recipients: string[];
  active: boolean;
}
export interface ReportScheduleRow extends Omit<ScheduleInput, "template_id"> {
  id: string;
  template: { id: string; name: string; dataset: string };
  next_run_at: string;
  last_run_at: string | null;
  last_result: {
    run_for: string;
    files: number;
    left_out: Record<string, string>;
    paused?: string;
    failed?: boolean;
  } | null;
  mine: boolean;
}
export interface SchedulesPage {
  schedules: ReportScheduleRow[];
  /** with the files each can be scheduled as */
  templates: (BuildTemplate & { formats: ExportFormat[] })[];
  recipients: { user_id: string; email: string | null; name: string | null }[];
  weekdays: string[];
}

/** S-50 (P5-6): the data and indicator dictionary (definitions only, never data). */
export interface DictionaryKpi {
  code: string;
  label: string;
  description: string;
  calculation: string;
  sources: string[];
  area: CcArea;
  screen: string;
  available: boolean;
  waits: string | null;
}
export interface DictionaryReport {
  code: string;
  title: string;
  group: string;
  areas: CcArea[];
  screen: string;
  formats: ExportFormat[];
  personal: boolean;
  available: boolean;
  waits: string | null;
  columns: { name: string; meaning: string | null; source: string | null }[];
}
export interface DictionaryCategory {
  key: string;
  title: string;
  group: string;
  area: CcArea;
  words: string;
  active_words: string | null;
  sources: string[];
  screen: string;
}
/** S-51 (P5-7): data quality. */
export type QualityKind = "missing" | "duplicate" | "unlinked";

export interface QualityCheck {
  key: string;
  kind: QualityKind;
  label: string;
  meaning: string;
  table: string;
  field: string;
  area: CcArea;
  /** where the record is corrected: "investor", "property" or a Control Center page */
  fix: string;
  reports: string[];
}

export interface QualityCheckRow extends QualityCheck {
  count: number;
  /** null: no count was kept that far back (not 0) */
  week_ago: number | null;
  month_ago: number | null;
  corrections: number;
  fixed: number;
}

export interface QualityCorrection {
  id: string;
  check: string;
  record_id: string;
  field: string;
  before: string | null;
  after: string | null;
  reason: string;
  reports: string[];
  corrected_at: string | null;
  /** when the check stopped finding the record; null while it still does */
  fixed_at: string | null;
  label?: string;
  by?: string | null;
}

export interface QualityRecord {
  record_id: string;
  person: { id: string; name: string | null; email: string | null } | null;
  property: { id: string; title: string | null } | null;
  detail: string | null;
  at: string | null;
  corrections: QualityCorrection[];
}

export interface QualityRecords {
  check: QualityCheck;
  total: number;
  shown: number;
  rows: QualityRecord[];
  can_record: boolean;
  /** the person opens the file pages the records link to */
  opens_file: boolean;
}

/** S-52 (P5-8): one list as it was at a month end. */
export type HistoryKind = "holdings" | "wallets" | "arrears";

export interface HistoryMonth {
  as_of: string;
  taken_at: string | null;
  holdings: number;
  balances: number;
  arrears: number;
}

export interface HistoryPage {
  kind: HistoryKind;
  as_of: string;
  /** null = not available (arrears of a month before the first snapshot) */
  source: "snapshot" | "ledger" | null;
  taken_at: string | null;
  /** taken more than a day after the month end */
  taken_late: boolean;
  first_snapshot: string | null;
  header: string[];
  total: number | null;
  totals: Record<string, number | string> | null;
  rows: (string | number)[][];
  opens_file: boolean;
  months: HistoryMonth[];
}

export interface CorrectionInput {
  record_id: string;
  before?: string;
  after?: string;
  reason: string;
}

export interface DictionaryPage {
  kpis: DictionaryKpi[];
  reports: DictionaryReport[];
  categories: DictionaryCategory[];
  terms: { label: string; description: string }[];
  owners: Partial<
    Record<CcArea, { key: string; name: string; name_ar: string }[]>
  >;
  not_available: string;
}

export interface ExportList {
  keep_days: number;
  rows: ExportJob[];
}

/** P6 (S-01 … S-08): the executive dashboard. A money figure is one value per currency (never
 * added across currencies); hours and ratios are text with two decimals, null with no record. */
export type KpiMoney = { currency: string; value: string }[];
export type KpiValue = number | string | null | KpiMoney;
export type KpiUnit = "count" | "money" | "units" | "hours" | "ratio";

export interface KpiDefinition {
  label: string;
  description: string;
  calculation: string;
  sources: string[];
}

export interface KpiCard {
  key: string;
  kpi: string;
  label: string;
  words: string;
  unit: KpiUnit;
  /** measured over the period and compared with the one before */
  flow: boolean;
  measure: "count" | "sum" | "distinct" | "avg" | "per";
  dims: string[];
  definition: KpiDefinition | null;
  value: KpiValue;
  previous: KpiValue;
  change:
    | { value: number | string; pct: string | null }
    | { currency: string; value: string; pct: string | null }[]
    | null;
}

export interface KpiTableRow {
  value: string | null;
  label: string | null;
  currency: string | null;
  figure: number | string | null;
}

export interface KpiTable {
  key: string;
  title: string;
  figure: string;
  dim: string;
  rows: KpiTableRow[];
  more: boolean;
  total: KpiValue;
  top: number | null;
  top_share: { currency: string | null; pct: string | null }[] | null;
  unit: KpiUnit;
  kpi: string;
  definition: KpiDefinition | null;
}

export interface DashboardScreenHead {
  key: string;
  code: string;
  title: string;
}

export interface DashboardScreen {
  screen: string;
  code: string;
  title: string;
  start: string;
  end: string;
  previous_start: string;
  previous_end: string;
  include_test: boolean;
  at: string;
  cards: KpiCard[];
  tables: KpiTable[];
}

export interface KpiColumn {
  key: string;
  label: string;
  kind: string;
}

export interface KpiRecords {
  key: string;
  kpi: string;
  label: string;
  words: string;
  unit: KpiUnit;
  flow: boolean;
  measure: string;
  dims: string[];
  definition: KpiDefinition | null;
  start: string;
  end: string;
  include_test: boolean;
  dim: string | null;
  dim_value: string | null;
  value: KpiValue;
  total: number;
  /** when the figure was worked out (UTC) */
  at: string;
  columns: KpiColumn[];
  rows: (string | number | null)[][];
}

/** What a Control Center download throws when the list was sent to be prepared in the
 * background: no message (the page shows none), the notice is a toast with a way to Downloads. */
export const EXPORT_QUEUED = "CC_EXPORT_QUEUED";

/** A Control Center download. A list too long to download at once is not refused: it is asked
 * for as a background job with the same filters, and the person is told where to find it. */
export async function ccBlob(path: string): Promise<Blob> {
  try {
    return await fetchBlob(path);
  } catch (e) {
    const limit = (e as ApiError)?.details as { limit?: number } | undefined;
    if (
      !(e instanceof ApiError) ||
      e.code !== "CC_EXPORT_TOO_LARGE" ||
      !limit?.limit ||
      // only list downloads (CSV) are prepared in the background; anything else keeps its error
      !/\.csv(\?|$)/.test(path)
    )
      throw e;
    await ccApi.requestExport(path);
    toast.success(
      "This list is long, so it is being prepared in the background.",
      {
        description: "You will find the file under Downloads.",
        action: {
          label: "Open Downloads",
          onClick: () => window.location.assign("/control-center/downloads"),
        },
      },
    );
    throw new ApiError(EXPORT_QUEUED, "", 202);
  }
}

export const ccApi = {
  me(): Promise<CcMe> {
    return apiRequest<CcMe>("/api/v1/cc/me");
  },
  audit(f: AuditFilters, limit: number, offset: number): Promise<AuditPage> {
    return apiRequest<AuditPage>(
      `/api/v1/cc/audit${auditQuery(f, { limit, offset })}`,
    );
  },
  auditEntry(id: string): Promise<AuditEntry> {
    return apiRequest<AuditEntry>(`/api/v1/cc/audit/${encodeURIComponent(id)}`);
  },
  auditFacets(): Promise<{ actions: string[]; entity_types: string[] }> {
    return apiRequest("/api/v1/cc/audit/facets");
  },
  search(q: string): Promise<{ q: string; groups: SearchGroup[] }> {
    return apiRequest(`/api/v1/cc/search?q=${encodeURIComponent(q)}`);
  },
  staffRoles(): Promise<StaffRoleRights[]> {
    return apiRequest("/api/v1/cc/staff/roles");
  },
  staffMembers(): Promise<StaffMemberRow[]> {
    return apiRequest("/api/v1/cc/staff/members");
  },
  grantRole(email: string, role_key: string): Promise<{ grant_id: string }> {
    return apiRequest("/api/v1/cc/staff/members", {
      method: "POST",
      body: { email, role_key },
    });
  },
  revokeRole(grantId: string): Promise<void> {
    return apiRequest(
      `/api/v1/cc/staff/members/${encodeURIComponent(grantId)}`,
      { method: "DELETE" },
    );
  },
  updateRole(
    key: string,
    body: {
      areas?: Partial<Record<CcArea, CcAreaRights>>;
      sees?: string[];
      limits?: Partial<Record<CcArea, string | null>>;
    },
  ): Promise<{ changed: boolean }> {
    return apiRequest(`/api/v1/cc/staff/roles/${encodeURIComponent(key)}`, {
      method: "PATCH",
      body,
    });
  },
  investorCounts(f: InvestorFilters): Promise<{
    counts: InvestorCount[];
    test_excluded: boolean;
    closed_excluded: boolean;
  }> {
    return apiRequest(`/api/v1/cc/investors/counts${auditQuery(f)}`);
  },
  investors(
    f: InvestorFilters,
    segment: InvestorSegment,
    offset = 0,
    limit = 50,
  ): Promise<InvestorPage> {
    return apiRequest(
      `/api/v1/cc/investors${auditQuery(f, { segment, limit, offset })}`,
    );
  },
  investor(id: string): Promise<InvestorOverview> {
    return apiRequest(`/api/v1/cc/investors/${encodeURIComponent(id)}`);
  },
  investorTab<T>(
    id: string,
    tab: string,
    extra: Record<string, string> = {},
  ): Promise<T> {
    const qs = new URLSearchParams(extra).toString();
    return apiRequest<T>(
      `/api/v1/cc/investors/${encodeURIComponent(id)}/${tab}${qs ? `?${qs}` : ""}`,
    );
  },
  investorFacets(): Promise<InvestorFacets> {
    return apiRequest("/api/v1/cc/investors/facets");
  },
  investorsCsv(f: InvestorFilters, segment: InvestorSegment): Promise<Blob> {
    return ccBlob(
      `/api/v1/cc/investors/export.csv${auditQuery(f, { segment })}`,
    );
  },
  investorStatement(
    id: string,
    kind: StatementKind,
    params: Record<string, string>,
  ): Promise<Blob> {
    const qs = new URLSearchParams(params).toString();
    return ccBlob(
      `/api/v1/cc/investors/${encodeURIComponent(id)}/statements/${kind}?${qs}`,
    );
  },
  propertyCounts(f: PropertyFilters): Promise<PropertyCounts> {
    return apiRequest(`/api/v1/cc/properties/counts${auditQuery(f)}`);
  },
  properties(
    f: PropertyFilters,
    segment: PropertySegment,
    offset = 0,
    limit = 50,
  ): Promise<PropertyPage> {
    return apiRequest(
      `/api/v1/cc/properties${auditQuery(f, { segment, limit, offset })}`,
    );
  },
  propertyFacets(): Promise<PropertyFacets> {
    return apiRequest("/api/v1/cc/properties/facets");
  },
  propertiesCsv(f: PropertyFilters, segment: PropertySegment): Promise<Blob> {
    return ccBlob(
      `/api/v1/cc/properties/export.csv${auditQuery(f, { segment })}`,
    );
  },
  property(id: string): Promise<PropertyOverview> {
    return apiRequest(`/api/v1/cc/properties/${encodeURIComponent(id)}`);
  },
  propertyTabCsv(
    id: string,
    tab: "buyers" | "prices" | "returns",
    includeTest = false,
  ): Promise<Blob> {
    return ccBlob(
      `/api/v1/cc/properties/${encodeURIComponent(id)}/${tab}/export.csv${includeTest ? "?include_test=true" : ""}`,
    );
  },
  propertyTab<T>(id: string, tab: string, includeTest = false): Promise<T> {
    return apiRequest<T>(
      `/api/v1/cc/properties/${encodeURIComponent(id)}/${tab}${includeTest ? "?include_test=true" : ""}`,
    );
  },
  projects(): Promise<{ total: number; rows: ProjectRow[] }> {
    return apiRequest("/api/v1/cc/projects");
  },
  project(id: string): Promise<ProjectFile> {
    return apiRequest(`/api/v1/cc/projects/${encodeURIComponent(id)}`);
  },
  developers(): Promise<{ total: number; rows: DeveloperRow[] }> {
    return apiRequest("/api/v1/cc/developers");
  },
  developer(id: string): Promise<DeveloperFile> {
    return apiRequest(`/api/v1/cc/developers/${encodeURIComponent(id)}`);
  },
  owners(includeTest = false): Promise<{ total: number; rows: OwnerRow[] }> {
    return apiRequest(
      `/api/v1/cc/owners${includeTest ? "?include_test=true" : ""}`,
    );
  },
  owner(id: string): Promise<OwnerFile> {
    return apiRequest(`/api/v1/cc/owners/${encodeURIComponent(id)}`);
  },
  ownerSubmissions(show: SubmissionShow): Promise<SubmissionList> {
    return apiRequest(`/api/v1/cc/owner-submissions?show=${show}`);
  },
  ownerSubmission(id: string): Promise<SubmissionFile> {
    return apiRequest(`/api/v1/cc/owner-submissions/${encodeURIComponent(id)}`);
  },
  decideSubmission(
    id: string,
    action: SubmissionDecision,
    note?: string,
  ): Promise<SubmissionFile> {
    return apiRequest(
      `/api/v1/cc/owner-submissions/${encodeURIComponent(id)}/decision`,
      { method: "POST", body: { action, note: note || null } },
    );
  },
  brokers(includeTest = false, p: Period = {}): Promise<BrokerList> {
    return apiRequest(
      `/api/v1/cc/brokers${periodQuery(p, includeTest ? { include_test: "true" } : {})}`,
    );
  },
  brokersCsv(includeTest = false, p: Period = {}): Promise<Blob> {
    return ccBlob(
      `/api/v1/cc/brokers/export.csv${periodQuery(p, includeTest ? { include_test: "true" } : {})}`,
    );
  },
  broker(id: string, p: BrokerScope = {}): Promise<BrokerFile> {
    return apiRequest(
      `/api/v1/cc/brokers/${encodeURIComponent(id)}${periodQuery(p, scopeExtra(p))}`,
    );
  },
  brokerReferrals(id: string, p: BrokerScope = {}): Promise<BrokerReferrals> {
    return apiRequest(
      `/api/v1/cc/brokers/${encodeURIComponent(id)}/referrals${periodQuery(p, scopeExtra(p))}`,
    );
  },
  brokerCommissions(
    id: string,
    state: CommissionState | null,
    p: BrokerScope = {},
  ): Promise<BrokerCommissions> {
    const q = periodQuery(p, { ...scopeExtra(p), ...(state ? { state } : {}) });
    return apiRequest(
      `/api/v1/cc/brokers/${encodeURIComponent(id)}/commissions${q}`,
    );
  },
  brokerStatementCsv(
    id: string,
    p: BrokerScope = {},
    state: CommissionState | null = null,
  ): Promise<Blob> {
    const q = periodQuery(p, { ...scopeExtra(p), ...(state ? { state } : {}) });
    return ccBlob(
      `/api/v1/cc/brokers/${encodeURIComponent(id)}/statement.csv${q}`,
    );
  },
  secondary(p: Period, includeTest = false): Promise<SecondarySummary> {
    return apiRequest(
      `/api/v1/cc/secondary${periodQuery(p, testQ(includeTest))}`,
    );
  },
  offers(
    state: OfferState,
    includeTest = false,
  ): Promise<{
    state: OfferState;
    counts: Record<OfferState, number>;
    rows: OfferRow[];
  }> {
    return apiRequest(
      `/api/v1/cc/secondary/offers${periodQuery({}, { state, ...testQ(includeTest) })}`,
    );
  },
  trades(
    p: Period,
    includeTest = false,
  ): Promise<{ total: number; rows: TradeRow[] }> {
    return apiRequest(
      `/api/v1/cc/secondary/trades${periodQuery(p, testQ(includeTest))}`,
    );
  },
  tradesCsv(p: Period, includeTest = false): Promise<Blob> {
    return ccBlob(
      `/api/v1/cc/secondary/trades/export.csv${periodQuery(p, testQ(includeTest))}`,
    );
  },
  trade(id: string): Promise<TradeFile> {
    return apiRequest(`/api/v1/cc/secondary/trades/${encodeURIComponent(id)}`);
  },
  liquidity(p: Period, includeTest = false): Promise<LiquiditySummary> {
    return apiRequest(
      `/api/v1/cc/liquidity${periodQuery(p, testQ(includeTest))}`,
    );
  },
  lpRequests(
    state: RequestState,
    includeTest = false,
  ): Promise<{
    state: RequestState;
    counts: Record<RequestState, number>;
    rows: LpRequestRow[];
  }> {
    return apiRequest(
      `/api/v1/cc/liquidity/requests${periodQuery({}, { state, ...testQ(includeTest) })}`,
    );
  },
  lpRequestsCsv(state: RequestState, includeTest = false): Promise<Blob> {
    return ccBlob(
      `/api/v1/cc/liquidity/requests/export.csv${periodQuery({}, { state, ...testQ(includeTest) })}`,
    );
  },
  lpRequest(id: string): Promise<LpRequestFile> {
    return apiRequest(`/api/v1/cc/liquidity/requests/${encodeURIComponent(id)}`);
  },
  providers(
    includeTest = false,
  ): Promise<{ currency: string; total: number; rows: ProviderRow[] }> {
    return apiRequest(
      `/api/v1/cc/providers${periodQuery({}, testQ(includeTest))}`,
    );
  },
  provider(id: string): Promise<ProviderFile> {
    return apiRequest(`/api/v1/cc/providers/${encodeURIComponent(id)}`);
  },
  providerCsv(id: string): Promise<Blob> {
    return ccBlob(
      `/api/v1/cc/providers/${encodeURIComponent(id)}/statement.csv`,
    );
  },
  money(f: MoneyFilters): Promise<MoneyOverview> {
    const q = new URLSearchParams();
    if (f.start) q.set("start", f.start);
    if (f.end) q.set("end", f.end);
    if (f.includeTest) q.set("include_test", "true");
    const s = q.toString();
    return apiRequest(`/api/v1/cc/money${s ? `?${s}` : ""}`);
  },
  statements(account?: string): Promise<StatementList> {
    const q = account ? `?account=${encodeURIComponent(account)}` : "";
    return apiRequest(`/api/v1/cc/reconciliation/statements${q}`);
  },
  importStatement(
    account: string,
    file: File,
    dateOrder?: string,
  ): Promise<ImportResult> {
    const fd = new FormData();
    fd.append("account", account);
    fd.append("file", file);
    if (dateOrder) fd.append("date_order", dateOrder);
    return apiRequest("/api/v1/cc/reconciliation/statements", {
      method: "POST",
      body: fd,
    });
  },
  autoMatch(account: string): Promise<{ matched: number }> {
    return apiRequest(
      `/api/v1/cc/reconciliation/accounts/${encodeURIComponent(account)}/auto-match`,
      {
        method: "POST",
      },
    );
  },
  statementLines(
    f: LineFilters,
    limit: number,
    offset: number,
  ): Promise<LineList> {
    return apiRequest(
      `/api/v1/cc/reconciliation/lines${lineQuery(f, limit, offset)}`,
    );
  },
  statementLinesCsv(f: LineFilters): Promise<Blob> {
    return ccBlob(`/api/v1/cc/reconciliation/lines/export.csv${lineQuery(f)}`);
  },
  lineCandidates(id: string): Promise<LineCandidates> {
    return apiRequest(
      `/api/v1/cc/reconciliation/lines/${encodeURIComponent(id)}/candidates`,
    );
  },
  lineAction(
    id: string,
    action: LineAction,
    body: LineActionBody,
  ): Promise<{ id: string; state: string }> {
    return apiRequest(
      `/api/v1/cc/reconciliation/lines/${encodeURIComponent(id)}/${action}`,
      {
        method: "POST",
        body,
      },
    );
  },
  differences(
    account: string | undefined,
    includeTest: boolean,
  ): Promise<Differences> {
    const q = new URLSearchParams();
    if (account) q.set("account", account);
    if (includeTest) q.set("include_test", "true");
    const s = q.toString();
    return apiRequest(
      `/api/v1/cc/reconciliation/differences${s ? `?${s}` : ""}`,
    );
  },
  bankAccounts(includeTest: boolean): Promise<BankAccounts> {
    return apiRequest(
      `/api/v1/cc/bank/accounts${includeTest ? "?include_test=true" : ""}`,
    );
  },
  withdrawals(f: WithdrawalFilters): Promise<WithdrawalList> {
    return apiRequest(`/api/v1/cc/bank/withdrawals${withdrawalQuery(f)}`);
  },
  withdrawal(id: string): Promise<WithdrawalFile> {
    return apiRequest(`/api/v1/cc/bank/withdrawals/${encodeURIComponent(id)}`);
  },
  withdrawalStep(
    id: string,
    step: WithdrawalStep,
    body: { reference?: string; reason?: string } = {},
  ): Promise<WithdrawalFile> {
    return apiRequest(
      `/api/v1/cc/bank/withdrawals/${encodeURIComponent(id)}/${step}`,
      { method: "POST", body },
    );
  },
  withdrawalsCsv(f: WithdrawalFilters): Promise<Blob> {
    return ccBlob(
      `/api/v1/cc/bank/withdrawals/export.csv${withdrawalQuery(f)}`,
    );
  },
  wallets(f: WalletFilters): Promise<WalletList> {
    return apiRequest(`/api/v1/cc/wallets${walletQuery(f)}`);
  },
  walletsCsv(f: WalletFilters): Promise<Blob> {
    return ccBlob(`/api/v1/cc/wallets/export.csv${walletQuery(f)}`);
  },
  walletStatement(id: string, p: Period): Promise<WalletStatement> {
    const q = new URLSearchParams();
    if (p.start) q.set("start", p.start);
    if (p.end) q.set("end", p.end);
    const s = q.toString();
    return apiRequest(
      `/api/v1/cc/wallets/${encodeURIComponent(id)}${s ? `?${s}` : ""}`,
    );
  },
  payments(f: PayFilters): Promise<PayRegister> {
    return apiRequest(`/api/v1/cc/payments${payQuery(f)}`);
  },
  paymentsCsv(f: PayFilters): Promise<Blob> {
    return ccBlob(`/api/v1/cc/payments/export.csv${payQuery(f)}`);
  },
  gatewayMessages(f: GatewayFilters): Promise<GatewayList> {
    return apiRequest(`/api/v1/cc/payments/messages${gatewayQuery(f)}`);
  },
  gatewayMessage(id: string): Promise<GatewayBody> {
    return apiRequest(`/api/v1/cc/payments/messages/${encodeURIComponent(id)}`);
  },
  verification(f: VerifFilters): Promise<VerifRegister> {
    return apiRequest(`/api/v1/cc/verification${verifQuery(f)}`);
  },
  verificationCsv(f: VerifFilters): Promise<Blob> {
    return ccBlob(`/api/v1/cc/verification/export.csv${verifQuery(f)}`);
  },
  openInSumsub(userId: string): Promise<{ url: string }> {
    return apiRequest(
      `/api/v1/cc/verification/${encodeURIComponent(userId)}/sumsub`,
      { method: "POST" },
    );
  },
  ticket(id: string): Promise<TicketFile> {
    return apiRequest(`/api/v1/cc/support/tickets/${encodeURIComponent(id)}`);
  },
  ticketReply(id: string, body: TicketReplyInput): Promise<TicketFile> {
    return apiRequest(`/api/v1/cc/support/tickets/${encodeURIComponent(id)}/reply`, {
      method: "POST",
      body,
    });
  },
  ticketStatus(id: string, status: string): Promise<TicketFile> {
    return apiRequest(`/api/v1/cc/support/tickets/${encodeURIComponent(id)}/status`, {
      method: "POST",
      body: { status },
    });
  },
  ticketTake(id: string, take: boolean): Promise<TicketFile> {
    return apiRequest(
      `/api/v1/cc/support/tickets/${encodeURIComponent(id)}/${take ? "take" : "release"}`,
      { method: "POST", body: {} },
    );
  },
  supportRequests(f: DeskFilters): Promise<RequestList> {
    return apiRequest(`/api/v1/cc/support/requests${deskQuery(f)}`);
  },
  supportRequestsCsv(f: DeskFilters): Promise<Blob> {
    return ccBlob(`/api/v1/cc/support/requests/export.csv${deskQuery(f)}`);
  },
  exceptions(f: DeskFilters): Promise<ExceptionList> {
    return apiRequest(`/api/v1/cc/support/exceptions${deskQuery(f)}`);
  },
  assignException(id: string, assigneeId: string | null): Promise<HandledCase> {
    return apiRequest(`/api/v1/cc/support/exceptions/${encodeURIComponent(id)}/assign`, {
      method: "POST",
      body: { assignee_id: assigneeId },
    });
  },
  handleException(
    id: string,
    body: { action_taken?: string; outcome?: string; close: boolean },
  ): Promise<HandledCase> {
    return apiRequest(`/api/v1/cc/support/exceptions/${encodeURIComponent(id)}/handle`, {
      method: "POST",
      body,
    });
  },
  exceptionsCsv(f: DeskFilters): Promise<Blob> {
    return ccBlob(`/api/v1/cc/support/exceptions/export.csv${deskQuery(f)}`);
  },
  afterSales(
    kind: AfterKind,
    state: string | null,
    f: AfterFilters,
  ): Promise<AfterList> {
    return apiRequest(
      `/api/v1/cc/after-sales${afterQuery(f, { kind, ...(state ? { state } : {}) })}`,
    );
  },
  afterSalesSummary(f: AfterFilters): Promise<AfterSummary> {
    return apiRequest(`/api/v1/cc/after-sales/summary${afterQuery(f)}`);
  },
  afterSalesCsv(
    kind: AfterKind,
    state: string | null,
    f: AfterFilters,
  ): Promise<Blob> {
    return ccBlob(
      `/api/v1/cc/after-sales/export.csv${afterQuery(f, { kind, ...(state ? { state } : {}) })}`,
    );
  },
  certificates(f: CertFilters): Promise<CertificateRegister> {
    return apiRequest(`/api/v1/cc/certificates${certQuery(f)}`);
  },
  certificatesCsv(f: CertFilters): Promise<Blob> {
    return ccBlob(`/api/v1/cc/certificates/export.csv${certQuery(f)}`);
  },
  watchlist(
    kind: WatchKind,
    includeTest = false,
    property?: string,
  ): Promise<Watchlist> {
    const q = new URLSearchParams({ kind });
    if (property) q.set("property", property);
    if (includeTest) q.set("include_test", "true");
    return apiRequest(`/api/v1/cc/certificates/watchlist?${q.toString()}`);
  },
  auditCsv(f: AuditFilters): Promise<Blob> {
    return ccBlob(`/api/v1/cc/audit/export.csv${auditQuery(f)}`);
  },
  exports(): Promise<ExportList> {
    return apiRequest<ExportList>("/api/v1/cc/exports");
  },
  requestExport(
    address: string,
    fileFormat: ExportFormat = "csv",
    choice: ExportChoice = {},
  ): Promise<ExportJob> {
    return apiRequest<ExportJob>("/api/v1/cc/exports", {
      method: "POST",
      body: { address, file_format: fileFormat, ...choice },
    });
  },
  exportAgain(id: string, fileFormat: ExportFormat): Promise<ExportJob> {
    return apiRequest<ExportJob>(
      `/api/v1/cc/exports/${encodeURIComponent(id)}/again`,
      { method: "POST", body: { file_format: fileFormat } },
    );
  },
  reports(): Promise<{ reports: ReportDef[] }> {
    return apiRequest("/api/v1/cc/reports");
  },
  dictionary(): Promise<DictionaryPage> {
    return apiRequest("/api/v1/cc/dictionary");
  },
  quality(): Promise<{ checks: QualityCheckRow[]; at: string | null }> {
    return apiRequest("/api/v1/cc/quality");
  },
  qualityRecords(key: string): Promise<QualityRecords> {
    return apiRequest(`/api/v1/cc/quality/${encodeURIComponent(key)}`);
  },
  qualityCorrections(): Promise<{ rows: QualityCorrection[] }> {
    return apiRequest("/api/v1/cc/quality/corrections");
  },
  recordCorrection(
    key: string,
    body: CorrectionInput,
  ): Promise<QualityCorrection> {
    return apiRequest(
      `/api/v1/cc/quality/${encodeURIComponent(key)}/corrections`,
      {
        method: "POST",
        body,
      },
    );
  },
  qualityCsv(): Promise<Blob> {
    return ccBlob("/api/v1/cc/quality/export.csv");
  },
  history(params: {
    kind: HistoryKind;
    as_of?: string;
    include_test?: boolean;
  }): Promise<HistoryPage> {
    const q = new URLSearchParams({ kind: params.kind });
    if (params.as_of) q.set("as_of", params.as_of);
    if (params.include_test) q.set("include_test", "true");
    return apiRequest(`/api/v1/cc/history?${q}`);
  },
  historyCsv(params: {
    kind: HistoryKind;
    as_of?: string;
    include_test?: boolean;
  }): Promise<Blob> {
    const q = new URLSearchParams({ kind: params.kind });
    if (params.as_of) q.set("as_of", params.as_of);
    if (params.include_test) q.set("include_test", "true");
    return ccBlob(`/api/v1/cc/history/export.csv?${q}`);
  },
  schedules(): Promise<SchedulesPage> {
    return apiRequest("/api/v1/cc/schedules");
  },
  saveSchedule(body: ScheduleInput, id?: string): Promise<ReportScheduleRow> {
    return id
      ? apiRequest(`/api/v1/cc/schedules/${encodeURIComponent(id)}`, {
          method: "PUT",
          body,
        })
      : apiRequest("/api/v1/cc/schedules", { method: "POST", body });
  },
  scheduleActive(id: string, active: boolean): Promise<ReportScheduleRow> {
    return apiRequest(`/api/v1/cc/schedules/${encodeURIComponent(id)}/active`, {
      method: "PUT",
      body: { active },
    });
  },
  deleteSchedule(id: string): Promise<{ deleted: string }> {
    return apiRequest(`/api/v1/cc/schedules/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
  },
  builder(): Promise<BuilderPage> {
    return apiRequest("/api/v1/cc/builder");
  },
  buildPreview(spec: BuildSpec): Promise<BuildPreview> {
    return apiRequest("/api/v1/cc/builder/preview", {
      method: "POST",
      body: { spec },
    });
  },
  buildDownload(
    spec: BuildSpec,
    fileFormat: ExportFormat,
    name = "",
  ): Promise<ExportJob> {
    return apiRequest("/api/v1/cc/builder/download", {
      method: "POST",
      body: { spec, file_format: fileFormat, name },
    });
  },
  saveTemplate(
    body: { name: string; shared: boolean; spec: BuildSpec },
    id?: string,
  ): Promise<BuildTemplate> {
    return id
      ? apiRequest(`/api/v1/cc/builder/templates/${encodeURIComponent(id)}`, {
          method: "PUT",
          body,
        })
      : apiRequest("/api/v1/cc/builder/templates", { method: "POST", body });
  },
  deleteTemplate(id: string): Promise<{ deleted: string }> {
    return apiRequest(
      `/api/v1/cc/builder/templates/${encodeURIComponent(id)}`,
      {
        method: "DELETE",
      },
    );
  },
  runTemplate(id: string): Promise<BuildPreview> {
    return apiRequest(
      `/api/v1/cc/builder/templates/${encodeURIComponent(id)}/preview`,
      { method: "POST" },
    );
  },
  downloadTemplate(id: string, fileFormat: ExportFormat): Promise<ExportJob> {
    return apiRequest(
      `/api/v1/cc/builder/templates/${encodeURIComponent(id)}/download`,
      { method: "POST", body: { file_format: fileFormat } },
    );
  },
  stats(
    f: StatQuery,
  ): Promise<{ categories: StatCategory[]; test_excluded: boolean }> {
    return apiRequest(`/api/v1/cc/stats${statQs(f)}`);
  },
  statsCategory(key: string, f: StatQuery): Promise<StatDetail> {
    return apiRequest(
      `/api/v1/cc/stats/${encodeURIComponent(key)}${statQs(f)}`,
    );
  },
  statsRows(
    key: string,
    f: StatQuery,
  ): Promise<StatCategory & { offset: number; rows: StatRow[] }> {
    return apiRequest(
      `/api/v1/cc/stats/${encodeURIComponent(key)}/rows${statQs(f)}`,
    );
  },
  exportFile(id: string): Promise<Blob> {
    return fetchBlob(`/api/v1/cc/exports/${encodeURIComponent(id)}/file`);
  },
  approveExport(id: string, note: string): Promise<ArchiveRun> {
    return apiRequest(`/api/v1/cc/exports/${encodeURIComponent(id)}/approve`, {
      method: "POST",
      body: { note },
    });
  },
  archive(): Promise<{ rows: ArchiveRun[] }> {
    return apiRequest("/api/v1/cc/archive");
  },
  archiveFile(id: string): Promise<Blob> {
    return fetchBlob(`/api/v1/cc/archive/${encodeURIComponent(id)}/file`);
  },
  archiveCheck(id: string): Promise<ArchiveCheck> {
    return apiRequest(`/api/v1/cc/archive/${encodeURIComponent(id)}/check`, {
      method: "POST",
    });
  },
  dashboardScreens(): Promise<{
    screens: DashboardScreenHead[];
    default_days: number;
  }> {
    return apiRequest("/api/v1/cc/dashboard");
  },
  dashboard(screen: string, f: KpiQuery): Promise<DashboardScreen> {
    return apiRequest(
      `/api/v1/cc/dashboard/${encodeURIComponent(screen)}${kpiQs(f)}`,
    );
  },
  kpiRecords(key: string, f: KpiQuery): Promise<KpiRecords> {
    return apiRequest(
      `/api/v1/cc/kpis/${encodeURIComponent(key)}/records${kpiQs(f)}`,
    );
  },
  kpiCsv(key: string, f: KpiQuery): Promise<Blob> {
    return ccBlob(
      `/api/v1/cc/kpis/${encodeURIComponent(key)}/export.csv${kpiQs({
        ...f,
        offset: undefined,
        limit: undefined,
      })}`,
    );
  },
  /** The same records as an Excel file, prepared in the background (Downloads). */
  kpiExcel(key: string, f: KpiQuery): Promise<ExportJob> {
    return ccApi.requestExport(
      `/api/v1/cc/kpis/${encodeURIComponent(key)}/export.csv${kpiQs({
        ...f,
        offset: undefined,
        limit: undefined,
      })}`,
      "xlsx",
    );
  },
  /** R-25 / R-26: the funding pack, internal in detail or external in totals (S-57). */
  fundingPack(
    kind: "internal" | "external",
    f: { start: string; end: string; country: string; includeTest: boolean },
    format: ExportFormat,
  ): Promise<ExportJob> {
    const q = new URLSearchParams({ start: f.start, end: f.end, property_country: f.country });
    if (f.includeTest) q.set("include_test", "true");
    return ccApi.requestExport(`/api/v1/cc/funding-pack/${kind}/export.csv?${q}`, format);
  },
  /** R-27: every figure of the period with the period before, prepared in the background. */
  summaryFile(f: KpiQuery, format: ExportFormat): Promise<ExportJob> {
    return ccApi.requestExport(
      `/api/v1/cc/executive-summary/export.csv${kpiQs({
        start: f.start,
        end: f.end,
        includeTest: f.includeTest,
      })}`,
      format,
    );
  },
};

/** The period, the test switch and a breakdown value, as the dashboard's address keeps them. */
export interface KpiQuery {
  start?: string;
  end?: string;
  includeTest?: boolean;
  dim?: string;
  /** a breakdown value; "-" is no value */
  value?: string;
  offset?: number;
  limit?: number;
}

function kpiQs(f: KpiQuery): string {
  const q = new URLSearchParams();
  if (f.start) q.set("start", f.start);
  if (f.end) q.set("end", f.end);
  if (f.includeTest) q.set("include_test", "true");
  if (f.dim) {
    q.set("dim", f.dim);
    q.set("value", f.value ?? "-");
  }
  if (f.offset) q.set("offset", String(f.offset));
  if (f.limit) q.set("limit", String(f.limit));
  const t = q.toString();
  return t ? `?${t}` : "";
}
