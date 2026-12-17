/** The pieces the records sections share: names in the reader's language, the words for the
 * values the server sends, filters, CSV downloads, a record's documents and its history. */
import { FormEvent, ReactNode, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Eye, FileUp, History as HistoryIcon } from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { saveBlob } from "@/lib/certificates";
import { ccBlob, EXPORT_QUEUED } from "@/lib/controlApi";
import { ApiError } from "@/lib/api";
import { currentLanguage } from "@/lib/i18n/language";
import {
  recordsApi,
  type CcFile,
  type HistoryEntry,
  type ListKind,
  type Named,
  type Query,
  type Section,
} from "@/lib/recordsApi";
import { day, errorText } from "../fileFormat";

export const NONE = "none";

/** The records lists and settings (platforms, entities, categories, staff, document types). */
export function useSetup() {
  return useQuery({
    queryKey: ["cc", "records", "setup"],
    queryFn: recordsApi.setup,
    staleTime: 60_000,
  });
}

/** A list entry's name in the reader's language (Arabic when it has one). */
export function nm(n: Pick<Named, "name" | "name_ar"> | null | undefined): string {
  if (!n) return "—";
  return currentLanguage() === "ar" && n.name_ar ? n.name_ar : n.name;
}

/** A name or a person's text as written: never run through the translation layer. */
export function Name({ children }: { children: ReactNode }) {
  return <bdi translate="no">{children ?? "—"}</bdi>;
}

/** The words for the codes the records sections send. */
export const WORD: Record<string, string> = {
  // expense states
  draft: "Draft",
  in_review: "In review",
  approved: "Approved",
  partly_paid: "Partly paid",
  paid: "Paid",
  rejected: "Rejected",
  cancelled: "Cancelled",
  // fees
  fee: "Fee",
  refund: "Refund",
  adjustment: "Adjustment",
  reversal: "Reversal",
  unpaid: "Unpaid",
  deducted: "Deducted at source",
  platform: "Platform",
  investor: "Investor",
  owner: "Owner",
  shared: "Shared",
  manual: "Entered by hand",
  file: "Imported file",
  stripe: "Stripe",
  nowpayments: "NOWPayments",
  sumsub_estimate: "Sumsub estimate",
  renewal: "Renewal",
  template: "Recurring expense",
  transaction: "Per transaction",
  verification: "Per verification",
  usage: "By usage",
  monthly: "Monthly",
  quarterly: "Quarterly",
  yearly: "Yearly",
  one_time: "One time",
  free: "Free",
  month: "Every month",
  quarter: "Every quarter",
  year: "Every year",
  // assets
  critical: "Critical",
  high: "High",
  medium: "Medium",
  low: "Low",
  active: "Active",
  due: "Renewal due",
  overdue: "Overdue",
  suspended: "Suspended",
  upcoming: "Upcoming",
  done: "Done",
  // rights
  ownership: "Ownership",
  licence: "Licence",
  subscription: "Subscription",
  account_admin: "Account administration",
  expired: "Expired",
  ended: "Ended",
  not_sent: "Not sent for review",
  pending: "Waiting for review",
  verified: "Verified",
  issues: "Issues found",
  yes: "Yes",
  no: "No",
  limited: "Limited",
  unknown: "Not known",
  missing: "Missing",
  not_needed: "No review needed",
  website: "Website",
  app: "Mobile app",
  source_code: "Source code",
  smart_contract: "Smart contract",
  database: "Database",
  design: "Design",
  content: "Content",
  trademark: "Trademark",
  domain: "Domain",
  hosting: "Hosting",
  email: "Email",
  cloud: "Cloud service",
  software: "Software",
  ai_service: "AI service",
  certificate: "Certificate",
  // revenue kinds
  purchase_fee: "Purchase fees",
  installment_fee: "Installment fees",
  secondary_market_fee: "Secondary market fees",
  liquidity_fee: "Liquidity provider fees",
  transfer_fee: "Transfer fees",
  gift_fee: "Gift fees",
  family_transfer_fee: "Family transfer fees",
  withdrawal_fee: "Withdrawal fees",
  management_fee: "Management fees",
  other_fee: "Other fees",
  accrual: "Accrual basis",
  cash: "Cash basis",
};
export const w = (code: string | null | undefined) =>
  code ? (WORD[code] ?? code.replace(/_/g, " ")) : "—";

/** Document types, by the words the server's codes stand for. */
export const DOC_WORD: Record<string, string> = {
  invoice: "Invoice",
  receipt: "Receipt",
  contract: "Contract",
  transfer_proof: "Transfer proof",
  purchase_order: "Purchase order",
  payment_proof: "Payment proof",
  provider_statement: "Provider statement",
  refund_note: "Refund note",
  price_agreement: "Price agreement",
  licence: "Licence",
  technical_document: "Technical document",
  backup_report: "Backup report",
  renewal_confirmation: "Renewal confirmation",
  cancellation_proof: "Cancellation proof",
  development_contract: "Development contract",
  rights_assignment: "Rights assignment",
  handover_minutes: "Handover minutes",
  licence_agreement: "Licence agreement",
  maintenance_agreement: "Maintenance agreement",
  registration_certificate: "Registration certificate",
  account_transfer_proof: "Account transfer proof",
  correspondence: "Correspondence",
  other: "Other",
};
export const docWord = (code: string) => DOC_WORD[code] ?? code.replace(/_/g, " ");

const TONE: Record<string, string> = {
  paid: "bg-emerald-100 text-emerald-800",
  approved: "bg-emerald-100 text-emerald-800",
  verified: "bg-emerald-100 text-emerald-800",
  active: "bg-emerald-100 text-emerald-800",
  done: "bg-emerald-100 text-emerald-800",
  partly_paid: "bg-sky-100 text-sky-800",
  in_review: "bg-amber-100 text-amber-800",
  pending: "bg-amber-100 text-amber-800",
  due: "bg-amber-100 text-amber-800",
  upcoming: "bg-sky-100 text-sky-800",
  overdue: "bg-red-100 text-red-800",
  rejected: "bg-red-100 text-red-800",
  issues: "bg-red-100 text-red-800",
  expired: "bg-red-100 text-red-800",
  missing: "bg-red-100 text-red-800",
  critical: "bg-red-100 text-red-800",
  high: "bg-orange-100 text-orange-800",
};

/** A state as a small coloured label (the word says it too, so colour is never alone). */
export function StateBadge({ code }: { code: string | null | undefined }) {
  return (
    <Badge variant="outline" className={`whitespace-nowrap border-0 ${TONE[code ?? ""] ?? "bg-muted"}`}>
      {w(code)}
    </Badge>
  );
}

/** Dropdown over one of the Control Center's lists, or any options. */
export function Choose({
  id,
  label,
  value,
  onChange,
  options,
  all,
  none,
  className = "w-44",
}: {
  id: string;
  label: string;
  value: string | undefined;
  onChange: (v: string | undefined) => void;
  options: { value: string; label: string }[];
  /** the empty choice means "every one" (a filter) */
  all?: boolean;
  /** the empty choice means "none" (a form field) */
  none?: boolean;
  className?: string;
}) {
  const empty = all ? "All" : none ? "None" : undefined;
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>{label}</Label>
      <Select
        value={value ?? NONE}
        onValueChange={(v) => onChange(v === NONE ? undefined : v)}
      >
        <SelectTrigger id={id} className={`h-9 ${className}`}>
          <SelectValue placeholder="Choose" />
        </SelectTrigger>
        <SelectContent>
          {empty && <SelectItem value={NONE}>{empty}</SelectItem>}
          {options.map((o) => (
            <SelectItem key={o.value} value={o.value}>
              {o.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

/** The options of one of the lists kept under Records setup (active entries only). */
export function useListOptions(kind: ListKind) {
  const setup = useSetup();
  return (setup.data?.lists[kind] ?? [])
    .filter((e) => e.active)
    .map((e) => ({ value: e.id, label: nm(e) }));
}

export function usePeopleOptions() {
  const setup = useSetup();
  return (setup.data?.people ?? []).map((p) => ({
    value: p.id,
    label: p.name && p.name !== "Staff" ? `${p.name} (${p.email})` : (p.email ?? p.id),
  }));
}

/** Codes as dropdown options, by their words. */
export const codes = (list: readonly string[], words = WORD) =>
  list.map((c) => ({ value: c, label: words[c] ?? c }));

/** A labelled input. */
export function Field({
  id,
  label,
  value,
  onChange,
  type = "text",
  placeholder,
  className = "w-44",
  required,
}: {
  id: string;
  label: string;
  value: string | undefined;
  onChange: (v: string) => void;
  type?: string;
  placeholder?: string;
  className?: string;
  required?: boolean;
}) {
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        type={type}
        value={value ?? ""}
        placeholder={placeholder}
        required={required}
        onChange={(e) => onChange(e.target.value)}
        className={`h-9 ${className}`}
        dir={type === "date" || type === "number" ? "ltr" : undefined}
      />
    </div>
  );
}

export function LongField({
  id,
  label,
  value,
  onChange,
}: {
  id: string;
  label: string;
  value: string | undefined;
  onChange: (v: string) => void;
}) {
  return (
    <div className="space-y-1 sm:col-span-2">
      <Label htmlFor={id}>{label}</Label>
      <Textarea id={id} value={value ?? ""} onChange={(e) => onChange(e.target.value)} rows={3} />
    </div>
  );
}

/** From / to dates for a list (empty: the server's default period). */
export function Period({ q, set }: { q: Query; set: (k: string, v: string | undefined) => void }) {
  return (
    <>
      <Field id="from" label="From" type="date" value={q.start} onChange={(v) => set("start", v || undefined)} />
      <Field id="to" label="To" type="date" value={q.end} onChange={(v) => set("end", v || undefined)} />
    </>
  );
}

/** Downloads a records list as CSV (a long one is prepared under Downloads). */
export function CsvButton({ path, q = {}, name, label = "Download CSV" }: { path: string; q?: Query; name: string; label?: string }) {
  const [busy, setBusy] = useState(false);
  return (
    <Button
      variant="outline"
      size="sm"
      disabled={busy}
      onClick={async () => {
        setBusy(true);
        try {
          saveBlob(await ccBlob(recordsApi.csvPath(path, q)), name);
        } catch (e) {
          if (!(e instanceof ApiError && e.code === EXPORT_QUEUED)) toast.error(errorText(e));
        } finally {
          setBusy(false);
        }
      }}
    >
      <Download className="h-4 w-4 me-1" aria-hidden="true" />
      {label}
    </Button>
  );
}

/** A mutation that reports its error and refreshes the records data when it succeeds. */
export function useAct<A, R>(fn: (a: A) => Promise<R>, done?: (r: R) => void, ok?: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["cc", "records"] });
      if (ok) toast.success(ok);
      done?.(r);
    },
    onError: (e) => toast.error(errorText(e)),
  });
}

/** A dialog with a form; the submit button runs ``onSubmit``. */
export function FormDialog({
  open,
  onOpenChange,
  title,
  children,
  onSubmit,
  busy,
  submit = "Save",
  wide,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  title: string;
  children: ReactNode;
  onSubmit: () => void;
  busy?: boolean;
  submit?: string;
  wide?: boolean;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className={wide ? "max-w-3xl max-h-[90vh] overflow-y-auto" : "max-w-lg"}>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
        </DialogHeader>
        <form
          className="space-y-4"
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            onSubmit();
          }}
        >
          <div className="grid gap-3 sm:grid-cols-2">{children}</div>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Close
            </Button>
            <Button type="submit" disabled={busy}>
              {submit}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Asks for a reason (or a note) before a step that needs one. */
export function ReasonDialog({
  open,
  onOpenChange,
  title,
  label = "Reason",
  required = true,
  onSubmit,
  busy,
  submit,
  maxLength,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  title: string;
  label?: string;
  required?: boolean;
  onSubmit: (reason: string) => void;
  busy?: boolean;
  submit?: string;
  /** the server's limit for this reason */
  maxLength?: number;
}) {
  const [reason, setReason] = useState("");
  return (
    <FormDialog
      open={open}
      onOpenChange={onOpenChange}
      title={title}
      busy={busy || (required && !reason.trim())}
      submit={submit}
      onSubmit={() => onSubmit(reason.trim())}
    >
      <div className="space-y-1 sm:col-span-2">
        <Label htmlFor="reason">{label}</Label>
        <Textarea id="reason" value={reason} maxLength={maxLength} onChange={(e) => setReason(e.target.value)} rows={3} />
      </div>
    </FormDialog>
  );
}

/** A block of a record's file, with a heading and optional actions. */
export function Block({ title, actions, children }: { title: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="rounded-xl border bg-card p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">{title}</h2>
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </div>
      {children}
    </section>
  );
}

/** Label / value pairs of a record. */
export function Facts({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-3">
      {items.map(([k, v]) => (
        <div key={k}>
          <dt className="text-xs text-muted-foreground">{k}</dt>
          <dd className="text-sm break-words">{v === null || v === undefined || v === "" ? "—" : v}</dd>
        </div>
      ))}
    </dl>
  );
}

const size = (n: number) =>
  n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1048576).toFixed(1)} MB`;

async function openPreview(f: CcFile) {
  try {
    const blob = await recordsApi.preview(f.id);
    const url = URL.createObjectURL(blob);
    window.open(url, "_blank", "noopener");
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  } catch (e) {
    toast.error(errorText(e));
  }
}

async function download(f: CcFile) {
  try {
    saveBlob(await recordsApi.download(f.id), f.filename);
  } catch (e) {
    toast.error(errorText(e));
  }
}

/**
 * A record's documents: every version, upload (a new document or a new version of one),
 * preview, download, and review for the sections whose documents are approved by a person.
 * The server refuses what the role may not do; the buttons only follow what it allows.
 */
export function Documents({
  section,
  recordId,
  files,
  canUpload,
  canPreview,
  canDownload,
  canReview,
  title = "Documents",
  payments,
}: {
  section: Section;
  recordId: string;
  files: CcFile[];
  canUpload: boolean;
  canPreview: boolean;
  canDownload: boolean;
  canReview?: boolean;
  title?: string;
  /** an expense's payments, so a proof can be filed against one */
  payments?: { id: string; label: string }[];
}) {
  const setup = useSetup();
  const types = setup.data?.doc_types[section] ?? ["other"];
  const [open, setOpen] = useState(false);
  const [replaces, setReplaces] = useState<CcFile | null>(null);
  const [reviewing, setReviewing] = useState<CcFile | null>(null);
  const current = files.filter((f) => f.is_current);
  const older = (f: CcFile) => files.filter((o) => o.doc_group === f.doc_group && !o.is_current);
  return (
    <Block
      title={title}
      actions={
        canUpload && (
          <Button size="sm" onClick={() => (setReplaces(null), setOpen(true))}>
            <FileUp className="h-4 w-4 me-1" aria-hidden="true" />
            Upload a document
          </Button>
        )
      }
    >
      {current.length === 0 ? (
        <p className="text-sm text-muted-foreground">No documents yet.</p>
      ) : (
        <ul className="divide-y">
          {current.map((f) => (
            <li key={f.id} className="py-2 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{docWord(f.doc_type)}</span>
                <span className="text-xs text-muted-foreground" dir="ltr">
                  {f.ref} · v{f.version} · {size(f.size)}
                </span>
                {f.review_status !== "not_needed" && <StateBadge code={f.review_status} />}
                {f.expires_on && (
                  <span className="text-xs text-muted-foreground">
                    <span>Expires</span> {day(f.expires_on)}
                  </span>
                )}
              </div>
              <div className="text-sm">
                <Name>{f.title || f.filename}</Name>
                {f.doc_number && (
                  <span className="text-muted-foreground" dir="ltr">
                    {" "}
                    · {f.doc_number}
                  </span>
                )}
              </div>
              <div className="text-xs text-muted-foreground">
                <span>Uploaded</span> {day(f.uploaded_at)} · <Name>{f.uploaded_by?.email}</Name>
                {f.review_note && (
                  <>
                    {" "}
                    · <Name>{f.review_note}</Name>
                  </>
                )}
              </div>
              <div className="flex flex-wrap gap-2 pt-1">
                {canPreview && f.previewable && (
                  <Button size="sm" variant="outline" onClick={() => openPreview(f)}>
                    <Eye className="h-4 w-4 me-1" aria-hidden="true" />
                    View
                  </Button>
                )}
                {canDownload && (
                  <Button size="sm" variant="outline" onClick={() => download(f)}>
                    <Download className="h-4 w-4 me-1" aria-hidden="true" />
                    Download
                  </Button>
                )}
                {canUpload && (
                  <Button size="sm" variant="ghost" onClick={() => (setReplaces(f), setOpen(true))}>
                    New version
                  </Button>
                )}
                {canReview && f.review_status === "pending" && (
                  <Button size="sm" variant="ghost" onClick={() => setReviewing(f)}>
                    Review
                  </Button>
                )}
              </div>
              {older(f).length > 0 && (
                <details className="text-xs text-muted-foreground">
                  <summary className="cursor-pointer">Earlier versions</summary>
                  <ul className="ps-4 pt-1 space-y-1">
                    {older(f).map((o) => (
                      <li key={o.id} className="flex flex-wrap items-center gap-2">
                        <span dir="ltr">v{o.version}</span>
                        <Name>{o.filename}</Name>
                        <span>{day(o.uploaded_at)}</span>
                        {canDownload && (
                          <button type="button" className="underline" onClick={() => download(o)}>
                            Download
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </li>
          ))}
        </ul>
      )}
      {open && (
        <UploadDialog
          section={section}
          recordId={recordId}
          types={types}
          replaces={replaces}
          payments={payments}
          onClose={() => setOpen(false)}
        />
      )}
      {reviewing && <ReviewDialog file={reviewing} onClose={() => setReviewing(null)} />}
    </Block>
  );
}

function UploadDialog({
  section,
  recordId,
  types,
  replaces,
  payments,
  onClose,
}: {
  section: Section;
  recordId: string;
  types: string[];
  replaces: CcFile | null;
  payments?: { id: string; label: string }[];
  onClose: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [m, setM] = useState<Record<string, string | undefined>>({
    doc_type: replaces?.doc_type ?? types[0],
  });
  const set = (k: string) => (v: string | undefined) => setM((p) => ({ ...p, [k]: v }));
  const up = useAct(
    () =>
      recordsApi.upload(section, recordId, file as File, {
        ...m,
        replaces: replaces?.id,
      }),
    onClose,
    "The document is saved.",
  );
  return (
    <FormDialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={replaces ? "Upload a new version" : "Upload a document"}
      submit="Upload"
      busy={up.isPending || !file}
      onSubmit={() => up.mutate(undefined)}
    >
      <div className="space-y-1 sm:col-span-2">
        <Label htmlFor="doc-file">File</Label>
        <Input
          id="doc-file"
          ref={input}
          type="file"
          accept=".pdf,.jpg,.jpeg,.png,.webp,.docx,.xlsx,.pptx,.csv,.txt"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
        />
        <p className="text-xs text-muted-foreground">PDF, image, Word, Excel, PowerPoint, CSV or text, up to 25 MB.</p>
      </div>
      {!replaces && (
        <Choose
          id="doc-type"
          label="Document type"
          value={m.doc_type}
          onChange={set("doc_type")}
          options={types.map((t) => ({ value: t, label: docWord(t) }))}
          className="w-full"
        />
      )}
      <Field id="doc-title" label="Title" value={m.title} onChange={set("title")} className="w-full" />
      <Field id="doc-number" label="Document number" value={m.doc_number} onChange={set("doc_number")} className="w-full" />
      <Field id="doc-date" label="Document date" type="date" value={m.doc_date} onChange={set("doc_date")} className="w-full" />
      <Field id="doc-expires" label="Expires on" type="date" value={m.expires_on} onChange={set("expires_on")} className="w-full" />
      {payments && payments.length > 0 && (
        <Choose
          id="doc-payment"
          label="For the payment"
          value={m.payment_id}
          onChange={set("payment_id")}
          options={payments.map((p) => ({ value: p.id, label: p.label }))}
          none
          className="w-full"
        />
      )}
      <LongField id="doc-note" label="Note" value={m.note} onChange={set("note")} />
    </FormDialog>
  );
}

function ReviewDialog({ file, onClose }: { file: CcFile; onClose: () => void }) {
  const [decision, setDecision] = useState<"approved" | "rejected">("approved");
  const [note, setNote] = useState("");
  const act = useAct(
    () => recordsApi.reviewFile(file.id, { decision, note: note.trim() || undefined }),
    onClose,
    "The review is recorded.",
  );
  return (
    <FormDialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Review the document"
      submit="Record the review"
      busy={act.isPending || (decision === "rejected" && !note.trim())}
      onSubmit={() => act.mutate(undefined)}
    >
      <Choose
        id="rev-decision"
        label="Decision"
        value={decision}
        onChange={(v) => setDecision((v as "approved" | "rejected") ?? "approved")}
        options={[
          { value: "approved", label: "Approved" },
          { value: "rejected", label: "Rejected" },
        ]}
        className="w-full"
      />
      <LongField id="rev-note" label="Note (needed when rejected)" value={note} onChange={setNote} />
    </FormDialog>
  );
}

const ACTION_WORD: Record<string, string> = {
  created: "Created",
  updated: "Changed",
  submitted: "Sent for approval",
  approved: "Approved",
  rejected: "Rejected",
  cancelled: "Cancelled",
  returned_to_draft: "Returned to draft",
  payment_added: "Payment recorded",
  payment_reversed: "Payment reversed",
  recorded: "Recorded",
  voided: "Voided",
  posted: "Posted to an expense",
  renewal_done: "Renewal done",
  renewal_cancelled: "Renewal cancelled",
  renewal_updated: "Renewal changed",
  sent_for_review: "Sent for review",
  reviewed: "Review recorded",
  secret_ref_viewed: "Access reference viewed",
  changed: "Changed",
  status_changed: "Status changed",
  prefilled: "Added to fill in",
  corrected: "Corrected after approval",
  paid: "Paid in full",
  template_saved: "Recurring template saved",
  to_draft: "Returned to draft",
  estimated: "Estimated",
  imported: "Imported from a file",
  file_downloaded: "Document downloaded",
  file_uploaded: "Document uploaded",
  fx_rate_added: "Exchange rate added",
  entry_added: "List entry added",
  entry_changed: "List entry changed",
  package_downloaded: "Documents package downloaded",
  provider_added: "Provider added",
  provider_changed: "Provider changed",
  rate_added: "Agreed price added",
  settings_changed: "Settings changed",
  renewal_changed: "Renewal changed",
  review_requested: "Sent for review",
};

/** cc.expense_payment_added → "Payment recorded" (the last words of the audited action). */
function actionWord(action: string): string {
  const tail = action.replace(/^cc\./, "");
  const hit = Object.keys(ACTION_WORD)
    .sort((a, b) => b.length - a.length)
    .find((k) => tail.endsWith(k));
  return hit ? ACTION_WORD[hit] : tail.replace(/_/g, " ");
}

/** What changed between two snapshots, as "field: old → new". */
function changes(h: HistoryEntry): string[] {
  if (!h.before || !h.after) return [];
  const out: string[] = [];
  for (const k of Object.keys(h.after)) {
    const a = JSON.stringify(h.before[k] ?? null);
    const b = JSON.stringify(h.after[k] ?? null);
    if (a !== b) out.push(`${k}: ${a} → ${b}`);
  }
  return out;
}

/** A record's history, newest first. */
export function HistoryList({ items }: { items: HistoryEntry[] }) {
  const rows = [...items].reverse();
  return (
    <Block title="History">
      {rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nothing recorded yet.</p>
      ) : (
        <ol className="space-y-2">
          {rows.map((h, i) => (
            <li key={`${h.at}-${i}`} className="text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <HistoryIcon className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
                <span className="font-medium">{actionWord(h.action)}</span>
                <span className="text-muted-foreground">{day(h.at)}</span>
                <span className="text-muted-foreground">
                  <Name>{h.by}</Name>
                </span>
              </div>
              {changes(h).length > 0 && (
                <ul className="ps-6 text-xs text-muted-foreground" dir="ltr" translate="no">
                  {changes(h).map((c) => (
                    <li key={c} className="break-all">
                      {c}
                    </li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ol>
      )}
    </Block>
  );
}

/** The first day of this month and today (a records list's default period). */
export function thisMonth(): { start: string; end: string } {
  const now = new Date();
  const p = (n: number) => String(n).padStart(2, "0");
  return {
    start: `${now.getFullYear()}-${p(now.getMonth() + 1)}-01`,
    end: `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`,
  };
}

/** An amount with its currency, kept left to right inside Arabic text. */
export function Amount({ v, currency }: { v: string | null | undefined; currency: string }) {
  if (v === null || v === undefined) return <span>—</span>;
  const n = Number(v);
  return (
    <span dir="ltr" className="whitespace-nowrap tabular-nums">
      {n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} {currency}
    </span>
  );
}

/** A USD amount (or "no rate yet" when the record has no exchange rate). */
export function Usd({ v }: { v: string | null | undefined }) {
  if (v === null || v === undefined) return <span className="text-amber-700">No rate yet</span>;
  const n = Number(v);
  return (
    <span dir="ltr" className="whitespace-nowrap tabular-nums">
      {n < 0 ? "-" : ""}${Math.abs(n).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
    </span>
  );
}

/** Whether the role views / acts / approves in an area (from /cc/me). */
export type AreaRights = { access: string; export: boolean; approve?: boolean; preview?: boolean; limit?: string | null };
export const views = (r: AreaRights | undefined) => (r?.access ?? "none") !== "none";
export const acts = (r: AreaRights | undefined) => r?.access === "act";
