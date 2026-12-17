/** S-21 / S-22 / S-23: developers, owners and owner submissions. */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ArrowLeft } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  ccApi,
  type ListerDocument,
  type ListerFigures,
  type PropertyRow,
  type Settlements,
  type SubmissionDecision,
  type SubmissionFile as SubmissionFileData,
  type SubmissionShow,
} from "@/lib/controlApi";
import { ApiError } from "@/lib/api";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Block, Facts, FormDialog } from "./records/common";
import { cn } from "@/lib/utils";
import { day, errorText, KYC_LABEL, money, word } from "./fileFormat";
import { Field, Figure, Shown, State, Table } from "./fileParts";
import { BUILD_STATE, DEVELOPER_FIELD, DOC_TYPE, LISTING_STATE, SUBMISSION_STATE } from "./propertyWords";
import { PageHero } from "./PageHero";

const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

function Back({ to, label }: { to: string; label: string }) {
  return (
    <Link to={to} className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
      {label}
    </Link>
  );
}

function PerCurrency({ v }: { v: { currency: string; value: string }[] }) {
  if (v.length === 0) return <span>—</span>;
  return (
    <span className="flex flex-col">
      {v.map((x) => (
        <span key={x.currency} dir="ltr">
          {money(x.value, x.currency)}
        </span>
      ))}
    </span>
  );
}

function Figures({ f, offered }: { f: ListerFigures; offered: { currency: string; value: string }[] }) {
  return (
    <>
      <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <Figure label="Units offered" value={f.units_offered.toLocaleString()} />
        <Figure label="Units sold" value={f.units_sold.toLocaleString()} />
        <Figure label="Units still for sale" value={f.units_for_sale.toLocaleString()} />
        <Figure label="Different investors" value={f.investors.toLocaleString()} />
        <Figure label="Sales" value={<PerCurrency v={f.sales} />} />
        <Figure label="Collected" value={<PerCurrency v={f.collected} />} />
      </div>
      <p className="text-xs text-muted-foreground">
        Sales: purchases that went through and installment plans started, at their price. Collected: those purchases and
        the installments paid. Test listings are left out.
      </p>
      {offered.length > 0 && (
        <div className="flex flex-wrap gap-3">
          {offered.map((o) => (
            <Figure key={o.currency} label="Value on offer" value={<span dir="ltr">{money(o.value, o.currency)}</span>} />
          ))}
        </div>
      )}
    </>
  );
}

function Listings({ rows, extra }: { rows: PropertyRow[]; extra?: (r: PropertyRow) => React.ReactNode }) {
  if (rows.length === 0) return <p className="text-sm text-muted-foreground">No listing.</p>;
  return (
    <Table
      head={["Property", "Listing state", "Construction state", "Total value", "Units sold", "Investors", ...(extra ? ["Where it stands"] : [])]}
    >
      {rows.map((r) => (
        <tr key={r.id} className={row}>
          <td className={cell}>
            <Link to={`/control-center/properties/${r.id}`} className="font-medium hover:underline">
              <bdi translate="no">{r.title}</bdi>
            </Link>
            {r.test && (
              <Badge variant="outline" className="ms-2">
                Test data
              </Badge>
            )}
          </td>
          <td className={cell}>{LISTING_STATE[r.status] ?? r.status}</td>
          <td className={cell}>{BUILD_STATE[r.construction] ?? r.construction}</td>
          <td className={cell} dir="ltr">
            {money(r.total_value, r.currency)}
          </td>
          <td className={cell}>
            <span dir="ltr">
              {r.sold_units} / {r.total_units}
            </span>
          </td>
          <td className={cell}>{r.investors}</td>
          {extra && <td className={cell}>{extra(r)}</td>}
        </tr>
      ))}
    </Table>
  );
}

function Documents({ rows }: { rows: ListerDocument[] }) {
  if (rows.length === 0) return <p className="text-sm text-muted-foreground">No document on file.</p>;
  return (
    <>
      <Table head={["Kind", "Title", "Issued by", "Issued on", "Added (UTC)"]}>
        {rows.map((d) => (
          <tr key={d.id} className={row}>
            <td className={cell}>{DOC_TYPE[d.type] ?? d.type}</td>
            <td className={cell}>
              {d.property_id ? (
                <Link to={`/control-center/properties/${d.property_id}`} className="hover:underline">
                  <bdi translate="no">{d.title}</bdi>
                </Link>
              ) : (
                <bdi translate="no">{d.title}</bdi>
              )}
            </td>
            <td className={cell}>
              <bdi translate="no">{d.issuer ?? "—"}</bdi>
            </td>
            <td className={cell}>{day(d.issued_on)}</td>
            <td className={cell}>{day(d.added_at)}</td>
          </tr>
        ))}
      </Table>
      <p className="text-xs text-muted-foreground">Documents open from the listing editor.</p>
    </>
  );
}

function SettlementsNote({ s }: { s: Settlements }) {
  return (
    <div className="rounded-lg border border-dashed p-3 text-sm text-muted-foreground">
      <div className="font-medium text-foreground">Dues and settlements</div>
      {s.note}
    </div>
  );
}

// ---------------------------------------------------------------- developers (S-21)
export function DeveloperList() {
  const q = useQuery({ queryKey: ["cc", "developers"], queryFn: ccApi.developers });
  const d = q.data;
  return (
    <div className="space-y-6">
      <Back to="/control-center/properties" label="Properties" />
      <PageHero>
        <h1 className="text-2xl font-semibold">Developers</h1>
      </PageHero>
      <State q={q} empty={d?.rows.length === 0} />
      {d && d.rows.length > 0 && (
        <Table head={["Developer", "Projects", "Listings", "Published"]}>
          {d.rows.map((x) => (
            <tr key={x.id} className={row}>
              <td className={cell}>
                <Link to={`/control-center/developers/${x.id}`} className="font-medium hover:underline">
                  <bdi translate="no">{x.name}</bdi>
                </Link>
              </td>
              <td className={cell}>{x.projects}</td>
              <td className={cell}>{x.listings}</td>
              <td className={cell}>{x.published}</td>
            </tr>
          ))}
        </Table>
      )}
    </div>
  );
}

export function DeveloperFile() {
  const { developerId = "" } = useParams();
  const q = useQuery({ queryKey: ["cc", "developer", developerId], queryFn: () => ccApi.developer(developerId) });
  const d = q.data;
  return (
    <div className="space-y-6">
      <Back to="/control-center/developers" label="Developers" />
      <State q={q} />
      {d && (
        <>
          <PageHero>
            <h1 className="text-2xl font-semibold">
              <bdi translate="no">{d.name}</bdi>
            </h1>
          </PageHero>
          <dl className="grid gap-4 sm:grid-cols-4">
            {Object.entries(DEVELOPER_FIELD)
              .filter(([k]) => d.profile[k])
              .map(([k, label]) => (
                <Field key={k} label={label}>
                  {k === "website" ? (
                    <a href={d.profile[k]} target="_blank" rel="noreferrer" className="hover:underline" dir="ltr">
                      {d.profile[k]}
                    </a>
                  ) : k === "verified" ? (
                    word(d.profile[k])
                  ) : (
                    <bdi translate="no">{d.profile[k]}</bdi>
                  )}
                </Field>
              ))}
          </dl>
          {d.profile.about && <p className="text-sm text-muted-foreground whitespace-pre-line">{d.profile.about}</p>}
          <Figures f={d.figures} offered={d.offered} />
          <h2 className="text-lg font-medium">Projects</h2>
          {d.projects.length === 0 && <p className="text-sm text-muted-foreground">No project yet.</p>}
          {d.projects.map((p) => (
            <div key={p.id} className="space-y-2 rounded-lg border p-3">
              <div className="flex flex-wrap items-center gap-2">
                <Link to={`/control-center/projects/${p.id}`} className="font-medium hover:underline">
                  <bdi translate="no">{p.name}</bdi>
                </Link>
                <Badge variant="outline">{BUILD_STATE[p.stage] ?? p.stage}</Badge>
                <span className="text-sm text-muted-foreground" dir="ltr">
                  {money(p.value, p.currency)}
                </span>
              </div>
              <Listings rows={p.listings} />
            </div>
          ))}
          {d.without_project.length > 0 && (
            <>
              <h2 className="text-lg font-medium">Listings without a project</h2>
              <Listings rows={d.without_project} />
            </>
          )}
          <h2 className="text-lg font-medium">Documents</h2>
          <Documents rows={d.documents} />
          <SettlementsNote s={d.settlements} />
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- owners (S-22)
export function OwnerList() {
  const [includeTest, setIncludeTest] = useState(false);
  const q = useQuery({
    queryKey: ["cc", "owners", includeTest],
    queryFn: () => ccApi.owners(includeTest),
  });
  const d = q.data;
  return (
    <div className="space-y-6">
      <Back to="/control-center/properties" label="Properties" />
      <PageHero>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold">Property owners</h1>
          <Button asChild variant="outline" size="sm">
            <Link to="/control-center/owner-submissions">Listing submissions</Link>
          </Button>
        </div>
      </PageHero>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={includeTest}
          onChange={(e) => setIncludeTest(e.target.checked)}
        />
        Show test data
      </label>
      <State q={q} empty={d?.rows.length === 0} />
      {d && d.rows.length > 0 && (
        <>
          <Shown shown={d.rows.length} total={d.total} />
          <Table head={["Owner", "Submitted", "Waiting for review", "Published", "Joined (UTC)"]}>
            {d.rows.map((x) => (
              <tr key={x.id} className={row}>
                <td className={cell}>
                  <Link to={`/control-center/owners/${x.id}`} className="font-medium hover:underline">
                    <bdi translate="no">{x.name || x.email || x.id}</bdi>
                  </Link>
                  {x.name && x.email && (
                    <div className="text-xs text-muted-foreground" translate="no" dir="ltr">
                      {x.email}
                    </div>
                  )}
                </td>
                <td className={cell}>{x.submitted}</td>
                <td className={cell}>{x.waiting}</td>
                <td className={cell}>{x.published}</td>
                <td className={cell}>{day(x.joined_at)}</td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </div>
  );
}

export function OwnerFile() {
  const { ownerId = "" } = useParams();
  const q = useQuery({ queryKey: ["cc", "owner", ownerId], queryFn: () => ccApi.owner(ownerId) });
  const o = q.data;
  return (
    <div className="space-y-6">
      <Back to="/control-center/owners" label="Property owners" />
      <State q={q} />
      {o && (
        <>
          <PageHero>
            <h1 className="text-2xl font-semibold">
              <bdi translate="no">{o.name || o.email || o.id}</bdi>
            </h1>
          </PageHero>
          <dl className="grid gap-4 sm:grid-cols-4">
            <Field label="Email">
              <span translate="no" dir="ltr">
                {o.email ?? "—"}
              </span>
            </Field>
            <Field label="Phone">
              <span translate="no" dir="ltr">
                {o.phone ?? "—"}
              </span>
            </Field>
            <Field label="Identity check">{KYC_LABEL[o.kyc ?? "none"] ?? o.kyc}</Field>
            <Field label="Joined (UTC)">{day(o.joined_at)}</Field>
          </dl>
          <Figures f={o.figures} offered={o.offered} />
          <h2 className="text-lg font-medium">What they submitted</h2>
          <Listings
            rows={o.listings}
            extra={(r) => {
              const l = o.listings.find((x) => x.id === r.id);
              return l ? (
                <div>
                  {SUBMISSION_STATE[l.state] ?? l.state}
                  {l.submitted_at && <div className="text-xs text-muted-foreground">{day(l.submitted_at)}</div>}
                </div>
              ) : null;
            }}
          />
          <h2 className="text-lg font-medium">Documents</h2>
          <Documents rows={o.documents} />
          <SettlementsNote s={o.settlements} />
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- submissions (S-23)
const SHOWS: { key: SubmissionShow; label: string }[] = [
  { key: "review", label: "Waiting for review" },
  { key: "changes", label: "Changes requested" },
  { key: "drafts", label: "Not submitted yet" },
  { key: "decided", label: "Decided" },
  { key: "all", label: "All" },
];

export function SubmissionList() {
  const [show, setShow] = useState<SubmissionShow>("review");
  const q = useQuery({ queryKey: ["cc", "submissions", show], queryFn: () => ccApi.ownerSubmissions(show) });
  const d = q.data;
  return (
    <div className="space-y-6">
      <Back to="/control-center/owners" label="Property owners" />
      <PageHero>
        <div>
          <h1 className="text-2xl font-semibold">Listing submissions</h1>
          <p className="text-sm text-muted-foreground">
            What owners sent to be listed. A submission is reviewed and decided on the admin desk.
          </p>
        </div>
      </PageHero>
      <div className="flex flex-wrap gap-2">
        {SHOWS.map((s) => (
          <button
            key={s.key}
            type="button"
            onClick={() => setShow(s.key)}
            aria-pressed={show === s.key}
            className={cn(
              "rounded-md border px-3 py-1.5 text-sm hover:border-primary",
              show === s.key && "border-primary bg-primary/10",
            )}
          >
            {s.label} {d && <span className="text-muted-foreground">({d.counts[s.key]})</span>}
          </button>
        ))}
      </div>
      <State q={q} empty={d?.rows.length === 0} />
      {d && d.rows.length > 0 && (
        <Table head={["Property", "Owner", "Where it stands", "Submitted (UTC)", "Reviewed (UTC)", ""]}>
          {d.rows.map((r) => (
            <tr key={r.id} className={row}>
              <td className={cell}>
                <Link to={`/control-center/properties/${r.id}`} className="font-medium hover:underline">
                  <bdi translate="no">{r.title}</bdi>
                </Link>
                {r.test && (
                  <Badge variant="outline" className="ms-2">
                    Test data
                  </Badge>
                )}
                <div className="text-xs text-muted-foreground">
                  <bdi translate="no">{r.location}</bdi>
                </div>
              </td>
              <td className={cell}>
                <Link to={`/control-center/owners/${r.owner.id}`} className="hover:underline">
                  <bdi translate="no">{r.owner.name || r.owner.email || r.owner.id}</bdi>
                </Link>
              </td>
              <td className={cell}>{SUBMISSION_STATE[r.state] ?? r.state}</td>
              <td className={cell}>{day(r.submitted_at)}</td>
              <td className={cell}>{day(r.reviewed_at)}</td>
              <td className={cell}>
                <Link to={`/control-center/owner-submissions/${r.id}`} className="text-primary hover:underline">
                  Review
                </Link>
              </td>
            </tr>
          ))}
        </Table>
      )}
    </div>
  );
}

// ------------------------------------------------- a submission's review and decision (R6)
const SUBMISSION_ACTION: Record<string, string> = {
  "property.create": "Created as a draft by the owner",
  "property.submit": "Submitted for review by the owner",
  "property.resubmit": "Resubmitted by the owner",
  "property.approve": "Approved and published",
  "property.request_changes": "Changes requested",
  "property.reject": "Sent back to the owner",
  "property.decline": "Declined",
  "property.close": "Closed / unpublished",
};
const DECISION: Record<SubmissionDecision, { title: string; done: string }> = {
  approve: {
    title: "Approve and publish",
    done: "Approved: the listing is live and the owner was told.",
  },
  request_changes: {
    title: "Request changes",
    done: "Sent back to the owner with your message.",
  },
  decline: {
    title: "Decline",
    done: "Declined: the owner was told, with your message.",
  },
};

export function SubmissionFile() {
  const { submissionId = "" } = useParams();
  const qc = useQueryClient();
  const [open, setOpen] = useState<SubmissionDecision | null>(null);
  const [note, setNote] = useState("");
  const [blockers, setBlockers] = useState<string[]>([]);
  const q = useQuery({
    queryKey: ["cc", "submission", submissionId],
    queryFn: () => ccApi.ownerSubmission(submissionId),
  });
  const act = useMutation({
    mutationFn: (a: { action: SubmissionDecision; note: string }) =>
      ccApi.decideSubmission(submissionId, a.action, a.note),
    onSuccess: (s: SubmissionFileData, a) => {
      qc.setQueryData(["cc", "submission", submissionId], s);
      qc.invalidateQueries({ queryKey: ["cc", "submissions"] });
      setOpen(null);
      setNote("");
      setBlockers([]);
      toast.success(DECISION[a.action].done);
    },
    onError: (e) => {
      const lines =
        e instanceof ApiError && e.code === "PUBLISH_BLOCKED"
          ? ((e.details as { blockers?: string[] } | null)?.blockers ?? [])
          : [];
      setBlockers(lines);
      toast.error(errorText(e));
      qc.invalidateQueries({ queryKey: ["cc", "submission", submissionId] });
    },
  });
  const s = q.data;
  const needsNote = open !== null && open !== "approve";
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="space-y-2">
          <Link
            to="/control-center/owner-submissions"
            className="inline-flex items-center gap-1 text-sm text-primary hover:underline"
          >
            <ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
            Listing submissions
          </Link>
          <h1 className="text-2xl font-semibold">
            <bdi translate="no">{s?.title ?? ""}</bdi>
          </h1>
          {s && (
            <p className="text-sm text-muted-foreground">
              <bdi translate="no">{s.location}</bdi>
            </p>
          )}
        </div>
      </PageHero>
      <State q={q} />
      {s && (
        <>
          <Block
            title="The submission"
            actions={
              s.can_decide && (
                <>
                  <Button size="sm" disabled={act.isPending} onClick={() => setOpen("approve")}>
                    Approve and publish
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={act.isPending}
                    onClick={() => setOpen("request_changes")}
                  >
                    Request changes
                  </Button>
                  <Button
                    size="sm"
                    variant="destructive"
                    disabled={act.isPending}
                    onClick={() => setOpen("decline")}
                  >
                    Decline
                  </Button>
                </>
              )
            }
          >
            <Facts
              items={[
                ["Where it stands", SUBMISSION_STATE[s.state] ?? s.state],
                [
                  "Owner",
                  <Link key="o" to={`/control-center/owners/${s.owner.id}`} className="hover:underline">
                    <bdi translate="no">{s.owner.name || s.owner.email || s.owner.id}</bdi>
                  </Link>,
                ],
                ["Identity check", KYC_LABEL[s.owner.kyc ?? "none"] ?? s.owner.kyc],
                ["Submitted (UTC)", day(s.submitted_at)],
                ["Reviewed (UTC)", day(s.reviewed_at)],
                ["Photos", String(s.photos)],
                ["Documents", String(s.documents)],
              ]}
            />
            <p className="text-sm">
              <Link to={`/control-center/properties/${s.id}`} className="text-primary hover:underline">
                Open the property file (details, photos and documents)
              </Link>
            </p>
            {s.test && (
              <Badge variant="outline">Test data</Badge>
            )}
            {s.waiting && !s.can_decide && (
              <p className="text-sm text-muted-foreground">
                Your role reads submissions; a role that acts on properties decides them.
              </p>
            )}
            {blockers.length > 0 && (
              <div className="rounded-md border border-destructive/40 p-3 text-sm space-y-1">
                <p className="font-medium">
                  This listing cannot be published yet. Complete the missing facts in the Listing
                  Editor, or ask the owner for them with Request changes.
                </p>
                <ul className="list-disc ps-5 text-xs text-muted-foreground" dir="ltr" translate="no">
                  {blockers.map((b) => (
                    <li key={b}>{b}</li>
                  ))}
                </ul>
              </div>
            )}
          </Block>
          <Block title="History">
            {s.history.length === 0 ? (
              <p className="text-sm text-muted-foreground">Nothing recorded yet.</p>
            ) : (
              <ol className="space-y-3">
                {[...s.history].reverse().map((h, i) => (
                  <li key={`${h.at}-${i}`} className="text-sm">
                    <div className="flex flex-wrap gap-2">
                      <span className="font-medium">{SUBMISSION_ACTION[h.action] ?? h.action}</span>
                      <span className="text-muted-foreground">{day(h.at)}</span>
                      {h.by && (
                        <bdi translate="no" className="text-muted-foreground">
                          {h.by}
                        </bdi>
                      )}
                    </div>
                    {h.note && (
                      <p className="mt-1 whitespace-pre-wrap rounded-md bg-muted/50 p-2">
                        <bdi translate="no">{h.note}</bdi>
                      </p>
                    )}
                  </li>
                ))}
              </ol>
            )}
          </Block>
          <FormDialog
            open={open !== null}
            onOpenChange={(o) => !o && setOpen(null)}
            title={open ? DECISION[open].title : ""}
            submit={open ? DECISION[open].title : undefined}
            busy={act.isPending || (needsNote && !note.trim())}
            onSubmit={() => open && act.mutate({ action: open, note: note.trim() })}
          >
            <div className="space-y-1 sm:col-span-2">
              <Label htmlFor="sub-note">
                {needsNote ? "Message to the owner (required)" : "Message to the owner (optional)"}
              </Label>
              <Textarea id="sub-note" rows={4} value={note} onChange={(e) => setNote(e.target.value)} />
              <p className="text-xs text-muted-foreground">
                The owner sees it in their dashboard and by email.
              </p>
            </div>
          </FormDialog>
        </>
      )}
    </div>
  );
}
