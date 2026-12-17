/** Ownership and rights (RGT-1 … RGT-10): who owns or may use each platform, asset and account,
 * the documents that prove it and how complete they are, a reviewer's check, and a package of the
 * documents for a buyer, a lawyer or an investor. */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { FileArchive, Plus } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { saveBlob } from "@/lib/certificates";
import type { CcMe } from "@/lib/controlApi";
import { recordsApi, type CcFile, type Query, type RightFile } from "@/lib/recordsApi";
import { day, errorText } from "../fileFormat";
import { Figure, State, Table } from "../fileParts";
import { PageHero } from "../PageHero";
import {
  acts,
  Block,
  Choose,
  codes,
  CsvButton,
  docWord,
  Documents,
  Facts,
  Field,
  FormDialog,
  HistoryList,
  LongField,
  Name,
  nm,
  StateBadge,
  useAct,
  useListOptions,
  usePeopleOptions,
  views,
  w,
} from "./common";

const SUBJECTS = [
  "platform",
  "website",
  "app",
  "source_code",
  "smart_contract",
  "database",
  "design",
  "content",
  "trademark",
  "domain",
  "hosting",
  "email",
  "cloud",
  "software",
  "ai_service",
  "certificate",
  "licence",
  "subscription",
];
const TYPES = ["ownership", "licence", "subscription", "account_admin"];
const STATUSES = ["draft", "active", "expired", "ended"];
const YES_NO = ["yes", "no", "limited", "unknown"];
const REVIEW = ["not_sent", "pending", "verified", "issues"];
const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

export function RightsPage({ me }: { me: CcMe }) {
  const [q, setQ] = useState<Query>({});
  const set = (k: string, v: string | undefined) => setQ((p) => ({ ...p, [k]: v }));
  const [adding, setAdding] = useState(false);
  const overview = useQuery({ queryKey: ["cc", "records", "rights-overview"], queryFn: recordsApi.rightsOverview });
  const data = useQuery({ queryKey: ["cc", "records", "rights", q], queryFn: () => recordsApi.rights(q) });
  const o = overview.data;
  return (
    <div className="space-y-6">
      <PageHero>
        <h1 className="text-2xl font-bold">Ownership and rights</h1>
        <p className="text-sm opacity-90">
          Who owns or may use each platform, asset and account, on what terms, and the documents
          that prove it. A right counts as complete when each needed document is approved.
        </p>
      </PageHero>
      {o && (
        <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
          <Figure label="Rights" value={o.rights} />
          <Figure label="Complete" value={o.complete} />
          <Figure label="Missing a document" value={o.missing_documents} />
          <Figure label="Documents waiting for review" value={o.waiting_document_review} />
          <Figure label="Expired" value={o.expired} />
          <Figure label={`Expiring within ${o.window_days} days`} value={o.expiring_soon} />
        </div>
      )}
      <div className="flex flex-wrap items-end gap-3">
        <Choose id="r-subject" label="Subject" value={q.subject} onChange={(v) => set("subject", v)} options={codes(SUBJECTS)} all />
        <Choose id="r-type" label="Kind of right" value={q.right_type} onChange={(v) => set("right_type", v)} options={codes(TYPES)} all />
        <Choose id="r-status" label="Status" value={q.status} onChange={(v) => set("status", v)} options={codes(STATUSES)} all />
        <Choose id="r-review" label="Review" value={q.review} onChange={(v) => set("review", v)} options={codes(REVIEW)} all />
        <Choose id="r-complete" label="Documents complete" value={q.complete} onChange={(v) => set("complete", v)} options={codes(["yes", "no"])} all />
        <Field id="r-q" label="Search" value={q.q} onChange={(v) => set("q", v || undefined)} placeholder="Title, holder, document number" className="w-56" />
      </div>
      <div className="flex flex-wrap gap-2">
        {acts(me.areas.rights) && (
          <Button size="sm" onClick={() => setAdding(true)}>
            <Plus className="h-4 w-4 me-1" aria-hidden="true" />
            New right
          </Button>
        )}
        {me.areas.rights?.export && <CsvButton path="/rights/export.csv" q={q} name="rights-statement.csv" label="Statement (CSV)" />}
      </div>
      <State q={data} empty={data.data?.rows.length === 0} />
      {data.data && data.data.rows.length > 0 && (
        <Table head={["Reference", "Title", "Subject", "Kind", "Holder", "Expires", "Documents", "Review", "Status"]}>
          {data.data.rows.map((r) => (
            <tr key={r.id} className={row}>
              <td className={cell}>
                <Link to={`/control-center/records/rights/${r.id}`} className="font-medium hover:underline" dir="ltr">
                  {r.ref}
                </Link>
              </td>
              <td className={cell}>
                <Name>{r.title}</Name>
                {r.asset && (
                  <div className="text-xs text-muted-foreground">
                    <Name>{r.asset.name}</Name>
                  </div>
                )}
              </td>
              <td className={cell}>{w(r.subject_type)}</td>
              <td className={cell}>{w(r.right_type)}</td>
              <td className={cell}>
                <Name>{r.holder}</Name>
              </td>
              <td className={`${cell} whitespace-nowrap`}>{day(r.expires_on)}</td>
              <td className={cell}>
                <span dir="ltr">{`${r.completeness.done}/${r.completeness.of}`}</span>
                {r.completeness.complete ? null : <div className="text-xs text-amber-700">Incomplete</div>}
              </td>
              <td className={cell}>
                <StateBadge code={r.review_status} />
              </td>
              <td className={cell}>
                <StateBadge code={r.shown_status} />
              </td>
            </tr>
          ))}
        </Table>
      )}
      {adding && <RightForm onClose={() => setAdding(false)} />}
    </div>
  );
}

const TEXT_FIELDS: [string, string][] = [
  ["holder", "Holder (owner or licensee)"],
  ["contracting_party", "Other party to the contract"],
  ["delegate", "Delegate or administrator"],
  ["document_no", "Document number"],
  ["document_version", "Document version"],
  ["term", "Term"],
  ["repository", "Code repository"],
  ["code_version", "Code version handed over"],
  ["backup_location", "Backup location"],
  ["backup_custodian", "Backup custodian"],
  ["handover_ref", "Handover reference"],
];
const LONG_FIELDS: [string, string][] = [
  ["description", "Description"],
  ["scope", "Scope of the right"],
  ["restrictions", "Restrictions"],
  ["obligations", "Obligations"],
  ["third_party", "Third-party components and their licences"],
  ["notes", "Notes"],
];

function RightForm({ onClose, right }: { onClose: () => void; right?: RightFile }) {
  const platforms = useListOptions("platform");
  const people = usePeopleOptions();
  const assets = useQuery({ queryKey: ["cc", "records", "assets", {}], queryFn: () => recordsApi.assets({}) });
  const providers = useQuery({ queryKey: ["cc", "records", "providers"], queryFn: recordsApi.providers, retry: false });
  const [f, setF] = useState<Record<string, string | undefined>>(() => {
    if (!right) return { subject_type: "platform", right_type: "ownership", status: "active", may_modify: "unknown", may_operate: "unknown", may_transfer: "unknown" };
    const out: Record<string, string | undefined> = {};
    for (const [k] of [...TEXT_FIELDS, ...LONG_FIELDS, ["title"], ["subject_type"], ["right_type"], ["status"], ["may_modify"], ["may_operate"], ["may_transfer"], ["document_date"], ["starts_on"], ["expires_on"], ["renews_on"]]) {
      const v = right[k as keyof RightFile];
      out[k] = v === null || v === undefined ? undefined : String(v);
    }
    out.asset_id = right.asset?.id;
    out.provider_id = right.provider?.id;
    out.platform_id = right.platform?.id;
    out.responsible_id = right.responsible?.id;
    return out;
  });
  const set = (k: string) => (v: string | undefined) => setF((p) => ({ ...p, [k]: v || undefined }));
  const save = useAct(
    () => (right ? recordsApi.updateRight(right.id, f) : recordsApi.addRight(f)),
    onClose,
    "The right is saved.",
  );
  return (
    <FormDialog
      open
      wide
      onOpenChange={(o) => !o && onClose()}
      title={right ? `Edit ${right.ref}` : "New right"}
      busy={save.isPending}
      onSubmit={() => save.mutate(undefined)}
    >
      <Field id="rf-title" label="Title" value={f.title} onChange={set("title")} className="w-full" required />
      <Choose id="rf-subject" label="Subject" value={f.subject_type} onChange={set("subject_type")} options={codes(SUBJECTS)} className="w-full" />
      <Choose id="rf-type" label="Kind of right" value={f.right_type} onChange={set("right_type")} options={codes(TYPES)} className="w-full" />
      <Choose id="rf-status" label="Status" value={f.status} onChange={set("status")} options={codes(STATUSES)} className="w-full" />
      <Choose
        id="rf-asset"
        label="Technical asset"
        value={f.asset_id}
        onChange={set("asset_id")}
        options={(assets.data?.rows ?? []).map((a) => ({ value: a.id, label: `${a.ref} · ${a.name}` }))}
        none
        className="w-full"
      />
      <Choose id="rf-plat" label="Platform" value={f.platform_id} onChange={set("platform_id")} options={platforms} none className="w-full" />
      {providers.data && (
        <Choose
          id="rf-prov"
          label="Provider"
          value={f.provider_id}
          onChange={set("provider_id")}
          options={providers.data.map((p) => ({ value: p.id, label: p.name }))}
          none
          className="w-full"
        />
      )}
      <Choose id="rf-resp" label="Responsible" value={f.responsible_id} onChange={set("responsible_id")} options={people} none className="w-full" />
      {TEXT_FIELDS.map(([k, label]) => (
        <Field key={k} id={`rf-${k}`} label={label} value={f[k]} onChange={set(k)} className="w-full" />
      ))}
      <Field id="rf-ddate" label="Document date" type="date" value={f.document_date} onChange={set("document_date")} className="w-full" />
      <Field id="rf-start" label="Starts on" type="date" value={f.starts_on} onChange={set("starts_on")} className="w-full" />
      <Field id="rf-exp" label="Expires on" type="date" value={f.expires_on} onChange={set("expires_on")} className="w-full" />
      <Field id="rf-renew" label="Renews on" type="date" value={f.renews_on} onChange={set("renews_on")} className="w-full" />
      <Choose id="rf-mod" label="May modify" value={f.may_modify} onChange={set("may_modify")} options={codes(YES_NO)} className="w-full" />
      <Choose id="rf-op" label="May operate" value={f.may_operate} onChange={set("may_operate")} options={codes(YES_NO)} className="w-full" />
      <Choose id="rf-tr" label="May transfer" value={f.may_transfer} onChange={set("may_transfer")} options={codes(YES_NO)} className="w-full" />
      {LONG_FIELDS.map(([k, label]) => (
        <LongField key={k} id={`rf-${k}`} label={label} value={f[k]} onChange={set(k)} />
      ))}
      {right?.review_status === "verified" && (
        <p className="text-xs text-amber-700 sm:col-span-2">A change to the checked fields sends the right back for review.</p>
      )}
    </FormDialog>
  );
}

// --- a right's file -------------------------------------------------------------------------- //
export function RightFilePage({ me }: { me: CcMe }) {
  const { rightId = "" } = useParams();
  const data = useQuery({ queryKey: ["cc", "records", "right", rightId], queryFn: () => recordsApi.right(rightId) });
  const [dialog, setDialog] = useState<"edit" | "send" | "review" | "package" | null>(null);
  const r = data.data;
  if (!r) return <State q={data} />;
  const c = r.completeness;
  return (
    <div className="space-y-6">
      <PageHero>
        <p className="text-sm opacity-80">
          <Link to="/control-center/records/rights" className="hover:underline">
            Ownership and rights
          </Link>
        </p>
        <h1 className="text-2xl font-bold">
          <Name>{r.title}</Name>
        </h1>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span dir="ltr">{r.ref}</span>
          <span>{w(r.right_type)}</span>
          <StateBadge code={r.shown_status} />
          <StateBadge code={r.review_status} />
        </div>
        <div className="flex flex-wrap gap-2 pt-2">
          {r.may.edit && (
            <>
              <Button size="sm" variant="secondary" onClick={() => setDialog("edit")}>
                Edit
              </Button>
              {r.review_status !== "pending" && (
                <Button size="sm" variant="secondary" onClick={() => setDialog("send")}>
                  Send for review
                </Button>
              )}
            </>
          )}
          {r.may.review && r.review_status === "pending" && (
            <Button size="sm" variant="secondary" onClick={() => setDialog("review")}>
              Record the review
            </Button>
          )}
          {r.may.package && (
            <Button size="sm" variant="secondary" onClick={() => setDialog("package")}>
              <FileArchive className="h-4 w-4 me-1" aria-hidden="true" />
              Documents package
            </Button>
          )}
        </div>
      </PageHero>

      <Block title="Documents needed">
        <p className="text-sm">
          <span dir="ltr">{`${c.done}/${c.of}`}</span> <span>approved</span>
          {c.complete ? <span className="text-emerald-700"> · Complete</span> : <span className="text-amber-700"> · Incomplete</span>}
          {c.right_expired && <span className="text-red-700"> · The right has expired</span>}
        </p>
        <ul className="grid gap-1 sm:grid-cols-2">
          {c.needed.map((n) => (
            <li key={n.doc_type} className="flex items-center justify-between gap-2 rounded border px-3 py-1.5 text-sm">
              <span>{docWord(n.doc_type)}</span>
              <StateBadge code={n.state} />
            </li>
          ))}
        </ul>
        {c.expired_documents.length > 0 && (
          <p className="text-sm text-red-700">
            <span>Expired documents:</span> <span dir="ltr">{c.expired_documents.map((d) => d.file).join(", ")}</span>
          </p>
        )}
      </Block>

      <Block title="Details">
        <Facts
          items={[
            ["Subject", w(r.subject_type)],
            ["Technical asset", r.asset ? <Link key="a" to={`/control-center/records/assets/${r.asset.id}`} className="hover:underline"><Name>{r.asset.name}</Name></Link> : "—"],
            ["Platform", nm(r.platform)],
            ["Provider", <Name key="p">{r.provider?.name}</Name>],
            ["Holder (owner or licensee)", <Name key="h">{r.holder}</Name>],
            ["Other party to the contract", <Name key="c">{r.contracting_party}</Name>],
            ["Delegate or administrator", <Name key="d">{r.delegate}</Name>],
            ["Responsible", <Name key="re">{r.responsible?.email}</Name>],
            ["Document number", <Name key="dn">{r.document_no}</Name>],
            ["Document version", <Name key="dv">{r.document_version}</Name>],
            ["Document date", day(r.document_date)],
            ["Starts on", day(r.starts_on)],
            ["Expires on", day(r.expires_on)],
            ["Renews on", day(r.renews_on)],
            ["Term", <Name key="t">{r.term}</Name>],
            ["May modify", w(r.may_modify)],
            ["May operate", w(r.may_operate)],
            ["May transfer", w(r.may_transfer)],
            ["Code repository", <Name key="rp">{r.repository}</Name>],
            ["Code version handed over", <Name key="cv">{r.code_version}</Name>],
            ["Backup location", <Name key="bl">{r.backup_location}</Name>],
            ["Backup custodian", <Name key="bc">{r.backup_custodian}</Name>],
            ["Handover reference", <Name key="hr">{r.handover_ref}</Name>],
          ]}
        />
        {LONG_FIELDS.map(([k, label]) => {
          const v = r[k as keyof RightFile] as string | null;
          return v ? (
            <div key={k}>
              <div className="text-xs text-muted-foreground">{label}</div>
              <p className="text-sm whitespace-pre-wrap">
                <Name>{v}</Name>
              </p>
            </div>
          ) : null;
        })}
      </Block>

      <Block title="Review">
        <Facts
          items={[
            ["Review", <StateBadge key="s" code={r.review_status} />],
            ["Reviewer", <Name key="r">{r.reviewer?.email}</Name>],
            ["Reviewed", day(r.reviewed_at)],
            ["Reviewer's note", <Name key="n">{r.review_note}</Name>],
          ]}
        />
      </Block>

      <Documents
        section="right"
        recordId={r.id}
        files={r.files}
        canUpload={r.may.edit}
        canPreview={!!me.areas.rights?.preview}
        canDownload={views(me.areas.rights)}
        canReview={!!me.areas.rights?.approve}
        title="Documents of the right"
      />
      {r.asset_files.length > 0 && (
        <Documents
          section="asset"
          recordId={r.asset?.id ?? ""}
          files={r.asset_files}
          canUpload={false}
          canPreview={!!me.areas.tech?.preview}
          canDownload={views(me.areas.tech)}
          title="Documents of the asset"
        />
      )}
      <HistoryList items={r.history} />

      {dialog === "edit" && <RightForm right={r} onClose={() => setDialog(null)} />}
      {dialog === "send" && <SendForReview right={r} onClose={() => setDialog(null)} />}
      {dialog === "review" && <RecordReview right={r} onClose={() => setDialog(null)} />}
      {dialog === "package" && <Package right={r} onClose={() => setDialog(null)} />}
    </div>
  );
}

function SendForReview({ right, onClose }: { right: RightFile; onClose: () => void }) {
  const people = usePeopleOptions();
  const [who, setWho] = useState<string | undefined>(right.reviewer?.id);
  const [note, setNote] = useState("");
  const act = useAct(
    () => recordsApi.sendForReview(right.id, { reviewer_id: who, note: note.trim() || undefined }),
    onClose,
    "Sent for review. The reviewer is told.",
  );
  return (
    <FormDialog open onOpenChange={(o) => !o && onClose()} title="Send for review" submit="Send" busy={act.isPending || !who} onSubmit={() => act.mutate(undefined)}>
      <Choose id="sr-who" label="Reviewer (a role that approves rights)" value={who} onChange={setWho} options={people} className="w-full" />
      <LongField id="sr-note" label="Note to the reviewer" value={note} onChange={setNote} />
    </FormDialog>
  );
}

function RecordReview({ right, onClose }: { right: RightFile; onClose: () => void }) {
  const [decision, setDecision] = useState<string | undefined>("verified");
  const [note, setNote] = useState("");
  const act = useAct(
    () => recordsApi.recordReview(right.id, { decision, note: note.trim() || undefined }),
    onClose,
    "The review is recorded.",
  );
  return (
    <FormDialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Record the review"
      busy={act.isPending || (decision === "issues" && !note.trim())}
      onSubmit={() => act.mutate(undefined)}
    >
      <Choose id="rr-dec" label="Decision" value={decision} onChange={setDecision} options={codes(["verified", "issues"])} className="w-full" />
      <LongField id="rr-note" label="Note (needed when issues are found)" value={note} onChange={setNote} />
    </FormDialog>
  );
}

function Package({ right, onClose }: { right: RightFile; onClose: () => void }) {
  const all: CcFile[] = [...right.files, ...right.asset_files].filter((f) => f.is_current);
  const [chosen, setChosen] = useState<string[]>(all.map((f) => f.id));
  const [purpose, setPurpose] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <FormDialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Documents package"
      submit="Download the package"
      busy={busy || chosen.length === 0 || !purpose.trim()}
      onSubmit={async () => {
        setBusy(true);
        try {
          saveBlob(await recordsApi.rightsPackage(chosen, purpose.trim()), `${right.ref}-documents.zip`);
          onClose();
        } catch (e) {
          toast.error(errorText(e));
        } finally {
          setBusy(false);
        }
      }}
    >
      <p className="text-sm text-muted-foreground sm:col-span-2">
        A ZIP of the chosen documents with a list of contents. The download and its purpose are recorded in the audit log.
      </p>
      <ul className="sm:col-span-2 space-y-1">
        {all.map((f) => (
          <li key={f.id}>
            <label className="flex items-center gap-2 text-sm">
              <Checkbox checked={chosen.includes(f.id)} onCheckedChange={(c) => setChosen((x) => (c ? [...x, f.id] : x.filter((i) => i !== f.id)))} />
              {docWord(f.doc_type)} · <Name>{f.title || f.filename}</Name>
            </label>
          </li>
        ))}
      </ul>
      <LongField id="pk-purpose" label="Purpose (who it is for)" value={purpose} onChange={setPurpose} />
    </FormDialog>
  );
}
