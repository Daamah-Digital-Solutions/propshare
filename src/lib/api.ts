// Capimax API client (Phase 1 cutover).
//
// Talks to the Python (FastAPI) backend. Security model (owner-mandated):
//   - the ACCESS token lives in MEMORY only (this module) — never localStorage;
//   - the REFRESH token is an httpOnly cookie set by the backend (credentials:
//     "include" sends it). On a 401 we transparently call /auth/refresh once.
// Supabase is gone — this is the only backend the SPA talks to.
import { currentLanguage } from "@/lib/i18n/language";
import type { PaymentOptions } from "@/lib/paymentMethods";

export type { PaymentOptions };

const API_BASE =(import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000").replace(/\/$/, "");

let accessToken: string | null = null;

export const setAccessToken = (token: string | null) => {
  accessToken = token;
};
export const getAccessToken = () => accessToken;

export class ApiError extends Error {
  code: string;
  status: number;
  details: unknown;
  constructor(code: string, message: string, status: number, details?: unknown) {
    super(message);
    this.code = code;
    this.status = status;
    this.details = details;
  }
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  /** Attach the bearer access token (default true). */
  auth?: boolean;
  /** Extra request headers (e.g. Idempotency-Key on money mutations). */
  headers?: Record<string, string>;
  /** internal: prevent infinite refresh recursion */
  _retried?: boolean;
}

async function parse(resp: Response): Promise<unknown> {
  if (resp.status === 204) return null;
  const text = await resp.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

export async function refreshAccessToken(): Promise<boolean> {
  try {
    const resp = await fetch(`${API_BASE}/api/v1/auth/refresh`, {
      method: "POST",
      credentials: "include",
    });
    if (!resp.ok) return false;
    const data = (await parse(resp)) as { access_token?: string } | null;
    if (data?.access_token) {
      setAccessToken(data.access_token);
      return true;
    }
    return false;
  } catch {
    return false;
  }
}

export async function apiRequest<T = unknown>(path: string, opts: RequestOptions = {}): Promise<T> {
  const { method = "GET", body, auth = true, _retried = false } = opts;
  const headers: Record<string, string> = { ...(opts.headers ?? {}) };
  // FormData (file uploads) must NOT set Content-Type — the browser adds the multipart
  // boundary — and must not be JSON-stringified.
  const isForm = typeof FormData !== "undefined" && body instanceof FormData;
  if (body !== undefined && !isForm) headers["Content-Type"] = "application/json";
  if (auth && accessToken) headers["Authorization"] = `Bearer ${accessToken}`;

  const resp = await fetch(`${API_BASE}${path}`, {
    method,
    headers,
    credentials: "include",
    body: body !== undefined ? (isForm ? (body as FormData) : JSON.stringify(body)) : undefined,
  });

  // Transparent one-shot refresh on an expired/again-unauthenticated access token.
  if (resp.status === 401 && auth && !_retried && path !== "/api/v1/auth/refresh") {
    const ok = await refreshAccessToken();
    if (ok) return apiRequest<T>(path, { ...opts, _retried: true });
  }

  const data = await parse(resp);
  if (!resp.ok) {
    const env = (data as { error?: { code?: string; message?: string; details?: unknown } })?.error;
    throw new ApiError(
      env?.code ?? "HTTP_ERROR",
      env?.message ?? `Request failed (${resp.status})`,
      resp.status,
      env?.details,
    );
  }
  return data as T;
}

/** Absolute URL for a backend-relative path (e.g. a public file/download link). */
export const apiUrl = (path: string): string => `${API_BASE}${path}`;

/** Stored media URLs are backend-relative (`/api/v1/files/...`); absolute/data URLs pass through. */
export const assetUrl = (url: string): string =>
  url.startsWith("/api/") ? `${API_BASE}${url}` : url;

/** Generated documents and a listing's text come in the language the person has the site in. */
const withSiteLang = (path: string): string => {
  const lang = currentLanguage();
  if (lang === "en") return path;
  return `${path}${path.includes("?") ? "&" : "?"}lang=${lang}`;
};

/** Authenticated binary fetch (e.g. a generated PDF certificate). One-shot refresh on 401. */
export async function fetchBlob(path: string, _retried = false): Promise<Blob> {
  const headers: Record<string, string> = {};
  if (accessToken) headers["Authorization"] = `Bearer ${accessToken}`;
  const resp = await fetch(`${API_BASE}${withSiteLang(path)}`, { headers, credentials: "include" });
  if (resp.status === 401 && !_retried) {
    const ok = await refreshAccessToken();
    if (ok) return fetchBlob(path, true);
  }
  if (!resp.ok) {
    // surface the server's own message (e.g. "choose a shorter period") when it sent one
    const body = await resp.json().catch(() => null);
    const err = body?.error;
    throw new ApiError(
      err?.code ?? "DOWNLOAD_FAILED",
      err?.message ?? `Download failed (${resp.status})`,
      resp.status,
      err?.details,
    );
  }
  return resp.blob();
}

// ---- Types mirrored from the backend (app/schemas/auth.py) ----
export interface WalletSummary {
  balance: string;
  pending_balance: string;
  total_invested: string;
  total_returns: string;
}
export interface MeResponse {
  id: string;
  email: string;
  full_name: string | null;
  phone: string | null;
  email_verified: boolean;
  roles: string[];
  /** Roles with a pending admin approval request (Task 12 — drives preview access). */
  pending_roles: string[];
  active_role: string | null;
  kyc_status: string;
  wallet: WalletSummary;
  /** ISO alpha-2, or null when not given. */
  country_of_residence?: string | null;
  /** True while the account has no country and was never asked: the site asks once. */
  residence_prompt?: boolean;
  /** Holds a Control Center role (a staff role or the platform admin). */
  staff?: boolean;
}
interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
}

/** /auth/login and /auth/oauth: tokens, or — with two-factor on — a 5-minute challenge that
 * must be exchanged at /auth/login/mfa together with a code. No token exists before that. */
interface LoginResponse {
  access_token: string | null;
  token_type: string;
  expires_in: number | null;
  mfa_required: boolean;
  mfa_token: string | null;
}

export type LoginResult =
  | { status: "signed_in"; me: MeResponse }
  | { status: "mfa_required"; mfaToken: string };

async function finishLogin(res: LoginResponse): Promise<LoginResult> {
  if (res.mfa_required && res.mfa_token) {
    return { status: "mfa_required", mfaToken: res.mfa_token };
  }
  setAccessToken(res.access_token);
  return { status: "signed_in", me: await authApi.me() };
}

// ---- Two-factor authentication (authenticator app + recovery codes) ----
export interface MfaStatus {
  /** false for accounts created with Google: turning 2FA off then needs the code only */
  has_password: boolean;
  enabled: boolean;
  enabled_at: string | null;
  recovery_codes_remaining: number;
  /** false while the platform cannot store secrets securely — enrolment is refused */
  available: boolean;
}

export interface MfaSetup {
  /** for "can't scan? type this key" */
  secret: string;
  otpauth_uri: string;
  qr_svg_data_uri: string;
  expires_in: number;
}

export const mfaApi = {
  status(): Promise<MfaStatus> {
    return apiRequest<MfaStatus>("/api/v1/auth/mfa");
  },
  setup(): Promise<MfaSetup> {
    return apiRequest<MfaSetup>("/api/v1/auth/mfa/setup", { method: "POST" });
  },
  /** Turns 2FA on. The recovery codes are returned ONCE and never again. */
  enable(code: string): Promise<{ recovery_codes: string[] }> {
    return apiRequest("/api/v1/auth/mfa/enable", { method: "POST", body: { code } });
  },
  disable(input: { password: string | null; code: string }): Promise<void> {
    return apiRequest("/api/v1/auth/mfa/disable", { method: "POST", body: input });
  },
  regenerateRecoveryCodes(code: string): Promise<{ recovery_codes: string[] }> {
    return apiRequest("/api/v1/auth/mfa/recovery-codes", { method: "POST", body: { code } });
  },
};

// ---- Auth endpoints ----
export const authApi = {
  async register(input: {
    email: string;
    password: string;
    full_name?: string;
    phone?: string;
    referral_code?: string;
    country_of_residence?: string;
  }): Promise<MeResponse> {
    const tok = await apiRequest<TokenResponse>("/api/v1/auth/register", {
      method: "POST",
      body: input,
      auth: false,
    });
    setAccessToken(tok.access_token);
    return authApi.me();
  },

  /** The country-of-residence answer: an ISO code, or null to put the question aside. */
  setResidence(country: string | null): Promise<MeResponse> {
    return apiRequest<MeResponse>("/api/v1/auth/me/residence", {
      method: "POST",
      body: { country },
    });
  },

  async login(email: string, password: string): Promise<LoginResult> {
    const res = await apiRequest<LoginResponse>("/api/v1/auth/login", {
      method: "POST",
      body: { email, password },
      auth: false,
    });
    return finishLogin(res);
  },

  /** `referral_code`: the broker code of the share link that brought the visitor (it only
   * counts if this creates a new account — same rule as a password sign-up). */
  async oauthLogin(
    provider: string,
    code: string,
    redirect_uri: string,
    referral_code?: string | null,
  ): Promise<LoginResult> {
    const res = await apiRequest<LoginResponse>(`/api/v1/auth/oauth/${provider}`, {
      method: "POST",
      body: referral_code ? { code, redirect_uri, referral_code } : { code, redirect_uri },
      auth: false,
    });
    return finishLogin(res);
  },

  /** Second sign-in step: the challenge + a 6-digit code or a recovery code. */
  async completeMfa(mfaToken: string, code: string): Promise<MeResponse> {
    const res = await apiRequest<LoginResponse>("/api/v1/auth/login/mfa", {
      method: "POST",
      body: { mfa_token: mfaToken, code },
      auth: false,
    });
    setAccessToken(res.access_token);
    return authApi.me();
  },

  async logout(): Promise<void> {
    try {
      await apiRequest("/api/v1/auth/logout", { method: "POST" });
    } finally {
      setAccessToken(null);
    }
  },

  me(): Promise<MeResponse> {
    return apiRequest<MeResponse>("/api/v1/auth/me");
  },

  switchRole(role: string): Promise<MeResponse> {
    return apiRequest<MeResponse>("/api/v1/auth/switch-role", { method: "POST", body: { role } });
  },

  requestRole(role: string): Promise<{ status: string; role: string }> {
    return apiRequest("/api/v1/auth/roles/request", { method: "POST", body: { role } });
  },

  /** Submit a Broker / Liquidity-Provider join application: form fields + documents (each file
   *  is tagged with its role — e.g. "Government ID" — via its multipart filename). */
  applyForRole(
    role: string,
    fields: Record<string, string>,
    documents: { label: string; file: File }[],
  ): Promise<{ status: string; role: string; request_id: string }> {
    const fd = new FormData();
    fd.append("role", role);
    fd.append("fields", JSON.stringify(fields));
    for (const { label, file } of documents) {
      fd.append("files", file, `${label} - ${file.name}`);
    }
    return apiRequest("/api/v1/auth/roles/apply", { method: "POST", body: fd });
  },

  /** The caller's own pending application for a role (fields + document names), to pre-fill the
   *  "Edit & resubmit" form. Rejects with a NOT_FOUND ApiError when there's no pending request. */
  getRoleApplication(
    role: string,
  ): Promise<{
    role: string;
    status: string;
    fields: Record<string, string>;
    documents: { label: string; filename: string }[];
  }> {
    return apiRequest(`/api/v1/auth/roles/application/${role}`);
  },

  forgotPassword(email: string): Promise<void> {
    return apiRequest("/api/v1/auth/password/forgot", {
      method: "POST",
      body: { email },
      auth: false,
    }).then(() => undefined);
  },

  resetPassword(token: string, new_password: string): Promise<void> {
    return apiRequest("/api/v1/auth/password/reset", {
      method: "POST",
      body: { token, new_password },
      auth: false,
    }).then(() => undefined);
  },

  changePassword(current_password: string, new_password: string): Promise<void> {
    return apiRequest("/api/v1/auth/password/change", {
      method: "POST",
      body: { current_password, new_password },
    }).then(() => undefined);
  },

  /** Confirm the signed-in account's address with the link it was sent (the link works from
   *  inside the account only). */
  verifyEmail(token: string): Promise<void> {
    return apiRequest("/api/v1/auth/verify-email", {
      method: "POST",
      body: { token },
    }).then(() => undefined);
  },

  /** A fresh link to confirm the signed-in member's own address (the one sent at sign-up expires). */
  resendVerification(): Promise<void> {
    return apiRequest("/api/v1/auth/resend-verification", { method: "POST" }).then(() => undefined);
  },

  /** The change of sign-in email in progress, if any (addresses come masked). */
  emailChangeStatus(): Promise<{ pending: EmailChange | null }> {
    return apiRequest("/api/v1/auth/email-change");
  },

  /** Start changing the sign-in email: the approval link goes to the CURRENT address. */
  startEmailChange(new_email: string): Promise<EmailChange> {
    return apiRequest("/api/v1/auth/email-change", { method: "POST", body: { new_email } });
  },

  cancelEmailChange(): Promise<void> {
    return apiRequest("/api/v1/auth/email-change/cancel", { method: "POST", body: {} }).then(
      () => undefined,
    );
  },

  /** What a link from the emails is about, changing nothing (opening a link never acts:
   * mail scanners open links on their own). */
  inspectEmailChangeLink(token: string): Promise<EmailChangeLink> {
    return apiRequest("/api/v1/auth/email-change/inspect", {
      method: "POST",
      body: { token },
      auth: false,
    });
  },

  /** The button on either link's page: approval (then a link goes to the new address) or
   * confirmation (the change is made). No sign-in needed: the link is the proof. */
  followEmailChangeLink(token: string): Promise<EmailChange> {
    return apiRequest("/api/v1/auth/email-change/confirm", {
      method: "POST",
      body: { token },
      auth: false,
    });
  },

  /** "This wasn't me": the change stops; from the current address every device is signed out. */
  rejectEmailChangeLink(token: string): Promise<{ status: "cancelled"; signed_out: boolean }> {
    return apiRequest("/api/v1/auth/email-change/reject", {
      method: "POST",
      body: { token },
      auth: false,
    });
  },
};

export interface EmailChange {
  status: "awaiting_approval" | "awaiting_confirmation" | "completed";
  new_email: string;
  sent_to: string | null;
  expires_at: string | null;
}

/** A link from the email-change emails: "approve" came to the current address, "confirm"
 * to the new one. ``new_email`` is in full, ``account_email`` masked. */
export interface EmailChangeLink {
  step: "approve" | "confirm";
  new_email: string;
  account_email: string;
  expires_at: string;
}

// ---- Profile endpoints ----
export interface ProfileResponse {
  id: string;
  email: string | null;
  full_name: string | null;
  phone: string | null;
  avatar_url: string | null;
}
export const profileApi = {
  get(): Promise<ProfileResponse> {
    return apiRequest<ProfileResponse>("/api/v1/profiles/me");
  },
  update(input: { full_name?: string; phone?: string }): Promise<ProfileResponse> {
    return apiRequest<ProfileResponse>("/api/v1/profiles/me", { method: "PATCH", body: input });
  },
};

// ---- KYC endpoints (Phase 2) ----
export interface KycStatusResponse {
  status: "pending" | "submitted" | "verified" | "rejected";
  manual_review_required: boolean;
  provider: string | null;
  submitted_at: string | null;
  verified_at: string | null;
  rejection_reason: string | null;
}
export interface KycStartResponse {
  sdk_token: string;
  applicant_id: string | null;
  provider: string;
}
export const kycApi = {
  getMine(): Promise<KycStatusResponse> {
    return apiRequest<KycStatusResponse>("/api/v1/kyc/me");
  },
  start(): Promise<KycStartResponse> {
    return apiRequest<KycStartResponse>("/api/v1/kyc/me/start", { method: "POST" });
  },
};

// ---- Property catalog (Phase 3) ----
export interface PropertySummary {
  id: string;
  slug: string | null;
  title: string;
  subtitle: string | null;
  location: string;
  country: string | null;
  city: string | null;
  model: string;
  property_type: string;
  status: string;
  image: string | null;
  total_value: number;
  minimum_investment: number;
  /** the CURRENT price of a unit (its history: propertyApi.prices) */
  unit_price: number;
  /** how an under-construction listing is bought (ready listings are paid in full) */
  offplan_payment?: OffplanPayment;
  /** the price the listing was launched at, once its unit price has changed (else null) */
  launch_price?: number | null;
  target_yield: number | null;
  expected_yield: number | null;
  capital_appreciation: number | null;
  total_return: number | null;
  funded_amount: number;
  funding_progress: number;
  /** What the listing shows as funded (%): the admin's figure or the platform's count, the larger. */
  funded_pct?: number;
  total_units: number;
  available_units: number;
  investors_count: number;
  developer_name: string | null;
  /** URL key of the developer's public profile (/developers/:slug); null when unnamed. */
  developer_slug?: string | null;
}

/** installments = the plan; full = paid at once (a project sold in phases); both = either */
export type OffplanPayment = "installments" | "full" | "both";

/** One point of a listing's unit price over time. */
export interface PricePoint {
  at: string;
  price: string;
  /** the move this change made (0 for the launch price) */
  change_pct: string;
  /** a sales phase or stage this price opened, when it named one */
  label: string | null;
  note: string | null;
}
/** A listing's unit price over time: the launch price, then every change recorded since. */
export interface PriceHistory {
  property_id: string;
  current_price: string;
  launch_price: string;
  /** the current price against the launch price */
  change_pct: string;
  /** when the price last changed (null = never since launch) */
  updated_at: string | null;
  phase: string | null;
  points: PricePoint[];
}

export interface PropertyMilestone {
  id: string;
  property_id: string;
  title: string;
  description: string | null;
  status: "planned" | "in_progress" | "completed";
  progress_pct: number | null;
  value_index: number | null; // NAV step (100 = entry); null for non-construction milestones
  target_date: string | null;
  completed_at: string | null;
  sort_index: number;
}

export interface PropertyDetail extends PropertySummary {
  description: string | null;
  images: string[];
  expected_completion: string | null;
  spv_name: string | null;
  spv_registration: string | null;
  legal_structure: string | null;
  fees: Record<string, unknown> | null;
  content: Record<string, unknown>;
  owner_id: string | null;
  created_at: string;
  updated_at: string;
  // Phase 15b — real milestones + the construction % computed from them.
  milestones: PropertyMilestone[];
  construction_progress: number;
  // Owner submission review trail (owner views): when it was submitted, the last decision
  // (approved | changes_requested | declined | closed) and the reviewer's message.
  submitted_at?: string | null;
  review_note?: string | null;
  review_outcome?: string | null;
  reviewed_at?: string | null;
}

export interface PropertyListResponse {
  items: PropertySummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface PropertyFilterParams {
  model?: string;
  property_type?: string;
  country?: string;
  city?: string;
  status?: string;
  min_yield?: number;
  min_price?: number;
  max_price?: number;
  search?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

export interface PropertyCreatePayload {
  title: string;
  property_type: string;
  location: string;
  description?: string;
  total_value: number;
  unit_price: number;
  total_units?: number;
  minimum_investment?: number;
  target_yield?: number | null;
  expected_completion?: string | null;
  spv_name?: string | null;
  spv_registration?: string | null;
  legal_structure?: string | null;
  model?: string;
  subtitle?: string | null;
  country?: string | null;
  city?: string | null;
  expected_yield?: number | null;
  capital_appreciation?: number | null;
  total_return?: number | null;
  images?: string[];
  content?: Record<string, unknown>;
}

function buildQuery(params: Record<string, unknown>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "" && v !== "all") q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** A developer's public profile: facts the admin entered on its listings + live figures
 * of every PUBLIC listing it has on the platform. Nothing here is invented. */
export interface DeveloperProfile {
  slug: string;
  name: string | null;
  logo: string | null;
  about: string | null;
  website: string | null;
  rating: number | null;
  projects_completed: number | null;
  stats: {
    listings: number;
    active: number;
    funded: number;
    total_raised: number;
    investors: number;
  };
  properties: PropertySummary[];
}

export const developerApi = {
  get(slug: string): Promise<DeveloperProfile> {
    return apiRequest<DeveloperProfile>(withSiteLang(`/api/v1/developers/${encodeURIComponent(slug)}`), {
      auth: false,
    });
  },
};

export const propertyApi = {
  list(params: PropertyFilterParams = {}): Promise<PropertyListResponse> {
    return apiRequest<PropertyListResponse>(
      withSiteLang(`/api/v1/properties${buildQuery(params as Record<string, unknown>)}`),
      { auth: false },
    );
  },
  /** Public detail. `preview` = a signed 24h token from the admin Listing Editor that lets
   * a draft render exactly as investors will see it (that property only). */
  get(idOrSlug: string, preview?: string | null): Promise<PropertyDetail> {
    const q = preview ? `?preview=${encodeURIComponent(preview)}` : "";
    return apiRequest<PropertyDetail>(withSiteLang(`/api/v1/properties/${encodeURIComponent(idOrSlug)}${q}`), {
      auth: false,
    });
  },
  /** The unit price of a published listing over time (public). */
  prices(idOrSlug: string): Promise<PriceHistory> {
    return apiRequest<PriceHistory>(withSiteLang(`/api/v1/properties/${encodeURIComponent(idOrSlug)}/prices`), {
      auth: false,
    });
  },
  create(payload: PropertyCreatePayload): Promise<PropertyDetail> {
    return apiRequest<PropertyDetail>("/api/v1/properties", { method: "POST", body: payload });
  },
  update(id: string, payload: Partial<PropertyCreatePayload>): Promise<PropertyDetail> {
    return apiRequest<PropertyDetail>(`/api/v1/properties/${id}`, { method: "PATCH", body: payload });
  },
  submit(id: string): Promise<PropertyDetail> {
    return apiRequest<PropertyDetail>(`/api/v1/properties/${id}/submit`, { method: "POST" });
  },
  /** Upload a property image (multipart); returns the updated image URL list. */
  uploadImage(id: string, file: File): Promise<{ images: string[] }> {
    const fd = new FormData();
    fd.append("file", file);
    return apiRequest<{ images: string[] }>(`/api/v1/properties/${id}/images`, {
      method: "POST",
      body: fd,
    });
  },
  listOwner(): Promise<PropertyDetail[]> {
    return apiRequest<PropertyDetail[]>("/api/v1/owner/properties");
  },
  adminList(status = "under_review"): Promise<PropertySummary[]> {
    return apiRequest<PropertySummary[]>(`/api/v1/admin/properties${buildQuery({ status })}`);
  },
  adminApprove(id: string): Promise<PropertyDetail> {
    return apiRequest<PropertyDetail>(`/api/v1/admin/properties/${id}/approve`, { method: "POST" });
  },
  adminReject(id: string, reason?: string): Promise<PropertyDetail> {
    return apiRequest<PropertyDetail>(`/api/v1/admin/properties/${id}/reject`, {
      method: "POST",
      body: { reason },
    });
  },
  adminClose(id: string, reason?: string): Promise<PropertyDetail> {
    return apiRequest<PropertyDetail>(`/api/v1/admin/properties/${id}/close`, {
      method: "POST",
      body: { reason },
    });
  },
};

// ---- Wallet & deposits (Phase 4) ----
export interface WalletResponse {
  balance: string;
  pending_balance: string;
  total_invested: string;
  total_returns: string;
  currency: string;
}
export interface TransactionItem {
  id: string;
  type: string;
  amount: string;
  status: string;
  description: string | null;
  payment_method: string | null;
  reference_id: string | null;
  created_at: string;
}
export interface TransactionListResponse {
  items: TransactionItem[];
  total: number;
  limit: number;
  offset: number;
}
export interface DepositResponse {
  payment_id: string;
  provider: string;
  status: string;
  checkout_url: string | null;
}
export interface PaymentStatus {
  id: string;
  provider: string;
  status: string;
  amount: string;
  amount_captured: string | null;
  created_at: string;
}

export type StatementFormat = "pdf" | "xlsx";

export const walletApi = {
  getMe(): Promise<WalletResponse> {
    return apiRequest<WalletResponse>("/api/v1/wallet/me");
  },
  /** Account statement for a period (YYYY-MM-DD, both days included, UTC) as PDF or Excel. */
  downloadStatement(start: string, end: string, format: StatementFormat): Promise<Blob> {
    const q = new URLSearchParams({ start, end, format });
    return fetchBlob(`/api/v1/wallet/statement?${q.toString()}`);
  },
  /** A numbered PDF receipt for one of the member's own wallet movements. */
  receipt(transactionId: string): Promise<Blob> {
    return fetchBlob(`/api/v1/wallet/transactions/${transactionId}/receipt`);
  },
  transactions(limit = 50, offset = 0): Promise<TransactionListResponse> {
    return apiRequest<TransactionListResponse>(
      `/api/v1/wallet/transactions?limit=${limit}&offset=${offset}`,
    );
  },
  /** `pay_currency`: for crypto, the coin the member chose (cryptoApi.coins). */
  deposit(
    input: { amount: number; method: "card" | "crypto"; pay_currency?: string },
    idempotencyKey: string,
  ) {
    return apiRequest<DepositResponse>("/api/v1/wallet/deposit", {
      method: "POST",
      body: input,
      headers: { "Idempotency-Key": idempotencyKey },
    });
  },
  // Which deposit rails are live right now (card->Stripe, crypto->NOWPayments, bank).
  // Lets the UI show "Coming soon" upfront instead of after a failed attempt.
  depositMethods(): Promise<DepositMethods> {
    return apiRequest<DepositMethods>("/api/v1/wallet/deposit/methods");
  },
};

export interface DepositMethods {
  card: boolean;
  crypto: boolean;
  bank: boolean;
}

/** Cards are not issued yet (client, 2026-11-19): a member can join the waitlist. */
export type CardType = "personal" | "family" | "team" | "developer" | "owner" | "broker" | "liquidity";

export interface CardWaitlistStatus {
  joined: boolean;
  card_type: CardType | null;
  joined_at: string | null;
}

export const cardsApi = {
  waitlist(): Promise<CardWaitlistStatus> {
    return apiRequest<CardWaitlistStatus>("/api/v1/cards/waitlist");
  },
  joinWaitlist(card_type: CardType): Promise<CardWaitlistStatus> {
    return apiRequest<CardWaitlistStatus>("/api/v1/cards/waitlist", {
      method: "POST",
      body: { card_type },
    });
  },
};

export const paymentApi = {
  get(id: string): Promise<PaymentStatus> {
    return apiRequest<PaymentStatus>(`/api/v1/payments/${id}`);
  },
};

// --- Crypto payments (NOWPayments) ------------------------------------------ //
/** A coin the platform takes crypto payments in. `code` is what a payment is made for. */
export interface CryptoCoin {
  code: string;
  ticker: string;
  /** the provider's name, the network in it for a token: "Tether USD (Tron)" */
  name: string;
  network: string | null;
  stable: boolean;
  popular: boolean;
  /** paying it needs a memo / tag as well as the address */
  memo: boolean;
}

/** A crypto payment the member started that has not settled yet. */
export interface OpenCryptoPayment {
  id: string;
  purpose: string; // deposit | investment | installment
  amount: string;
  currency: string;
  coin: string | null;
  stage: string; // awaiting_transfer | confirming
  /** the page to finish it on */
  checkout_url: string | null;
  created_at: string;
  /** the property, for a purchase or a down payment */
  title: string | null;
}

/** The smallest payment one coin takes right now (it moves with the network's fees). */
export interface CryptoMinimum {
  coin: string;
  /** in `currency`; null when the provider does not say */
  minimum: string | null;
  currency: string;
}

export const cryptoApi = {
  /** The coins switched on in the platform's account, stablecoins first. */
  coins(): Promise<{ items: CryptoCoin[]; total: number }> {
    return apiRequest("/api/v1/payments/crypto/coins");
  },
  /** The smallest payment `code` takes right now. */
  minimum(code: string): Promise<CryptoMinimum> {
    return apiRequest<CryptoMinimum>(
      `/api/v1/payments/crypto/minimum?coin=${encodeURIComponent(code)}`,
    );
  },
  /** The caller's crypto payments still on their way. */
  open(): Promise<OpenCryptoPayment[]> {
    return apiRequest<OpenCryptoPayment[]>("/api/v1/payments/crypto/open");
  },
};

// --- Investments (Phase 5) ------------------------------------------------- //
// "pronova" is a branded rail that settles via Stripe card with a server-applied discount
// off the total; the SPA sends the method, the server computes the charge.
export type InvestMethod = "wallet" | "card" | "crypto" | "pronova";

export interface InvestCreateResponse {
  investment_id: string;
  property_id: string;
  status: string;
  units: number;
  amount: string;
  platform_fee: string;
  total_charged: string;
  management_fee_rate: string;
  checkout_url: string | null;
  /** the payment behind a hosted checkout (null when paid from the wallet) */
  payment_id?: string | null;
}

export interface InvestmentItem {
  id: string;
  property_id: string;
  status: string;
  units: number;
  amount: string;
  platform_fee: string;
  total_charged: string;
  confirmed_via: string | null;
  created_at: string;
  confirmed_at: string | null;
}

export interface InvestmentListResponse {
  items: InvestmentItem[];
  total: number;
}

export interface PortfolioSummary {
  /** everything bought so far (held now, or sold since) */
  invested: string;
  /** holdings at each property's current unit price; a running installment plan counts as
   * its position: all its units at that price less the principal still to pay */
  current_value: string;
  total_returns: string;
  properties: number;
  units: number;
  /** what selling units and positions brought in: current_value + sold - invested = the gain */
  sold?: string;
}

/** One line of the caller's ownership ledger: units in (> 0) or out (< 0), what it was,
 *  and, for a movement between two people, who the other one was. */
export interface UnitMovement {
  id: string;
  at: string | null;
  property_id: string;
  property_title: string | null;
  units: number;
  direction: "in" | "out";
  reason: string;
  label: string;
  counterparty: string | null;
}

export const investApi = {
  /** Buy units. The SERVER computes units/fees/charge — we only send amount + method. */
  create(
    input: {
      property_id: string;
      amount: number;
      method: InvestMethod;
      /** the unit price on screen when the buyer confirmed: a different price now is
       * answered with 409 PRICE_CHANGED instead of a purchase at an unseen price */
      expected_unit_price?: number;
      /** crypto: the coin the buyer chose to pay in (cryptoApi.coins) */
      pay_currency?: string;
    },
    idempotencyKey: string,
  ): Promise<InvestCreateResponse> {
    return apiRequest<InvestCreateResponse>("/api/v1/investments", {
      method: "POST",
      body: input,
      headers: { "Idempotency-Key": idempotencyKey },
    });
  },
  list(): Promise<InvestmentListResponse> {
    return apiRequest<InvestmentListResponse>("/api/v1/investments");
  },
  /** Server-authoritative portfolio summary (invested / value / returns / units). */
  portfolio(): Promise<PortfolioSummary> {
    return apiRequest<PortfolioSummary>("/api/v1/investments/portfolio");
  },
  /** The caller's unit movements, newest first: purchases, sales and transfers in or out. */
  /** Unit statement for a period (YYYY-MM-DD, both days included, UTC) as PDF or Excel. */
  downloadMovementsStatement(start: string, end: string, format: StatementFormat): Promise<Blob> {
    const q = new URLSearchParams({ start, end, format });
    return fetchBlob(`/api/v1/investments/movements/statement?${q.toString()}`);
  },
  movements(limit = 100): Promise<{ items: UnitMovement[]; total: number }> {
    return apiRequest(`/api/v1/investments/movements?limit=${limit}`);
  },
  /** The live, admin-configurable reinvest discount rate (server-authoritative). */
  reinvestSettings(): Promise<{ discount_pct: string }> {
    return apiRequest("/api/v1/investments/reinvest-settings");
  },
  /** The live, admin-configurable Pronova pay discount (% off the total payable). The server
   * applies it to the charge at purchase; the UI shows this real rate. */
  pronovaSettings(): Promise<{ discount_pct: string }> {
    return apiRequest("/api/v1/investments/pronova-settings");
  },
  /** The ways to pay for a property (the same on every property) and which are live now. */
  paymentOptions(): Promise<PaymentOptions> {
    return apiRequest<PaymentOptions>("/api/v1/investments/payment-options");
  },
  /** Buy units paying with a Nova Sukuk certificate: the units are held while our team
   * reviews it. */
  buyWithSukuk(
    input: { property_id: string; amount: number },
    cert: SukukCertificateInput,
    idempotencyKey: string,
  ): Promise<SukukCertificate> {
    return apiRequest<SukukCertificate>("/api/v1/investments/sukuk", {
      method: "POST",
      body: sukukForm(input, cert),
      headers: { "Idempotency-Key": idempotencyKey },
    });
  },
  /** The caller's Nova Sukuk certificates and their review. */
  mySukuk(): Promise<SukukCertificate[]> {
    return apiRequest<SukukCertificate[]>("/api/v1/investments/sukuk");
  },
  /** Reinvest returns from the wallet at the server-applied discount. SERVER computes
   * the discounted units/price — the client only sends an amount. */
  reinvest(
    input: { property_id: string; amount: number },
    idempotencyKey: string,
  ): Promise<{
    property_id: string;
    amount: string;
    discount_pct?: string;
    effective_price?: string;
    units?: number;
    replayed?: boolean;
  }> {
    return apiRequest("/api/v1/investments/reinvest", {
      method: "POST",
      body: input,
      headers: { "Idempotency-Key": idempotencyKey },
    });
  },
};

// --- Owner / Developer real stats (Phase 15) ------------------------------- //
export interface MonthlyPoint {
  month: string; // "YYYY-MM"
  amount: string;
}
export interface PerPropertyStat {
  property_id: string;
  revenue_generated: string;
  occupancy: number | null;
}
export interface OwnerPortfolioStats {
  total_portfolio_value: string;
  total_investors: number;
  occupancy: number | null; // null = honest empty (no occupancy domain yet)
  monthly_revenue_current: string;
  monthly_revenue_series: MonthlyPoint[];
  per_property: PerPropertyStat[];
}
export interface DeveloperFundingStats {
  monthly_funding_series: MonthlyPoint[];
  funding_this_month: string;
  repeat_investors: { repeat: number; total: number; pct: string };
  distinct_investors: number;
}
export const ownerStatsApi = {
  /** Owner overview cards + monthly-revenue series (server-authoritative aggregation). */
  portfolioStats(): Promise<OwnerPortfolioStats> {
    return apiRequest<OwnerPortfolioStats>("/api/v1/owner/portfolio-stats");
  },
  /** Developer funding series + this-month + repeat investors. */
  fundingStats(): Promise<DeveloperFundingStats> {
    return apiRequest<DeveloperFundingStats>("/api/v1/owner/funding-stats");
  },
};

// --- Property milestones (Phase 15b) --------------------------------------- //
export interface MilestonePayload {
  title: string;
  description?: string | null;
  status?: "planned" | "in_progress" | "completed";
  progress_pct?: number | null;
  value_index?: number | null;
  target_date?: string | null;
}

/** Owner/developer CRUD for a property's milestones (owner-scoped on the server). */
export const ownerMilestonesApi = {
  list(propId: string): Promise<PropertyMilestone[]> {
    return apiRequest<PropertyMilestone[]>(`/api/v1/owner/properties/${propId}/milestones`);
  },
  create(propId: string, payload: MilestonePayload): Promise<PropertyMilestone> {
    return apiRequest<PropertyMilestone>(`/api/v1/owner/properties/${propId}/milestones`, {
      method: "POST",
      body: payload,
    });
  },
  update(
    propId: string,
    milestoneId: string,
    payload: Partial<MilestonePayload>,
  ): Promise<PropertyMilestone> {
    return apiRequest<PropertyMilestone>(
      `/api/v1/owner/properties/${propId}/milestones/${milestoneId}`,
      { method: "PATCH", body: payload },
    );
  },
  remove(propId: string, milestoneId: string): Promise<void> {
    return apiRequest<void>(`/api/v1/owner/properties/${propId}/milestones/${milestoneId}`, {
      method: "DELETE",
    });
  },
  reorder(propId: string, orderedIds: string[]): Promise<PropertyMilestone[]> {
    return apiRequest<PropertyMilestone[]>(
      `/api/v1/owner/properties/${propId}/milestones/reorder`,
      { method: "POST", body: { ordered_ids: orderedIds } },
    );
  },
};

// --- Investor communications (Phase 15c) ----------------------------------- //
export interface DeveloperUpdate {
  id: string;
  property_id: string;
  subject: string;
  body: string;
  recipient_count: number; // snapshot at send (net-holders) — real
  read_count: number; // in-app reads (notifications.read) — real; no open/click tracking
  created_at: string;
}

/** Developer sends a per-property update (fans out to net-holders); reads sent history. */
export const ownerUpdatesApi = {
  send(propId: string, payload: { subject: string; body: string }): Promise<DeveloperUpdate> {
    return apiRequest<DeveloperUpdate>(`/api/v1/owner/properties/${propId}/updates`, {
      method: "POST",
      body: payload,
    });
  },
  list(propertyId?: string): Promise<DeveloperUpdate[]> {
    const q = propertyId ? `?property_id=${propertyId}` : "";
    return apiRequest<DeveloperUpdate[]>(`/api/v1/owner/updates${q}`);
  },
};

// --- Documents + certificates (Group 2: storage) --------------------------- //
export interface PropertyDocument {
  id: string;
  property_id: string | null;
  title: string;
  type: string;
  /** who issued it (the valuer, the insurer, the law firm) and the date on it (0043) */
  issuer?: string | null;
  issued_on?: string | null;
  download_url: string; // backend-relative; use apiUrl() for an <a href>
  created_at: string;
}

export const documentsApi = {
  /** Public list of a property's documents. */
  listForProperty(idOrSlug: string, preview?: string | null): Promise<PropertyDocument[]> {
    const q = preview ? `?preview=${encodeURIComponent(preview)}` : "";
    return apiRequest<PropertyDocument[]>(
      withSiteLang(`/api/v1/properties/${encodeURIComponent(idOrSlug)}/documents${q}`),
      { auth: false },
    );
  },
  /** Owner uploads a property document (multipart). */
  upload(propId: string, file: File, title: string, docType = "document"): Promise<PropertyDocument> {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("title", title);
    fd.append("doc_type", docType);
    return apiRequest<PropertyDocument>(`/api/v1/properties/${propId}/documents`, {
      method: "POST",
      body: fd,
    });
  },
};

/** A holder's current certificate for one property (its QR code opens verify_path). */
export interface MyCertificate {
  id: string;
  property_id: string;
  property_title: string;
  number: string;
  verification_code: string;
  verify_path: string;
  verify_url: string;
  units: number;
  ownership: string;
  spv_name: string | null;
  location: string | null;
  status: "valid" | "superseded" | "revoked";
  /** final = fully paid; provisional = an installment plan on the property is still paid */
  payment_status?: "final" | "provisional" | null;
  issued_at: string;
}

/** What the public verification page shows for a certificate's code. */
export interface CertificateVerification {
  number: string;
  status: "valid" | "superseded" | "revoked";
  issued_at: string;
  superseded_at: string | null;
  revoked_at: string | null;
  revocation_reason: string | null;
  holder_name: string;
  holder_ref: string;
  property_title: string;
  location: string | null;
  spv_name: string | null;
  jurisdiction: string | null;
  units: number;
  ownership: string;
  unit_price: string;
  value: string;
  verification_code: string;
  signature: string;
  issuer: string;
  verified_at: string;
  /** final = fully paid; provisional = an installment plan on the property is still paid */
  payment_status?: "final" | "provisional" | null;
}

export const certificateApi = {
  /** The caller's current certificate for every property they hold (number, code, page). */
  mine(): Promise<{ items: MyCertificate[] }> {
    return apiRequest("/api/v1/investments/certificates");
  },
  /** Anyone: what a certificate states and whether it is still valid (no account needed). */
  verify(code: string): Promise<CertificateVerification> {
    return apiRequest(`/api/v1/certificates/verify/${encodeURIComponent(code)}`, { auth: false });
  },
  /** Download a PDF certificate of the caller's current holding in a property. */
  download(propertyId: string): Promise<Blob> {
    return fetchBlob(`/api/v1/investments/certificate/${propertyId}`);
  },
  /** One .zip bundling a certificate for every property the caller currently holds. */
  downloadAllZip(): Promise<Blob> {
    return fetchBlob(`/api/v1/investments/certificates.zip`);
  },
  /** One .zip of EVERYTHING for a single property: the caller's certificate + all the
   *  property's documents (SPV, agreements, reports, insurance, …). */
  downloadPropertyBundle(propertyId: string): Promise<Blob> {
    return fetchBlob(`/api/v1/investments/property/${propertyId}/documents.zip`);
  },
};

// --- Saved payment methods (Group 3: PCI-safe tokenization) ---------------- //
export interface SavedPaymentMethod {
  id: string;
  type: string;
  brand: string | null;
  last4: string | null;
  exp_month: number | null;
  exp_year: number | null;
  is_default: boolean;
  created_at: string;
}
export interface SetupIntentInfo {
  client_secret: string;
  publishable_key: string;
}

// --- Estate / beneficiaries (Group 4) -------------------------------------- //
export interface EstateBeneficiary {
  id: string;
  full_name: string;
  relationship: string | null;
  email: string | null;
  phone: string | null;
  allocation_pct: number;
  notes: string | null;
  status: string; // active | pending
  is_user: boolean;
  meta: Record<string, unknown>; // UI extras (role/scope/trigger/id) round-trip here
  created_at: string;
  updated_at?: string | null;
  /** The number printed on the person's certificate (what a claim is made with). */
  certificate_no?: string | null;
  /** How many times what the certificate prints has changed (the latest copy is the valid one). */
  version?: number;
  /** Copies of the person's identity document the holder uploaded. */
  documents?: BeneficiaryDocument[];
  /** True once a transfer event was recorded for the holder: the register is read-only. */
  locked?: boolean;
}
export interface BeneficiaryDocument {
  id: string;
  filename: string;
  content_type: string;
  size: number;
  uploaded_at: string | null;
}
export interface EstateBeneficiaryPayload {
  full_name: string;
  relationship?: string | null;
  email?: string | null;
  phone?: string | null;
  allocation_pct: number;
  notes?: string | null;
  meta?: Record<string, unknown>;
}

/** The caller's own beneficiary register (free allocation; non-user = pending). */
export const estateApi = {
  list(): Promise<EstateBeneficiary[]> {
    return apiRequest<EstateBeneficiary[]>("/api/v1/estate/beneficiaries");
  },
  add(payload: EstateBeneficiaryPayload): Promise<EstateBeneficiary> {
    return apiRequest<EstateBeneficiary>("/api/v1/estate/beneficiaries", {
      method: "POST",
      body: payload,
    });
  },
  update(id: string, payload: Partial<EstateBeneficiaryPayload>): Promise<EstateBeneficiary> {
    return apiRequest<EstateBeneficiary>(`/api/v1/estate/beneficiaries/${id}`, {
      method: "PATCH",
      body: payload,
    });
  },
  remove(id: string): Promise<void> {
    return apiRequest<void>(`/api/v1/estate/beneficiaries/${id}`, { method: "DELETE" });
  },
  /** Keep a copy of the person's identity document (a photo or a PDF) with their record. */
  addDocument(id: string, file: File): Promise<EstateBeneficiary> {
    const fd = new FormData();
    fd.append("file", file, file.name);
    return apiRequest<EstateBeneficiary>(`/api/v1/estate/beneficiaries/${id}/documents`, {
      method: "POST",
      body: fd,
    });
  },
  removeDocument(id: string, docId: string): Promise<EstateBeneficiary> {
    return apiRequest<EstateBeneficiary>(`/api/v1/estate/beneficiaries/${id}/documents/${docId}`, {
      method: "DELETE",
    });
  },
  /** One of the copies, for the holder to look at (never a public link). */
  fetchDocument(id: string, docId: string): Promise<Blob> {
    return fetchBlob(`/api/v1/estate/beneficiaries/${id}/documents/${docId}`);
  },
  /** The person's certificate (PDF): what the register says about them today. */
  certificate(id: string): Promise<Blob> {
    return fetchBlob(`/api/v1/estate/beneficiaries/${id}/certificate`);
  },
};

// --- Estate claims (public page) --------------------------------------------- //
export type EstateClaimReason = "death" | "incapacity" | "other";
export type EstateClaimDocumentKind = "certificate" | "identity" | "evidence" | "other";
export interface EstateClaim {
  id: string;
  reference: string;
  /** submitted | in_review | needs_info | approved | rejected */
  status: string;
  status_label: string;
  reason: EstateClaimReason;
  holder_name: string;
  certificate_no: string | null;
  /** The team's last message to the claimant. */
  message: string | null;
  documents: { kind: string; filename: string }[];
  can_add_documents: boolean;
  created_at: string | null;
  updated_at: string | null;
}
export interface EstateClaimFields {
  claimant_name: string;
  claimant_email: string;
  claimant_phone?: string;
  claimant_country: string;
  claimant_id_type?: string;
  claimant_id_number?: string;
  relationship?: string;
  holder_name: string;
  holder_email?: string;
  certificate_no: string;
  reason: EstateClaimReason;
  date_of_death?: string | null;
  details?: string;
}

/** Claims by a person a holder designated. Sending one needs no account; following it does. */
export const estateClaimsApi = {
  submit(
    fields: EstateClaimFields,
    files: { certificate: File; identity: File[]; evidence: File[] },
  ): Promise<EstateClaim> {
    const fd = new FormData();
    fd.append("fields", JSON.stringify(fields));
    fd.append("certificate", files.certificate, files.certificate.name);
    for (const f of files.identity) fd.append("identity", f, f.name);
    for (const f of files.evidence) fd.append("evidence", f, f.name);
    return apiRequest<EstateClaim>("/api/v1/estate/claims", { method: "POST", body: fd });
  },
  mine(): Promise<EstateClaim[]> {
    return apiRequest<EstateClaim[]>("/api/v1/estate/claims/mine");
  },
  addDocument(id: string, kind: EstateClaimDocumentKind, file: File): Promise<EstateClaim> {
    const fd = new FormData();
    fd.append("kind", kind);
    fd.append("file", file, file.name);
    return apiRequest<EstateClaim>(`/api/v1/estate/claims/${id}/documents`, {
      method: "POST",
      body: fd,
    });
  },
};

// --- Inter-vivos gifting (Group 5: real scheduled + recurring gifts) -------- //
// Only property_shares + wallet are real; the other UI options are honest-disabled.
export type GiftAsset = "property_shares" | "wallet";
export interface ScheduledGift {
  id: string;
  recipient_name: string;
  recipient_email: string | null;
  is_user: boolean;
  asset_type: string;
  property_id: string | null;
  units: number | null;
  amount: string | null;
  occasion: string | null;
  message: string | null;
  scheduled_for: string; // ISO date
  recurring: boolean;
  recurrence_end: string | null;
  status: string; // scheduled | pending | executed | cancelled | failed
  failure_reason: string | null;
  created_at: string;
}
export interface GiftSchedulePayload {
  recipient_name: string;
  recipient_email: string;
  asset_type: GiftAsset;
  property_id?: string | null;
  units?: number | null;
  amount?: string | null;
  occasion?: string | null;
  message?: string | null;
  scheduled_for: string; // ISO date (YYYY-MM-DD)
  recurring?: boolean;
  recurrence_end?: string | null;
}

/** The caller's own scheduled gifts. Schedule reserves units / escrows cash so the UI's
 *  "executes automatically on the date" promise is real (a cron executes due gifts). */
export const giftsApi = {
  list(): Promise<ScheduledGift[]> {
    return apiRequest<ScheduledGift[]>("/api/v1/gifts");
  },
  schedule(payload: GiftSchedulePayload): Promise<ScheduledGift> {
    return apiRequest<ScheduledGift>("/api/v1/gifts", {
      method: "POST",
      body: payload,
      headers: { "Idempotency-Key": crypto.randomUUID() },
    });
  },
  cancel(id: string): Promise<ScheduledGift> {
    return apiRequest<ScheduledGift>(`/api/v1/gifts/${id}/cancel`, { method: "POST" });
  },
};

// --- Transfers: units or wallet balance to another person (client, 2026-10-28) -- //
export type TransferStatus = "scheduled" | "waiting" | "delivered" | "cancelled" | "expired" | "failed";

export type TransferOccasion = "birthday" | "graduation" | "wedding" | "new_baby" | "holiday" | "other";

export interface TransferInput {
  /** plan: units of a running installment plan of yours (`plan_id`); the recipient carries on
   * paying their share of its installments */
  asset: "units" | "balance" | "plan";
  recipient_email: string;
  recipient_name?: string;
  property_id?: string;
  plan_id?: string;
  units?: number;
  amount?: string;
  /** ISO date; today when left out */
  deliver_on?: string;
  message?: string;
  occasion?: TransferOccasion;
  /** what the review step said leaves the wallet: the send is refused if it changed */
  expected_charged?: string;
}

export interface TransferOptions {
  positions: {
    property_id: string;
    property_title: string;
    units: number;
    free_units: number;
    unit_price: string;
  }[];
  /** running installment plans, part (or all) of which can be sent */
  plans?: TransferPlanOption[];
  balance: string;
  fee_pct: string;
  claim_days: number;
  max_days_ahead: number;
}

export interface TransferPlanOption {
  plan_id: string;
  property_id: string;
  property_title: string;
  units: number;
  free_units: number;
  unit_price: string;
  /** a plan's units go only when nothing on it is overdue */
  overdue_amount: string;
  /** a Nova Sukuk pledge not released yet */
  pledged: boolean;
}

/** One payment of a plan (or of the part of a plan that changes hands). */
export interface PlanPartPayment {
  seq: number;
  kind: string;
  due_date: string;
  base_amount: string;
  fee_amount: string;
  total_amount: string;
  status: string;
}

/** Units of a running plan sent to another person: what they take on. */
export interface TransferPlanQuote {
  plan_id: string;
  units: number;
  plan_units: number;
  vested_units: number;
  value: string;
  paid_principal: string;
  remaining_principal: string;
  remaining_fees: string;
  installments_left: number;
  next_due: string | null;
  schedule: PlanPartPayment[];
}

export interface TransferQuote {
  asset: "units" | "balance" | "plan";
  recipient_email: string;
  recipient_name: string | null;
  property_id: string | null;
  property_title: string | null;
  units: number | null;
  unit_price: string | null;
  amount: string;
  fee: string;
  fee_pct: string;
  /** what leaves the wallet now: the amount and the fee, or only the fee for units */
  charged: string;
  deliver_on: string;
  message: string | null;
  occasion: TransferOccasion | null;
  claim_days: number;
  /** units of an installment plan: the recipient's share of the payments */
  plan?: TransferPlanQuote | null;
}

export interface TransferRow {
  id: string;
  reference: string;
  direction: "sent" | "received";
  counterparty: string;
  recipient_email: string | null;
  asset: "units" | "balance" | "plan";
  plan_id?: string | null;
  new_plan_id?: string | null;
  property_id: string | null;
  property_title: string | null;
  units: number | null;
  unit_price: string | null;
  amount: string;
  fee: string;
  message: string | null;
  occasion: TransferOccasion | null;
  deliver_on: string;
  status: TransferStatus;
  status_label: string;
  expires_at: string | null;
  delivered_at: string | null;
  closed_reason: string | null;
  created_at: string;
  can_cancel: boolean;
}

export const transfersApi = {
  list(): Promise<{ items: TransferRow[] }> {
    return apiRequest("/api/v1/transfers");
  },
  options(): Promise<TransferOptions> {
    return apiRequest("/api/v1/transfers/options");
  },
  /** The review step: what will be held and sent, and the fee. Writes nothing. */
  quote(payload: TransferInput): Promise<TransferQuote> {
    return apiRequest("/api/v1/transfers/quote", { method: "POST", body: payload });
  },
  /** `key` is made once per confirmation, so a second click never sends twice. */
  send(payload: TransferInput, key: string): Promise<TransferRow> {
    return apiRequest("/api/v1/transfers", {
      method: "POST",
      body: payload,
      headers: { "Idempotency-Key": key },
    });
  },
  cancel(id: string): Promise<TransferRow> {
    return apiRequest(`/api/v1/transfers/${encodeURIComponent(id)}/cancel`, { method: "POST" });
  },
};

// --- Installment plans (Group 6: progressive-vesting, under-construction) -- //
export interface InstallmentPayment {
  id: string;
  seq: number;
  kind: string; // downpayment | installment | final
  due_date: string; // ISO date
  base_amount: string;
  fee_amount: string;
  total_amount: string;
  vest_units: number;
  status: string; // scheduled | paid | overdue
  paid_at: string | null;
}
export interface InstallmentPlan {
  id: string;
  property_id: string;
  // Which property this plan is for (Task 6 — schedule shown per-property).
  property_title: string;
  property_slug: string | null;
  property_location: string | null;
  property_city: string | null;
  property_image: string | null;
  property_spv: string | null;
  units_total: number;
  unit_price: string;
  down_payment_pct: number;
  duration_months: number;
  fee_rate: string;
  vested_units: number;
  // active | completed; before it starts: pending_payment (down-payment checkout open) |
  // pending_review (Nova certificate with our team); never started: cancelled | expired
  status: string;
  /** how the down payment is paid: wallet | card | crypto | pronova | sukuk */
  payment_method?: string;
  /** Pronova discount on the down payment */
  discount_amount?: string;
  reservation_expires_at?: string | null;
  failure_reason?: string | null;
  /** a down-payment checkout still open: where to pay it */
  checkout_url?: string | null;
  payment_id?: string | null;
  created_at: string;
  completed_at: string | null;
  payments: InstallmentPayment[];
  /** a running plan valued at the property's current unit price */
  position?: PlanPosition | null;
  /** the secondary-market listing that offers this position for sale, if any */
  listing_id?: string | null;
  /** when the holder took the plan over from another investor (earlier payments were theirs) */
  acquired_at?: string | null;
  /** part of another plan that changed hands: the plan it was taken from */
  parent_plan_id?: string | null;
}
/** A running plan as a position: equity = value - remaining_principal = cost + gain. */
export interface PlanPosition {
  price: string;
  /** the price per unit the holder got in at: the plan's locked price, or what they bought
   * the position at from another investor */
  entry_price: string;
  value: string;
  /** what the holder has put in: the installments paid, or what they paid for the position
   * plus their own installments since */
  cost: string;
  paid_principal: string;
  remaining_principal: string;
  remaining_fees: string;
  /** pledged | lockup | listed: why the position cannot be listed now (null = it can) */
  blocked?: string | null;
  lockup_until?: string | null;
  equity: string;
  gain: string;
}
export interface InstallmentPlanPayload {
  property_id: string;
  amount: number; // USD; the server floors to whole units at the locked unit_price
  duration_months: number; // 6 | 12 | 18 | 24
  /** how the down payment is paid (a Nova certificate goes through createPlanWithSukuk) */
  method?: "wallet" | "card" | "crypto" | "pronova";
  /** the unit price on screen when the investor confirmed (the plan locks it): a different
   * price now is answered with 409 PRICE_CHANGED */
  expected_unit_price?: number;
  /** crypto: the coin the down payment is paid in (cryptoApi.coins) */
  pay_currency?: string;
}

/** A Nova Sukuk certificate the investor submitted, and where its review stands. */
export interface SukukCertificate {
  certificate_id: string;
  kind: "purchase" | "installment";
  /** pending | approved (units pledged to Nova Finance) | rejected | released */
  status: string;
  investment_id: string | null;
  plan_id: string | null;
  property_id: string;
  property_title: string;
  property_slug: string | null;
  units: number;
  amount_due: string;
  certificate_no: string | null;
  issuer: string | null;
  /** staff's reason when not accepted, or their note */
  review_note: string | null;
  created_at: string | null;
  reviewed_at: string | null;
  released_at: string | null;
}

/** The certificate file and what it states; empty details are simply not sent. */
export interface SukukCertificateInput {
  file: File;
  certificate_no?: string;
  issuer?: string;
  certificate_value?: string;
  valid_until?: string;
}

function sukukForm(fields: Record<string, string | number>, cert: SukukCertificateInput): FormData {
  const fd = new FormData();
  Object.entries(fields).forEach(([k, v]) => fd.append(k, String(v)));
  fd.append("file", cert.file);
  (["certificate_no", "issuer", "certificate_value", "valid_until"] as const).forEach((k) => {
    const v = cert[k]?.trim();
    if (v) fd.append(k, v);
  });
  return fd;
}

/** The caller's installment plans. Creating a plan reserves the allocation + charges the
 *  down payment from the wallet (server-authoritative); installments auto-charge on their
 *  due dates (a cron), vesting ownership progressively until handover. */
export const installmentsApi = {
  list(): Promise<InstallmentPlan[]> {
    return apiRequest<InstallmentPlan[]>("/api/v1/installments");
  },
  createPlan(payload: InstallmentPlanPayload): Promise<InstallmentPlan> {
    return apiRequest<InstallmentPlan>("/api/v1/installments", {
      method: "POST",
      body: payload,
      headers: { "Idempotency-Key": crypto.randomUUID() },
    });
  },
  /** A plan whose down payment a Nova Sukuk certificate covers: our team reviews it. */
  createPlanWithSukuk(
    payload: { property_id: string; amount: number; duration_months: number },
    cert: SukukCertificateInput,
  ): Promise<SukukCertificate> {
    return apiRequest<SukukCertificate>("/api/v1/installments/sukuk", {
      method: "POST",
      body: sukukForm(payload, cert),
      headers: { "Idempotency-Key": crypto.randomUUID() },
    });
  },
  pay(paymentId: string): Promise<InstallmentPlan> {
    return apiRequest<InstallmentPlan>(`/api/v1/installments/payments/${paymentId}/pay`, {
      method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() },
    });
  },
  /** Pay every installment still unpaid on a running plan at once, from the wallet. */
  payOff(planId: string): Promise<InstallmentPlan> {
    return apiRequest<InstallmentPlan>(`/api/v1/installments/${planId}/payoff`, {
      method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() },
    });
  },
  /** Download this plan as a branded PDF (official design + logo, full schedule + details). */
  downloadSchedule(planId: string): Promise<Blob> {
    return fetchBlob(`/api/v1/installments/${planId}/schedule.pdf`);
  },
};

export const paymentMethodsApi = {
  list(): Promise<SavedPaymentMethod[]> {
    return apiRequest<SavedPaymentMethod[]>("/api/v1/wallet/payment-methods");
  },
  /** Start card tokenization (Stripe SetupIntent client secret); confirmed via Stripe.js. */
  setupIntent(): Promise<SetupIntentInfo> {
    return apiRequest<SetupIntentInfo>("/api/v1/wallet/payment-methods/setup-intent", {
      method: "POST",
    });
  },
  /** Record the card a finished SetupIntent saved; the server reads the card from Stripe. */
  add(setupIntentId: string): Promise<SavedPaymentMethod> {
    return apiRequest<SavedPaymentMethod>("/api/v1/wallet/payment-methods", {
      method: "POST",
      body: { setup_intent_id: setupIntentId },
    });
  },
  remove(id: string): Promise<void> {
    return apiRequest<void>(`/api/v1/wallet/payment-methods/${id}`, { method: "DELETE" });
  },
  setDefault(id: string): Promise<SavedPaymentMethod> {
    return apiRequest<SavedPaymentMethod>(`/api/v1/wallet/payment-methods/${id}/default`, {
      method: "POST",
    });
  },
};

// --- Returns / distributions (Phase 6) ------------------------------------- //
export interface ReturnItem {
  distribution_id: string;
  property_id: string;
  kind: string;
  period_key: string;
  period_end: string;
  units: number;
  gross_amount: string;
  management_fee: string;
  net_amount: string;
}

export interface MyReturns {
  total_net: string;
  total_management_fee: string;
  count: number;
  monthly: { month: string; net: string }[];
  items: ReturnItem[];
}

export const returnsApi = {
  /** The caller's distributed returns: history + monthly aggregation for charts. */
  getMine(): Promise<MyReturns> {
    return apiRequest<MyReturns>("/api/v1/investments/returns");
  },
};

// --- Withdrawals + Stripe Connect (Phase 7) -------------------------------- //
export type WithdrawMethod = "bank" | "crypto";

export interface WithdrawalCreateResponse {
  withdrawal_id: string;
  amount: string;
  method: string;
  status: string;
  speed: string;
  fee: string;
  net_amount: string;
  created_at: string | null;
  /** WD-XXXXXXXXXX, the number quoted for the request */
  reference?: string | null;
  destination_label?: string | null;
  /** manual (paid by our team) | stripe | nowpayments */
  provider?: string | null;
}

export interface WithdrawalItem {
  id: string;
  amount: string;
  method: string;
  provider: string;
  status: string;
  failure_reason: string | null;
  created_at: string;
  completed_at: string | null;
  reference?: string | null;
  destination_label?: string | null;
  transfer_reference?: string | null;
  speed?: string;
  fee?: string;
}

export interface ConnectStatus {
  status: string; // none | pending | verified | restricted
  payouts_enabled: boolean;
  details_submitted: boolean;
  stripe_account_id: string | null;
}

export const withdrawApi = {
  /** Request a payout. Funds are held on request; in manual mode an admin settles it. */
  create(
    input: {
      amount: number;
      method: WithdrawMethod;
      address?: string;
      payout_method_id?: string;
      /** "instant" reaches an eligible debit card in minutes, for a fee. */
      speed?: "standard" | "instant";
      /** "auto" = the automatic payout; anything else is paid by our team by hand. */
      route?: "auto" | "manual";
    },
    idempotencyKey: string,
  ): Promise<WithdrawalCreateResponse> {
    return apiRequest<WithdrawalCreateResponse>("/api/v1/wallet/withdrawals", {
      method: "POST",
      body: input,
      headers: { "Idempotency-Key": idempotencyKey },
    });
  },
  list(): Promise<{ items: WithdrawalItem[]; total: number }> {
    return apiRequest("/api/v1/wallet/withdrawals");
  },
};

// --- Saved payout destinations + bank-transfer deposits (Task 3) ----------- //
export interface BankAccount {
  id: string;
  label: string | null;
  account_holder: string;
  bank_name: string;
  iban: string | null;
  account_number: string | null;
  swift_bic: string | null;
  country: string | null;
  currency: string;
  is_default: boolean;
  created_at: string;
}

export interface CryptoWallet {
  id: string;
  label: string | null;
  network: string;
  address: string;
  is_default: boolean;
  created_at: string;
}

export interface PlatformBankAccount {
  id: string;
  bank_name: string;
  account_holder: string;
  iban: string | null;
  account_number: string | null;
  swift_bic: string | null;
  currency: string;
  country: string | null;
  instructions: string | null;
}

export const bankAccountsApi = {
  list(): Promise<BankAccount[]> {
    return apiRequest<BankAccount[]>("/api/v1/wallet/bank-accounts");
  },
  add(input: {
    account_holder: string;
    bank_name: string;
    iban?: string;
    account_number?: string;
    swift_bic?: string;
    country?: string;
    currency?: string;
    label?: string;
  }): Promise<BankAccount> {
    return apiRequest<BankAccount>("/api/v1/wallet/bank-accounts", { method: "POST", body: input });
  },
  setDefault(id: string): Promise<BankAccount> {
    return apiRequest<BankAccount>(`/api/v1/wallet/bank-accounts/${id}/default`, { method: "POST" });
  },
  remove(id: string): Promise<void> {
    return apiRequest<void>(`/api/v1/wallet/bank-accounts/${id}`, { method: "DELETE" });
  },
};

export const cryptoWalletsApi = {
  list(): Promise<CryptoWallet[]> {
    return apiRequest<CryptoWallet[]>("/api/v1/wallet/crypto-wallets");
  },
  add(input: { network: string; address: string; label?: string }): Promise<CryptoWallet> {
    return apiRequest<CryptoWallet>("/api/v1/wallet/crypto-wallets", {
      method: "POST",
      body: input,
    });
  },
  setDefault(id: string): Promise<CryptoWallet> {
    return apiRequest<CryptoWallet>(`/api/v1/wallet/crypto-wallets/${id}/default`, {
      method: "POST",
    });
  },
  remove(id: string): Promise<void> {
    return apiRequest<void>(`/api/v1/wallet/crypto-wallets/${id}`, { method: "DELETE" });
  },
};

export const bankDepositApi = {
  /** The platform's active receiving accounts to transfer funds to. */
  platformAccounts(): Promise<PlatformBankAccount[]> {
    return apiRequest<PlatformBankAccount[]>("/api/v1/wallet/deposit/bank-accounts");
  },
  /** Record a bank-transfer deposit claim (stays pending until an admin confirms it arrived). */
  submitClaim(
    input: {
      amount: number;
      platform_account_id?: string;
      reference?: string;
      sender_name?: string;
    },
    idempotencyKey: string,
  ): Promise<DepositResponse> {
    return apiRequest<DepositResponse>("/api/v1/wallet/deposit/bank-transfer", {
      method: "POST",
      body: input,
      headers: { "Idempotency-Key": idempotencyKey },
    });
  },
};

/** How each payout method settles right now (server-driven; do not guess in the UI). */
export interface PayoutMethodMode {
  mode: "manual" | "auto";
  /** Automatic bank payouts pay a Stripe-held account, not a saved IBAN. */
  connect_required: boolean;
  requested_auto: boolean;
  provider_configured: boolean;
}

export interface InstantReadiness {
  available: boolean;
  fee_pct: string;
  max_amount: string;
  /** DISABLED | BANK_NOT_AUTOMATIC | CONNECT_NOT_READY | NO_ELIGIBLE_CARD */
  reason: string | null;
}

export interface PayoutConfig {
  methods: Record<string, PayoutMethodMode>;
  auto_approve_limit: string;
  instant: InstantReadiness;
}

export const payoutConfigApi = {
  get(): Promise<PayoutConfig> {
    return apiRequest<PayoutConfig>("/api/v1/wallet/payout-config");
  },
};

export const connectApi = {
  /** Stripe Connect onboarding status for bank withdrawals. */
  status(): Promise<ConnectStatus> {
    return apiRequest<ConnectStatus>("/api/v1/wallet/connect/status");
  },
  /** Start/continue onboarding; returns a hosted Stripe onboarding URL. */
  onboard(): Promise<{ onboarding_url: string; account_id: string; status: string }> {
    return apiRequest("/api/v1/wallet/connect/onboard", { method: "POST" });
  },
};

// --- Secondary market (Phase 8) -------------------------------------------- //
export interface SecondaryListing {
  /** 0045, the seller's own listings: the seller fee and what the seller gets */
  seller_fee?: string | null;
  seller_net?: string | null;
  lp_units?: number;
  listing_id: string;
  property_id: string | null;
  property_title: string | null;
  property_location: string | null;
  seller_id: string;
  units_for_sale: number;
  units_remaining: number;
  price_per_unit: string;
  unit_price_ref: string | null;
  status: string; // active | sold | cancelled
  created_at: string | null;
  /** an installment plan position: the whole plan or some of its units; a buyer can take
   * some of the units still listed */
  plan_id?: string | null;
  position?: ListingPosition | null;
  /** a position: what the buyer pays the seller now; once sold, what it was sold for */
  cash?: string | null;
  /** the seller's own listings: what the parts sold so far brought */
  sold_cash?: string | null;
}

/** One remaining installment of a position. */
export interface PositionInstallment {
  seq: number;
  kind: string;
  due_date: string;
  base_amount: string;
  fee_amount: string;
  total_amount: string;
  status: string;
}
/** An installment plan as a position, valued at `price` per unit. `cash` is what a buyer pays
 * the seller now (value - remaining_principal = the seller's cost + their gain on every unit);
 * the buyer then pays the schedule. */
export interface ListingPosition {
  plan_id: string;
  /** the units these figures are for: the plan's, or part of them */
  units: number;
  /** the plan's units */
  plan_units?: number;
  vested_units: number;
  locked_price: string;
  /** the price per unit the seller got in at (the plan's locked price, or what they bought
   * the position at) */
  entry_price: string;
  price: string;
  value: string;
  /** what the seller has put in: installments paid, or the price of the position plus their
   * own installments since */
  cost: string;
  paid_principal: string;
  remaining_principal: string;
  remaining_fees: string;
  gain: string;
  cash: string;
  resale_fee: string;
  total_now: string;
  installments_left: number;
  overdue: number;
  next_due: string | null;
  schedule: PositionInstallment[];
}
/** One of the caller's running plans as a position they could sell, at the current price. */
export interface MyPosition extends ListingPosition {
  property_id: string;
  property_title: string | null;
  property_location: string | null;
  /** bought as a liquidity provider through the LP market: resold under its fees (0045) */
  bought_as_lp?: boolean;
  unit_price: string;
  listing_id: string | null;
  /** pledged | lockup | listed: why it cannot be listed now (null = it can) */
  blocked: string | null;
  lockup_until: string | null;
  /** units that can still be sold or sent (the rest are listed or offered to a provider) */
  free_units?: number;
  listed_units?: number;
  lp_exit_units?: number;
  /** overdue on the plan: part of it changes hands only once that is paid */
  overdue_amount?: string;
}

/** What buying `units` of a listed installment position comes to. */
export interface PositionQuote extends ListingPosition {
  listing_id: string;
  units_remaining: number;
  /** the whole plan: it becomes the buyer's */
  whole: boolean;
}

export interface SecondaryTrade {
  trade_id: string;
  listing_id: string;
  property_id: string;
  units: number;
  price_per_unit: string;
  gross: string;
  resale_fee: string;
  total_charged: string;
  /** 0045: the seller's fee, and a provider-seller's share of the buyer's fee */
  seller_fee?: string;
  lp_fee_share?: string;
  created_at: string | null;
  /** the sale of an installment position: `gross` is the cash paid to the seller */
  plan_id?: string | null;
  position_value?: string | null;
  paid_principal?: string | null;
  assumed_principal?: string | null;
  assumed_fees?: string | null;
}

export interface SecondarySettings {
  /** the buyer's fee, on top of the price */
  resale_fee_pct: string;
  /** the seller's fee, out of the proceeds (0045) */
  seller_fee_pct?: string;
  /** a liquidity provider's share of the fees of its deals (0045) */
  lp_fee_share_pct?: string;
  lockup_days: number;
  price_min_pct: string | null;
  price_max_pct: string | null;
}

export interface Holding {
  property_id: string;
  title: string | null;
  location: string | null;
  units: number;
  /** the share of the whole property, written as on the certificate ("0.04762%") */
  ownership_pct?: string | null;
  listed_units: number;
  /** held for Nova Finance until the pledge is released (paid with a Nova Sukuk certificate) */
  pledged_units?: number;
  sellable_units: number;
  /** of those, units bought as a liquidity provider: no seller fee, a share of the buyer's */
  lp_units?: number;
  /** the price of a unit now */
  unit_price: string;
  /** why units cannot be listed, by reason -> units */
  held_back?: Record<string, number>;
  /** vested under a running installment plan: sold with the plan, as a position */
  plan_units?: number;
  launch_price?: string | null;
  /** the current price against the launch price */
  price_change_pct?: string | null;
  price_updated_at?: string | null;
  /** what these units cost per unit, on average */
  average_cost?: string | null;
}

export const secondaryApi = {
  /** Browse active listings (optionally filtered by property). */
  list(propertyId?: string): Promise<{ items: SecondaryListing[]; total: number }> {
    const q = propertyId ? `?property_id=${encodeURIComponent(propertyId)}` : "";
    return apiRequest(`/api/v1/secondary/listings${q}`);
  },
  /** The caller's own listings (any status). */
  mine(): Promise<{ items: SecondaryListing[]; total: number }> {
    return apiRequest("/api/v1/secondary/listings/mine");
  },
  /** List units you own, or an installment plan position (`plan_id`; `units` for part of
   * the plan, all of it without). The SERVER validates ownership/lock-up/price bounds. */
  create(
    input:
      | { property_id: string; units: number; price_per_unit: number }
      | { plan_id: string; price_per_unit: number; units?: number },
  ): Promise<SecondaryListing> {
    return apiRequest<SecondaryListing>("/api/v1/secondary/listings", {
      method: "POST",
      body: input,
    });
  },
  /** Buy units off a listing. Wallet-funded, atomic; the SERVER computes the fee/total.
   * An installment position is bought whole: `expectedCash` is the amount the buyer saw and
   * agreed to pay the seller (a purchase that no longer matches it is refused). */
  buy(
    listingId: string,
    units: number,
    idempotencyKey: string,
    expectedCash?: string,
    /** the resale fee shown with it: confirmed too, so a changed fee is never charged unseen */
    expectedFee?: string,
  ): Promise<SecondaryTrade> {
    return apiRequest<SecondaryTrade>(`/api/v1/secondary/listings/${listingId}/buy`, {
      method: "POST",
      body: {
        units,
        ...(expectedCash === undefined ? {} : { expected_cash: expectedCash }),
        ...(expectedFee === undefined ? {} : { expected_fee: expectedFee }),
      },
      headers: { "Idempotency-Key": idempotencyKey },
    });
  },
  /** What buying `units` of a listed installment position comes to: the cash now and the
   * schedule taken over, at the part's amounts. Writes nothing. */
  quote(listingId: string, units: number): Promise<PositionQuote> {
    return apiRequest<PositionQuote>(
      `/api/v1/secondary/listings/${listingId}/quote?units=${encodeURIComponent(units)}`,
    );
  },
  /** The caller's running installment plans as positions they could sell. */
  positions(): Promise<{ items: MyPosition[]; total: number }> {
    return apiRequest("/api/v1/secondary/positions");
  },
  cancel(listingId: string): Promise<{ listing_id: string; status: string }> {
    return apiRequest(`/api/v1/secondary/listings/${listingId}/cancel`, { method: "POST" });
  },
  /** Live resale-fee / lock-up / price-bound knobs (so the UI shows what the server charges). */
  settings(): Promise<SecondarySettings> {
    return apiRequest<SecondarySettings>("/api/v1/secondary/settings");
  },
};

export const holdingsApi = {
  /** The caller's net unit holdings per property (sellable units, from ownership_ledger). */
  mine(): Promise<{ items: Holding[]; total: number }> {
    return apiRequest("/api/v1/secondary/holdings");
  },
};

// --- Liquidity provider (Phase 9 — ACTIVE rail) ---------------------------- //
export interface LpExitRequest {
  request_id: string;
  property_id: string;
  property_title: string | null;
  property_location: string | null;
  seller_id: string;
  units: number;
  units_remaining: number;
  unit_price: string;
  discount_pct: string;
  fee_pct: string;
  gross: string;
  lp_price: string;
  liquidity_fee: string;
  seller_net: string;
  status: string; // open | filled | cancelled | expired
  created_at: string | null;
  expires_at: string | null;
  /** units of a running installment plan (lp_price is then the cash paid now) */
  plan_id?: string | null;
  position?: LpPlanUnits | null;
}

/** Units of a running installment plan offered to providers, at the provider's price: the
 * discounted value less the share of the principal still to pay, which the provider takes over. */
export interface LpPlanUnits {
  plan_id: string;
  units: number;
  plan_units: number;
  vested_units: number;
  lp_unit_price: string;
  lp_value: string;
  paid_principal: string;
  remaining_principal: string;
  remaining_fees: string;
  cash: string;
  liquidity_fee: string;
  seller_net: string;
  installments_left: number;
  next_due: string | null;
  schedule: PlanPartPayment[];
}

export interface LpPlanQuote extends LpPlanUnits {
  request_id: string;
  units_remaining: number;
  whole: boolean;
}

export interface LpPosition {
  position_id: string;
  classification: string; // active | passive
  property_id: string | null;
  units_acquired: number | null;
  principal: string;
  spread_at_entry: string | null;
  status: string;
  created_at: string | null;
  /** the installment plan taken with the units */
  plan_id?: string | null;
}

export interface LpPoolTier {
  period_months: number;
  apy_pct: string;
  min_amount: string;
}

export interface LiquiditySettings {
  discount_pct: string;
  /** the seller's fee when a provider buys */
  fee_pct: string;
  /** the provider's share of it, percent of the deal (0045) */
  fee_share_pct?: string;
  ttl_minutes: number;
  band_pct: string;
  passive_enabled: boolean;
  tiers: LpPoolTier[];
}

export const liquidityApi = {
  /** Seller: list an instant-exit request (LP-funded buyout at the liquidity discount). */
  createExitRequest(
    input: { property_id: string; units: number } | { plan_id: string; units: number },
  ): Promise<LpExitRequest> {
    return apiRequest<LpExitRequest>("/api/v1/liquidity/exit-requests", {
      method: "POST",
      body: input,
    });
  },
  /** Browse the open exit-request order book (optionally by property). */
  listOpen(propertyId?: string): Promise<{ items: LpExitRequest[]; total: number }> {
    const q = propertyId ? `?property_id=${encodeURIComponent(propertyId)}` : "";
    return apiRequest(`/api/v1/liquidity/exit-requests${q}`);
  },
  myRequests(): Promise<{ items: LpExitRequest[]; total: number }> {
    return apiRequest("/api/v1/liquidity/exit-requests/mine");
  },
  cancelRequest(id: string): Promise<{ request_id: string; status: string }> {
    return apiRequest(`/api/v1/liquidity/exit-requests/${id}/cancel`, { method: "POST" });
  },
  /** LP: fund a request (atomic buyback). Requires the liquidity_provider role + KYC. */
  fund(
    requestId: string,
    units: number,
    idempotencyKey: string,
    /** installment-plan units only: the cash shown, so a changed amount is never charged */
    expectedCash?: string,
  ): Promise<LpPosition> {
    return apiRequest<LpPosition>(`/api/v1/liquidity/exit-requests/${requestId}/fund`, {
      method: "POST",
      body: { units, ...(expectedCash === undefined ? {} : { expected_cash: expectedCash }) },
      headers: { "Idempotency-Key": idempotencyKey },
    });
  },
  /** What funding `units` of a request for installment-plan units comes to. Writes nothing. */
  quotePlan(requestId: string, units: number): Promise<LpPlanQuote> {
    return apiRequest<LpPlanQuote>(
      `/api/v1/liquidity/exit-requests/${requestId}/quote?units=${encodeURIComponent(units)}`,
    );
  },
  /** LP ACTIVE acquisition history (audit — NOT current holdings). */
  positions(): Promise<{ items: LpPosition[]; total: number }> {
    return apiRequest("/api/v1/liquidity/positions");
  },
  /** LP current holdings — source of truth is ownership_ledger. */
  holdings(): Promise<{ items: Holding[]; total: number }> {
    return apiRequest("/api/v1/liquidity/holdings");
  },
  settings(): Promise<LiquiditySettings> {
    return apiRequest<LiquiditySettings>("/api/v1/liquidity/settings");
  },
};

// --- Family groups & gifting (Phase 10) ------------------------------------ //
export interface MemberBankAccount {
  id: string;
  label: string | null;
  bank_name: string;
  account_holder: string | null;
  iban: string | null;
  account_number: string | null;
  swift_bic: string | null;
}

export interface FamilyMember {
  member_id: string;
  name: string;
  email: string | null;
  relationship: string;
  is_verified: boolean;
  is_user: boolean;
  pending_units: number;
  allocated_returns: string;
  /** The part of allocated_returns not paid yet (released when the member verifies). */
  pending_returns?: string;
  /** The owner: units held. Another member: units that reached them through this group. */
  real_units: number;
  /** The group owner's own row (the sender of every transfer). */
  is_self?: boolean;
  date_of_birth: string | null;
  phone: string | null;
  national_id: string | null;
  nationality: string | null;
  address: string | null;
  linked_date: string | null;
  bank_accounts: MemberBankAccount[];
}

export interface MemberInput {
  name: string;
  email?: string;
  relationship: string;
  date_of_birth?: string | null;
  phone?: string | null;
  national_id?: string | null;
  nationality?: string | null;
  address?: string | null;
}

export interface FamilyGroup {
  group_id: string;
  name: string;
  total_returns: string;
  members: FamilyMember[];
}

export interface FamilyTransfer {
  transfer_id: string;
  from_member_id: string | null;
  to_member_id: string;
  property_id: string | null;
  units: number;
  transfer_fee: string;
  status: string; // completed | pending | cancelled
  created_at: string | null;
  // filled by the history list
  from_name?: string | null;
  to_name?: string | null;
  property_title?: string | null;
  completed_at?: string | null;
}

/** One line of the caller's family activity, whichever side they were on. */
export interface FamilyActivityItem {
  id: string;
  kind: "transfer" | "returns" | "member";
  /** out: the caller did it; in: it was done for the caller. */
  direction: "out" | "in" | "other";
  at: string | null;
  counterparty: string;
  from_name: string | null;
  property_id: string | null;
  property_title: string | null;
  units: number | null;
  amount: string | null;
  fee: string | null;
  status: string;
  completed_at: string | null;
  relationship: string | null;
}
export interface FamilyMembership {
  group_name: string;
  owner_name: string;
  relationship: string;
  since: string | null;
  is_verified: boolean;
}
export interface FamilyActivity {
  items: FamilyActivityItem[];
  memberships: FamilyMembership[];
}

export interface FamilySettings {
  reinvest_discount_pct: string;
  transfer_fee_pct: string;
}

export const familyApi = {
  getGroup(): Promise<FamilyGroup | null> {
    return apiRequest<FamilyGroup | null>("/api/v1/family/groups/me");
  },
  createGroup(name: string): Promise<FamilyGroup> {
    return apiRequest<FamilyGroup>("/api/v1/family/groups", { method: "POST", body: { name } });
  },
  addMember(input: MemberInput): Promise<FamilyMember> {
    return apiRequest<FamilyMember>("/api/v1/family/members", { method: "POST", body: input });
  },
  /** Edit a member's personal data (owner-scoped). Only provided fields change. */
  updateMember(memberId: string, input: Partial<MemberInput>): Promise<FamilyMember> {
    return apiRequest<FamilyMember>(`/api/v1/family/members/${memberId}`, {
      method: "PATCH",
      body: input,
    });
  },
  listMemberBankAccounts(memberId: string): Promise<MemberBankAccount[]> {
    return apiRequest<MemberBankAccount[]>(`/api/v1/family/members/${memberId}/bank-accounts`);
  },
  addMemberBankAccount(
    memberId: string,
    input: {
      bank_name: string;
      account_holder?: string;
      iban?: string;
      account_number?: string;
      swift_bic?: string;
      label?: string;
    },
  ): Promise<MemberBankAccount> {
    return apiRequest<MemberBankAccount>(`/api/v1/family/members/${memberId}/bank-accounts`, {
      method: "POST",
      body: input,
    });
  },
  deleteMemberBankAccount(memberId: string, accountId: string): Promise<void> {
    return apiRequest<void>(`/api/v1/family/members/${memberId}/bank-accounts/${accountId}`, {
      method: "DELETE",
    });
  },
  /** Allocate/transfer units member→member (real move when both are users; else pending). */
  transfer(
    input: { from_member_id: string; to_member_id: string; property_id: string; units: number },
    idempotencyKey: string,
  ): Promise<FamilyTransfer> {
    return apiRequest<FamilyTransfer>("/api/v1/family/transfers", {
      method: "POST",
      body: input,
      headers: { "Idempotency-Key": idempotencyKey },
    });
  },
  cancelTransfer(id: string): Promise<FamilyTransfer> {
    return apiRequest(`/api/v1/family/transfers/${id}/cancel`, { method: "POST" });
  },
  allocateReturns(
    input: { member_id: string; amount: number },
    idempotencyKey: string,
  ): Promise<{ member_id: string; amount: string; real?: boolean }> {
    return apiRequest("/api/v1/family/allocations", {
      method: "POST",
      body: input,
      headers: { "Idempotency-Key": idempotencyKey },
    });
  },
  /** Reinvest family returns at the family discount (effective price = unit_price×(1−d)). */
  reinvest(
    input: { property_id: string; amount: number },
    idempotencyKey: string,
  ): Promise<{ property_id: string; amount: string; effective_price?: string; units?: number }> {
    return apiRequest("/api/v1/family/reinvest", {
      method: "POST",
      body: input,
      headers: { "Idempotency-Key": idempotencyKey },
    });
  },
  listTransfers(): Promise<{ items: FamilyTransfer[]; total: number }> {
    return apiRequest("/api/v1/family/transfers");
  },
  /** Everything the family feature did with the caller, on either side (a member who only
   *  ever received has no group of their own: this is where they see it). */
  activity(): Promise<FamilyActivity> {
    return apiRequest<FamilyActivity>("/api/v1/family/activity");
  },
  settings(): Promise<FamilySettings> {
    return apiRequest<FamilySettings>("/api/v1/family/settings");
  },
};

// ---- Broker (Phase 11) ----
export interface BrokerReferralCode {
  code: string;
  share_link: string;
}

export interface BrokerDashboard {
  commission_rate: string; // the general rate, percent of the investment
  total_referrals: number;
  total_commission: string;
}

export interface BrokerReferralItem {
  referral_id: string;
  client_masked: string;
  created_at: string;
  commission_to_date: string;
}

export interface BrokerCommissionItem {
  id: string;
  // investment | installment_payment; before 2026-10-28: investment_platform_fee |
  // distribution_mgmt_fee (a share of the fee, not of the investment)
  revenue_event_type: string;
  revenue_amount: string;
  commission_rate: string;
  commission_amount: string;
  created_at: string;
}

/** What a broker earns on each property open for investment (client, 2026-10-28). */
export interface BrokerCommissionRates {
  general_rate: string;
  items: { property_id: string; title: string; slug: string | null; rate: string; own_rate: boolean }[];
}

export const brokerApi = {
  commissionRates(): Promise<BrokerCommissionRates> {
    return apiRequest<BrokerCommissionRates>("/api/v1/broker/commission-rates");
  },
  referralCode(): Promise<BrokerReferralCode> {
    return apiRequest<BrokerReferralCode>("/api/v1/broker/referral-code");
  },
  dashboard(): Promise<BrokerDashboard> {
    return apiRequest<BrokerDashboard>("/api/v1/broker/dashboard");
  },
  referrals(): Promise<{ items: BrokerReferralItem[]; total: number }> {
    return apiRequest("/api/v1/broker/referrals");
  },
  commissions(): Promise<{ items: BrokerCommissionItem[]; total: number }> {
    return apiRequest("/api/v1/broker/commissions");
  },
  /** The broker's "Listings & Referrals" rows: invited clients and introduced properties/projects. */
  leads(): Promise<{ items: BrokerLead[]; total: number }> {
    return apiRequest("/api/v1/broker/leads");
  },
  /** Invite a client by email: they get the broker's share link and join through it. */
  inviteClient(input: { name: string; email: string; phone?: string; notes?: string }): Promise<BrokerLead> {
    return apiRequest<BrokerLead>("/api/v1/broker/leads/client", { method: "POST", body: input });
  },
  /** Introduce a property (ready) or a project (off-plan) with the owner contact + documents. */
  introduceListing(
    kind: "property" | "project",
    fields: Record<string, string>,
    files: File[],
  ): Promise<BrokerLead> {
    const fd = new FormData();
    fd.append("kind", kind);
    fd.append("fields", JSON.stringify(fields));
    for (const f of files) fd.append("files", f, f.name);
    return apiRequest<BrokerLead>("/api/v1/broker/leads/listing", { method: "POST", body: fd });
  },
  cancelLead(id: string): Promise<BrokerLead> {
    return apiRequest<BrokerLead>(`/api/v1/broker/leads/${id}/cancel`, { method: "POST" });
  },
};

export interface BrokerLead {
  id: string;
  kind: "client" | "property" | "project";
  /** client: invited | joined | cancelled; property/project: new | contacted | listed | declined | withdrawn */
  status: string;
  name: string;
  email: string | null;
  phone: string | null;
  details: Record<string, string>;
  documents: string[];
  admin_note: string | null;
  property_id: string | null;
  created_at: string | null;
  updated_at: string | null;
}

// ---- Notifications (Phase 12) ----
export interface NotificationItem {
  id: string;
  type: string;
  title: string;
  message: string;
  read: boolean;
  created_at: string;
}

export interface NotificationPreferences {
  email_investment_updates: boolean;
  email_returns: boolean;
  email_security_alerts: boolean;
  email_new_properties: boolean;
  /** Emails of messages the platform team sends to a whole group (a direct message is always emailed). */
  email_announcements: boolean;
}

export const notificationApi = {
  list(unreadOnly = false): Promise<{ items: NotificationItem[]; total: number; unread_count: number }> {
    return apiRequest(`/api/v1/notifications?unread_only=${unreadOnly}`);
  },
  unreadCount(): Promise<{ count: number }> {
    return apiRequest("/api/v1/notifications/unread-count");
  },
  markRead(id: string): Promise<{ ok: boolean }> {
    return apiRequest(`/api/v1/notifications/${id}/read`, { method: "POST" });
  },
  markAllRead(): Promise<{ marked: number }> {
    return apiRequest("/api/v1/notifications/read-all", { method: "POST" });
  },
  getPreferences(): Promise<NotificationPreferences> {
    return apiRequest<NotificationPreferences>("/api/v1/notifications/preferences");
  },
  updatePreferences(prefs: Partial<NotificationPreferences>): Promise<NotificationPreferences> {
    return apiRequest<NotificationPreferences>("/api/v1/notifications/preferences", {
      method: "PUT",
      body: prefs,
    });
  },
};

/** A message from the platform team, written in the admin panel (client, 2026-10-28). */
export interface InboxMessage {
  id: string;
  subject: string;
  preview: string;
  read: boolean;
  created_at: string;
  body?: string | null;
}

export const messagesApi = {
  list(): Promise<{ items: InboxMessage[]; unread: number }> {
    return apiRequest("/api/v1/messages");
  },
  /** One of the caller's messages; opening it marks it read. */
  get(id: string): Promise<InboxMessage> {
    return apiRequest(`/api/v1/messages/${encodeURIComponent(id)}`);
  },
  readAll(): Promise<{ marked: number }> {
    return apiRequest("/api/v1/messages/read-all", { method: "POST" });
  },
};
