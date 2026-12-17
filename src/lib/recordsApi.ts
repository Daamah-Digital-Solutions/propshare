/**
 * The records sections of the Control Center (/api/v1/cc/records; client letter 2026-12-15):
 * expenses, service providers and their fees, technical assets and renewals, rights and their
 * documents, the operating result. The server decides every right and masks what it may not show;
 * these types only describe what comes back.
 */
import {
  ApiError,
  apiRequest,
  apiUrl,
  fetchBlob,
  getAccessToken,
  refreshAccessToken,
} from "@/lib/api";

const R = "/api/v1/cc/records";

/** An entry of a list kept in the Control Center (platform, entity, category …). */
export interface Named {
  id: string;
  name: string;
  name_ar: string | null;
}
export interface Who {
  id: string;
  name: string | null;
  email: string | null;
}
export interface ListEntry extends Named {
  kind: string;
  key: string | null;
  active: boolean;
}
export type ListKind =
  | "platform"
  | "entity"
  | "department"
  | "expense_category"
  | "service_category"
  | "asset_category"
  | "payment_method";
export type Section = "expense" | "fee" | "provider" | "asset" | "renewal" | "right";

export interface RecordsSetup {
  lists: Record<ListKind, ListEntry[]>;
  settings: { separate_entry_approval: boolean; alert_days: number[] };
  people: Who[];
  doc_types: Record<Section, string[]>;
  revenue_kinds: string[];
}
export interface FxRate {
  id: string;
  currency: string;
  rate_to_usd: string;
  rate_date: string;
  source: string | null;
  created_at: string | null;
}
export interface MoneyFields {
  currency: string;
  amount: string;
  tax: string;
  total: string;
  fx_rate: string | null;
  fx_date: string | null;
  total_usd: string | null;
}
export interface HistoryEntry {
  at: string;
  action: string;
  by: string | null;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
}
export interface CcFile {
  id: string;
  ref: string;
  section: Section;
  record_id: string;
  payment_id: string | null;
  doc_group: string;
  version: number;
  is_current: boolean;
  doc_type: string;
  title: string | null;
  doc_number: string | null;
  doc_date: string | null;
  expires_on: string | null;
  filename: string;
  content_type: string;
  size: number;
  sha256: string;
  scan_status: string;
  review_status: "not_needed" | "pending" | "approved" | "rejected";
  reviewed_by: Who | null;
  reviewed_at: string | null;
  review_note: string | null;
  note: string | null;
  uploaded_by: Who | null;
  uploaded_at: string;
  previewable: boolean;
}

// --- expenses -------------------------------------------------------------------------------- //
export type ExpenseState =
  | "draft"
  | "in_review"
  | "approved"
  | "partly_paid"
  | "paid"
  | "rejected"
  | "cancelled";
export interface ExpenseRow extends MoneyFields {
  id: string;
  ref: string;
  expense_date: string;
  description: string | null;
  category: Named | null;
  beneficiary: string | null;
  provider: { id: string; name: string | null } | null;
  requested_by: string | null;
  platform: Named | null;
  entity: Named | null;
  department: Named | null;
  property: { id: string; title: string | null } | null;
  project: string | null;
  due_date: string | null;
  status: ExpenseState;
  status_reason: string | null;
  source: string;
  paid: string;
  remaining: string;
  paid_usd: string | null;
  remaining_usd: string | null;
  last_paid_on: string | null;
  files: number;
}
export interface ExpensePayment {
  id: string;
  paid_on: string;
  amount: string;
  amount_usd: string | null;
  method: Named | null;
  account: string | null;
  transfer_ref: string | null;
  note: string | null;
  by: Who | null;
}
export interface ExpenseFile extends Omit<ExpenseRow, "files"> {
  notes: string | null;
  allocation_basis: string | null;
  allocations: { id: string; platform: Named | null; entity: Named | null; amount: string }[];
  payments: ExpensePayment[];
  created_by: Who | null;
  created_at: string;
  submitted_by: Who | null;
  submitted_at: string | null;
  approved_by: Who | null;
  approved_at: string | null;
  template_id: string | null;
  source_id: string | null;
  fees: { id: string; ref: string; fee_date: string; total: string; currency: string }[];
  renewals: { id: string; ref: string; asset_id: string; due_date: string }[];
  files: CcFile[];
  history: HistoryEntry[];
  may: Record<
    "edit" | "submit" | "approve" | "reject" | "cancel" | "to_draft" | "pay" | "upload",
    boolean
  >;
  separation: boolean;
}
export interface ExpenseTotals {
  currency: "USD";
  due_usd: string;
  paid_usd: string;
  remaining_usd: string;
  without_rate: number;
  not_yet_approved: number;
}
export interface ExpenseTemplate {
  id: string;
  ref: string;
  description: string;
  category: Named | null;
  beneficiary: string | null;
  provider_id: string | null;
  platform: Named | null;
  entity: Named | null;
  department: Named | null;
  currency: string;
  amount: string;
  tax: string;
  every: "month" | "quarter" | "year";
  next_date: string;
  end_date: string | null;
  due_days: number | null;
  active: boolean;
}
export interface SummaryGroup {
  key: string;
  label: Named | string | null;
  count: number;
  due_usd: string;
  paid_usd: string;
  remaining_usd: string;
  without_rate: number;
}

// --- providers and fees ------------------------------------------------------------------------ //
export interface ProviderRow {
  id: string;
  ref: string;
  name: string;
  services: string | null;
  category: Named | null;
  account_ref: string | null;
  platform: Named | null;
  entity: Named | null;
  contact_name: string | null;
  contact_email: string | null;
  contact_phone: string | null;
  admin_url: string | null;
  revenue_kinds: string[];
  notes: string | null;
  active: boolean;
  created_at: string;
  fees?: number;
}
export interface ProviderRate {
  id: string;
  service: string;
  basis: string;
  currency: string;
  price: string;
  percent: string | null;
  effective_from: string;
  effective_to: string | null;
  note: string | null;
}
export interface ProviderFile extends ProviderRow {
  rates: ProviderRate[];
  files: CcFile[];
}
export type FeeKind = "fee" | "refund" | "adjustment" | "reversal";
export interface FeeRow extends MoneyFields {
  id: string;
  ref: string;
  provider: { id: string; name: string | null };
  service: string | null;
  kind: FeeKind;
  basis: string | null;
  platform: Named | null;
  entity: Named | null;
  cost_usd: string | null;
  fee_date: string;
  invoice_date: string | null;
  due_date: string | null;
  paid_date: string | null;
  payment_status: "unpaid" | "paid" | "deducted";
  operation_ref: string | null;
  gross_amount: string | null;
  net_amount: string | null;
  borne_by: "platform" | "investor" | "owner" | "shared";
  payment_id: string | null;
  investor: Who | null;
  property: { id: string; title: string | null } | null;
  source: string;
  source_ref: string | null;
  estimated: boolean;
  period_start: string | null;
  period_end: string | null;
  expense: { id: string; ref: string | null } | null;
  void_reason: string | null;
  notes: string | null;
  files: number;
}
export interface FeeFile extends Omit<FeeRow, "files"> {
  files: CcFile[];
  history: HistoryEntry[];
  may: { edit: boolean; void: boolean; upload: boolean };
}
export interface ImportResult {
  committed: boolean;
  summary: Record<string, number>;
  rows: {
    row: number;
    result: string;
    error?: string;
    ref?: string;
    provider?: string | null;
    reference?: string | null;
    amount?: string | null;
  }[];
}
export interface CostReport {
  currency: "USD";
  providers: {
    provider: { id: string; name: string | null };
    services: { service: string | null; cost_usd: string; fees: number }[];
    cost_usd: string;
    fees: number;
    without_rate: number;
    estimated: number;
    revenue_kinds: string[];
    revenue_usd: string;
    margin_usd: string;
  }[];
  note: string;
}

// --- assets and renewals ------------------------------------------------------------------------ //
export interface RenewalShort {
  id: string;
  ref: string;
  due_date: string;
  amount: string;
  currency: string;
  assignee: Who | null;
}
export type AssetShown = "active" | "due" | "overdue" | "suspended" | "cancelled";
export interface AssetRow {
  id: string;
  ref: string;
  name: string;
  description: string | null;
  category: Named | null;
  provider: { id: string; name: string | null } | null;
  platforms: Named[];
  criticality: "critical" | "high" | "medium" | "low";
  entity: Named | null;
  owner: Who | null;
  administrators: string | null;
  provider_contact: string | null;
  admin_url: string | null;
  subscription_no: string | null;
  start_date: string | null;
  end_date: string | null;
  renewal_date: string | null;
  billing_cycle: string;
  currency: string;
  cost: string;
  auto_renew: boolean;
  status: "active" | "suspended" | "cancelled";
  shown_status: AssetShown;
  days_left: number | null;
  secret_vault: string | null;
  secret_holders: string | null;
  secret_ref_set: boolean;
  backup_owner: string | null;
  backup_location: string | null;
  backup_frequency: string | null;
  last_restore_test: string | null;
  last_restore_result: string | null;
  alert_days: number[] | null;
  alert_days_used: number[];
  notes: string | null;
  next_renewal: RenewalShort | null;
  files: number;
  may_reveal: boolean;
}
export interface Renewal extends RenewalShort {
  status: "upcoming" | "done" | "cancelled";
  done_at: string | null;
  done_by: Who | null;
  new_end_date: string | null;
  cancel_reason: string | null;
  expense: { id: string; ref: string | null } | null;
  note: string | null;
}
export interface AssetFile extends Omit<AssetRow, "files"> {
  renewals: Renewal[];
  files: CcFile[];
  rights: { id: string; ref: string; title: string; right_type: string; status: string }[] | null;
  history: HistoryEntry[];
  may: { edit: boolean; record_expense: boolean };
}
export interface UpcomingRenewal {
  id: string;
  ref: string;
  asset: { id: string; ref: string; name: string; criticality: string; auto_renew: boolean };
  due_date: string;
  days_left: number;
  overdue: boolean;
  amount: string;
  currency: string;
  assignee: Who | null;
}
export interface Commitments {
  currency: "USD";
  monthly_usd: string;
  yearly_usd: string;
  by_category: {
    category: Named | null;
    yearly_usd: string;
    monthly_usd: string;
    assets: number;
  }[];
  without_rate: string[];
  not_periodic: {
    ref: string;
    name: string;
    billing_cycle: string;
    cost: string;
    currency: string;
  }[];
}

// --- rights ----------------------------------------------------------------------------------- //
export type DocState = "approved" | "pending" | "rejected" | "expired" | "missing";
export interface Completeness {
  needed: { doc_type: string; state: DocState }[];
  done: number;
  of: number;
  complete: boolean;
  right_expired: boolean;
  expired_documents: { file: string; doc_type: string; expires_on: string }[];
  waiting_review: number;
}
export type RightType = "ownership" | "licence" | "subscription" | "account_admin";
export type YesNo = "yes" | "no" | "limited" | "unknown";
export interface RightRow {
  id: string;
  ref: string;
  title: string;
  description: string | null;
  holder: string | null;
  contracting_party: string | null;
  delegate: string | null;
  document_no: string | null;
  document_version: string | null;
  scope: string | null;
  term: string | null;
  repository: string | null;
  code_version: string | null;
  backup_location: string | null;
  backup_custodian: string | null;
  handover_ref: string | null;
  restrictions: string | null;
  obligations: string | null;
  third_party: string | null;
  notes: string | null;
  subject_type: string;
  right_type: RightType;
  asset: { id: string; ref: string; name: string } | null;
  provider: { id: string; name: string | null } | null;
  platform: Named | null;
  document_date: string | null;
  starts_on: string | null;
  expires_on: string | null;
  renews_on: string | null;
  status: "draft" | "active" | "expired" | "ended";
  shown_status: string;
  may_modify: YesNo;
  may_operate: YesNo;
  may_transfer: YesNo;
  review_status: "not_sent" | "pending" | "verified" | "issues";
  reviewer: Who | null;
  review_note: string | null;
  reviewed_at: string | null;
  responsible: Who | null;
  completeness: Completeness;
  files: number;
}
export interface RightFile extends Omit<RightRow, "files"> {
  files: CcFile[];
  asset_files: CcFile[];
  history: HistoryEntry[];
  may: { edit: boolean; review: boolean; package: boolean };
}
export interface RightsOverview {
  rights: number;
  complete: number;
  missing_documents: number;
  waiting_document_review: number;
  waiting_rights_review: number;
  expired: number;
  expiring_soon: number;
  window_days: number;
}

// --- the operating result ------------------------------------------------------------------- //
export interface Incomplete {
  id: string;
  ref: string;
  currency: string;
  total: string;
  status?: string;
}
export interface OperatingResult {
  basis: "accrual" | "cash";
  start: string;
  end: string;
  currency: "USD";
  platform: Named | null;
  revenue_included: boolean;
  revenue: { usd: string; by_kind: { kind: string; usd: string }[] };
  promotions_usd: string;
  expenses: {
    usd: string;
    by_category: {
      category: { name: string; name_ar: string | null };
      usd: string;
      records: number;
    }[];
  };
  fees: { usd: string; by_provider: { provider: string; usd: string; records: number }[] };
  result_usd: string;
  incomplete: Record<
    | "expenses_without_rate"
    | "expenses_waiting_approval"
    | "fees_without_rate"
    | "fees_estimated",
    Incomplete[]
  >;
  definition: string;
}

export type Query = Record<string, string | undefined>;

export function qs(q: Query = {}): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) if (v !== undefined && v !== "") p.set(k, v);
  const s = p.toString();
  return s ? `?${s}` : "";
}

const id = encodeURIComponent;
type Body = Record<string, unknown>;
const get = <T>(path: string) => apiRequest<T>(`${R}${path}`);
const post = <T>(path: string, body: Body = {}) =>
  apiRequest<T>(`${R}${path}`, { method: "POST", body });
const patch = <T>(path: string, body: Body) =>
  apiRequest<T>(`${R}${path}`, { method: "PATCH", body });

function form(file: File, fields: Record<string, string | undefined | null>): FormData {
  const f = new FormData();
  f.append("file", file);
  for (const [k, v] of Object.entries(fields)) if (v) f.append(k, v);
  return f;
}

/** A POST answered with a file (the rights package). One-shot refresh on 401. */
async function postBlob(path: string, body: Body, retried = false): Promise<Blob> {
  const token = getAccessToken();
  const resp = await fetch(apiUrl(path), {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    credentials: "include",
    body: JSON.stringify(body),
  });
  if (resp.status === 401 && !retried && (await refreshAccessToken())) {
    return postBlob(path, body, true);
  }
  if (!resp.ok) {
    const err = (await resp.json().catch(() => null))?.error;
    throw new ApiError(
      err?.code ?? "DOWNLOAD_FAILED",
      err?.message ?? `Download failed (${resp.status})`,
      resp.status,
      err?.details,
    );
  }
  return resp.blob();
}

export const recordsApi = {
  setup: () => get<RecordsSetup>("/setup"),
  addListEntry: (body: Body) => post<ListEntry>("/lists", body),
  updateListEntry: (entry: string, body: Body) =>
    patch<ListEntry>(`/lists/${id(entry)}`, body),
  updateSettings: (body: Body) => patch<RecordsSetup["settings"]>("/settings", body),
  rates: () => get<FxRate[]>("/fx"),
  addRate: (body: Body) => post<FxRate>("/fx", body),

  providers: () => get<ProviderRow[]>("/providers"),
  provider: (p: string) => get<ProviderFile>(`/providers/${id(p)}`),
  addProvider: (body: Body) => post<ProviderFile>("/providers", body),
  updateProvider: (p: string, body: Body) => patch<ProviderFile>(`/providers/${id(p)}`, body),
  addProviderRate: (p: string, body: Body) =>
    post<ProviderFile>(`/providers/${id(p)}/rates`, body),

  files: (section: Section, record: string) =>
    get<CcFile[]>(`/files/${section}/${id(record)}`),
  upload: (
    section: Section,
    record: string,
    file: File,
    fields: Record<string, string | undefined | null>,
  ) =>
    apiRequest<CcFile>(`${R}/files/${section}/${id(record)}`, {
      method: "POST",
      body: form(file, fields),
    }),
  preview: (f: string) => fetchBlob(`${R}/file/${id(f)}/preview`),
  download: (f: string) => fetchBlob(`${R}/file/${id(f)}/download`),
  reviewFile: (f: string, body: Body) => post<CcFile>(`/file/${id(f)}/review`, body),

  expenses: (q: Query) =>
    get<{ total: number; rows: ExpenseRow[]; totals: ExpenseTotals }>(`/expenses${qs(q)}`),
  expense: (e: string) => get<ExpenseFile>(`/expenses/${id(e)}`),
  addExpense: (body: Body) => post<ExpenseFile>("/expenses", body),
  updateExpense: (e: string, body: Body) => patch<ExpenseFile>(`/expenses/${id(e)}`, body),
  expenseStep: (e: string, step: string, body: Body = {}) =>
    post<ExpenseFile>(`/expenses/${id(e)}/${step}`, body),
  expenseSummary: (q: Query) =>
    get<{ by: string; groups: SummaryGroup[]; totals: ExpenseTotals }>(
      `/expenses/summary${qs(q)}`,
    ),
  templates: () => get<ExpenseTemplate[]>("/expenses/templates"),
  saveTemplate: (t: string | null, body: Body) =>
    t
      ? patch<ExpenseTemplate>(`/expenses/templates/${id(t)}`, body)
      : post<ExpenseTemplate>("/expenses/templates", body),

  fees: (q: Query) =>
    get<{
      total: number;
      rows: FeeRow[];
      totals: { currency: "USD"; cost_usd: string; without_rate: number; estimated: number };
    }>(`/fees${qs(q)}`),
  fee: (f: string) => get<FeeFile>(`/fees/${id(f)}`),
  addFee: (body: Body) => post<FeeFile>("/fees", body),
  updateFee: (f: string, body: Body) => patch<FeeFile>(`/fees/${id(f)}`, body),
  voidFee: (f: string, reason: string) => post<FeeFile>(`/fees/${id(f)}/void`, { reason }),
  importFees(file: File, commit: boolean) {
    const f = new FormData();
    f.append("file", file);
    f.append("commit", commit ? "true" : "false");
    return apiRequest<ImportResult>(`${R}/fees/import`, { method: "POST", body: f });
  },
  feeTemplate: () => fetchBlob(`${R}/fees/template.csv`),
  stripeFees: (since: string) => post<Record<string, number>>("/fees/stripe", { since }),
  estimate: (provider: "nowpayments" | "sumsub", body: Body) =>
    post<Record<string, unknown>>(`/fees/estimate/${provider}`, body),
  postFees: (fee_ids: string[], description?: string) =>
    post<ExpenseFile>("/fees/post", { fee_ids, description }),
  costs: (q: Query) => get<CostReport>(`/fees/costs${qs(q)}`),

  assets: (q: Query) => get<{ total: number; rows: AssetRow[] }>(`/assets${qs(q)}`),
  asset: (a: string) => get<AssetFile>(`/assets/${id(a)}`),
  addAsset: (body: Body) => post<AssetFile>("/assets", body),
  updateAsset: (a: string, body: Body) => patch<AssetFile>(`/assets/${id(a)}`, body),
  revealSecret: (a: string) =>
    post<{ secret_vault: string | null; secret_ref: string | null; secret_holders: string | null }>(
      `/assets/${id(a)}/secret`,
    ),
  prefill: () => post<{ added: number; refs: string[] }>("/assets/prefill"),
  renewals: (q: Query) =>
    get<{ within_days: number; overdue: number; rows: UpcomingRenewal[] }>(
      `/assets/renewals${qs(q)}`,
    ),
  commitments: () => get<Commitments>("/assets/commitments"),
  updateRenewal: (r: string, body: Body) => patch<AssetFile>(`/renewals/${id(r)}`, body),
  renewalDone: (r: string, body: Body) => post<AssetFile>(`/renewals/${id(r)}/done`, body),
  renewalCancel: (r: string, body: Body) => post<AssetFile>(`/renewals/${id(r)}/cancel`, body),

  rights: (q: Query) => get<{ total: number; rows: RightRow[] }>(`/rights${qs(q)}`),
  rightsOverview: () => get<RightsOverview>("/rights/overview"),
  right: (r: string) => get<RightFile>(`/rights/${id(r)}`),
  addRight: (body: Body) => post<RightFile>("/rights", body),
  updateRight: (r: string, body: Body) => patch<RightFile>(`/rights/${id(r)}`, body),
  sendForReview: (r: string, body: Body) =>
    post<RightFile>(`/rights/${id(r)}/send-for-review`, body),
  recordReview: (r: string, body: Body) => post<RightFile>(`/rights/${id(r)}/review`, body),
  rightsPackage: (file_ids: string[], purpose: string) =>
    postBlob(`${R}/rights/package`, { file_ids, purpose }),

  result: (q: Query) => get<OperatingResult>(`/result${qs(q)}`),

  /** A records list as CSV, for the Control Center's download helper. */
  csvPath: (path: string, q: Query = {}) => `${R}${path}${qs(q)}`,
};
