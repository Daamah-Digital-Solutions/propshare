/** S-43 requests and support (replied to in the admin desk), S-44 the exceptions watchlist
 * (assigned, handled and closed here, REQ-094). */
import { useState, type ReactNode } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ArrowLeft, Download } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { saveBlob } from "@/lib/certificates";
import {
  ccApi,
  type CcMe,
  type DeskFilters,
  type DeskLink,
  type DeskPerson,
  type ExceptionList,
  type ExceptionRow,
  type TicketFile as TicketFileData,
} from "@/lib/controlApi";
import { cn } from "@/lib/utils";
import { day, errorText } from "./fileFormat";
import { Figure, Person, Pick, Shown, State, Table } from "./fileParts";
import {
  DESK_STATES,
  DESK_STATE_WORD,
  EXCEPTION_TYPES,
  EXCEPTION_WORD,
  LINK_WORD,
  OUTCOME_WORD,
  PRIORITY_WORD,
} from "./supportWords";
import { PageHero } from "./PageHero";

const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={cn("rounded-md border px-3 py-1.5 text-sm hover:border-primary", on && "border-primary bg-primary/10")}
    >
      {children}
    </button>
  );
}

const hours = (h: number | null) => (h === null ? "—" : <span dir="ltr">{h}</span>);

function Linked({ link }: { link: DeskLink | null }) {
  if (!link) return <span>—</span>;
  return (
    <span>
      {link.type ? (LINK_WORD[link.type] ?? link.type) : "—"}{" "}
      <bdi translate="no" dir="ltr" className="text-xs text-muted-foreground">
        {link.ref ?? link.id?.slice(0, 8)}
      </bdi>
    </span>
  );
}

function Who({ me, who }: { me: CcMe; who: DeskPerson | null }) {
  if (!who) return <span className="text-muted-foreground">Nobody yet</span>;
  return <Person me={me} who={who} />;
}

/** The admin desk opens to the platform admin only (tickets are handled there by admins). */
function FileLink({ url }: { url: string }) {
  return (
    <Link to={url} className="text-primary hover:underline">
      Open the ticket
    </Link>
  );
}

/** The period, the person it is with, and (for requests) test data. */
function Filters({
  f,
  setF,
  assignees,
  test,
}: {
  f: DeskFilters;
  setF: (f: DeskFilters) => void;
  assignees: DeskPerson[];
  test: boolean;
}) {
  return (
    <div className="flex flex-wrap items-end gap-3">
      <label className="space-y-1 text-sm">
        <span className="block text-muted-foreground">Opened from</span>
        <Input type="date" value={f.start ?? ""} onChange={(e) => setF({ ...f, start: e.target.value || undefined })} />
      </label>
      <label className="space-y-1 text-sm">
        <span className="block text-muted-foreground">To</span>
        <Input type="date" value={f.end ?? ""} onChange={(e) => setF({ ...f, end: e.target.value || undefined })} />
      </label>
      <Pick
        id="desk-assignee"
        label="Handled by"
        value={f.assignee}
        onChange={(v) => setF({ ...f, assignee: v })}
        options={[
          { value: "me", label: "Me" },
          { value: "none", label: "Nobody yet" },
          ...assignees
            .filter((a) => a.id)
            .map((a) => ({ value: a.id as string, label: a.name || a.email || (a.id as string) })),
        ]}
      />
      {test && (
        <label className="flex items-center gap-2 text-sm pb-2">
          <input
            type="checkbox"
            checked={f.includeTest === true}
            onChange={(e) => setF({ ...f, includeTest: e.target.checked })}
          />
          Show test data
        </label>
      )}
    </div>
  );
}

function StatePills({
  value,
  counts,
  onChange,
}: {
  value: string | undefined;
  counts: Record<string, number>;
  onChange: (s: string | undefined) => void;
}) {
  const all = Object.values(counts).reduce((a, b) => a + b, 0);
  return (
    <div className="flex flex-wrap gap-2">
      <Chip on={!value} onClick={() => onChange(undefined)}>
        All <span className="text-muted-foreground">({all})</span>
      </Chip>
      {DESK_STATES.map((s) => (
        <Chip key={s} on={value === s} onClick={() => onChange(s)}>
          {DESK_STATE_WORD[s]} <span className="text-muted-foreground">({counts[s] ?? 0})</span>
        </Chip>
      ))}
    </div>
  );
}

function useDownload(get: () => Promise<Blob>, name: string) {
  const [error, setError] = useState<string | null>(null);
  const run = async () => {
    setError(null);
    try {
      saveBlob(await get(), name);
    } catch (e) {
      setError(errorText(e));
    }
  };
  return { run, error };
}

export function Requests({ me }: { me: CcMe }) {
  const [f, setF] = useState<DeskFilters>({});
  const q = useQuery({ queryKey: ["cc", "support", "requests", f], queryFn: () => ccApi.supportRequests(f) });
  const d = q.data;
  const dl = useDownload(() => ccApi.supportRequestsCsv(f), "requests.csv");
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold">Requests and support</h1>
          {me.areas.support?.export === true && (
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" variant="outline" onClick={dl.run}>
                <Download className="h-4 w-4 me-2" aria-hidden="true" />
                Download CSV
              </Button>
              {dl.error && <span className="text-sm text-destructive">{dl.error}</span>}
            </div>
          )}
        </div>
      </PageHero>
      <Filters f={f} setF={setF} assignees={d?.assignees ?? []} test />
      <p className="text-xs text-muted-foreground">
        Replying, assigning and closing are done in the admin desk; each request opens there.
      </p>
      <State q={q} />
      {d && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Figure label="Requests open now" value={d.open_now} />
            <Figure label="Open with nobody handling it" value={d.open_unassigned} />
            <Figure label="Requests resolved" value={d.resolved} />
            <Figure label="Average hours to resolve" value={hours(d.avg_hours_to_resolve)} />
          </div>
          <StatePills value={f.state} counts={d.counts} onChange={(s) => setF({ ...f, state: s })} />
          {d.rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">Nothing here yet.</p>
          ) : (
            <>
              <Shown shown={d.rows.length} total={d.total} />
              <Table
                head={[
                  "Ticket",
                  "Date opened (UTC)",
                  "Requester",
                  "Subject",
                  "State",
                  "Handled by",
                  "Hours (so far if open)",
                  "Linked record",
                  "",
                ]}
              >
                {d.rows.map((r) => (
                  <tr key={r.id} className={row}>
                    <td className={cell} translate="no" dir="ltr">
                      {r.ticket_no}
                    </td>
                    <td className={cell}>{day(r.created_at)}</td>
                    <td className={cell}>
                      <Who me={me} who={r.requester} />
                    </td>
                    <td className={cell}>
                      <bdi translate="no">{r.subject ?? "—"}</bdi>
                      <div className="text-xs text-muted-foreground">{PRIORITY_WORD[r.priority] ?? r.priority}</div>
                    </td>
                    <td className={cell}>{DESK_STATE_WORD[r.state] ?? r.state}</td>
                    <td className={cell}>
                      <Who me={me} who={r.assignee} />
                    </td>
                    <td className={cell}>{hours(r.hours)}</td>
                    <td className={cell}>
                      <Linked link={r.linked} />
                    </td>
                    <td className={cell}>
                      <FileLink url={r.file_url} />
                    </td>
                  </tr>
                ))}
              </Table>
            </>
          )}
        </>
      )}
    </div>
  );
}

/** Give a case to a person, record what was done and how it ended, and close it (REQ-094). */
function HandleCase({ list, c }: { list: ExceptionList; c: ExceptionRow }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [to, setTo] = useState(c.assignee?.id ?? "");
  const [action, setAction] = useState(c.action_taken ?? "");
  const [outcome, setOutcome] = useState(c.outcome ?? "");
  const [busy, setBusy] = useState(false);
  if (!c.open || (!list.can_assign && !c.can_handle)) return null;
  const run = async (go: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await go();
      toast.success(done);
      await qc.invalidateQueries({ queryKey: ["cc", "support", "exceptions"] });
    } catch (e) {
      toast.error(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  if (!open)
    return (
      <Button
        size="sm"
        variant="outline"
        onClick={() => {
          // start from the case as it stands now, not as it was when the row first showed
          setTo(c.assignee?.id ?? "");
          setAction(c.action_taken ?? "");
          setOutcome(c.outcome ?? "");
          setOpen(true);
        }}
      >
        Handle
      </Button>
    );
  const field = "h-9 w-full rounded-md border bg-background px-2 text-sm";
  return (
    <div className="w-72 space-y-2">
      {list.can_assign && (
        <div className="space-y-1">
          <label className="text-xs text-muted-foreground" htmlFor={`to-${c.id}`}>
            Assign to
          </label>
          <div className="flex gap-2">
            <select id={`to-${c.id}`} className={field} value={to} onChange={(e) => setTo(e.target.value)}>
              <option value="">Nobody</option>
              {/* the one who holds it now, even if their role no longer handles cases */}
              {c.assignee?.id && !list.handlers.some((p) => p.id === c.assignee?.id) && (
                <option value={c.assignee.id}>{c.assignee.name || c.assignee.email || c.assignee.id}</option>
              )}
              {list.handlers.map((p) => (
                <option key={p.id ?? ""} value={p.id ?? ""}>
                  {p.name || p.email || p.id}
                </option>
              ))}
            </select>
            <Button
              size="sm"
              disabled={busy || to === (c.assignee?.id ?? "")}
              onClick={() => run(() => ccApi.assignException(c.id, to || null), "The case was assigned.")}
            >
              Assign
            </Button>
          </div>
        </div>
      )}
      {c.can_handle && (
        <div className="space-y-1">
          <label className="text-xs text-muted-foreground" htmlFor={`act-${c.id}`}>
            Action taken
          </label>
          <textarea
            id={`act-${c.id}`}
            className="min-h-16 w-full rounded-md border bg-background p-2 text-sm"
            maxLength={2000}
            value={action}
            onChange={(e) => setAction(e.target.value)}
          />
          <label className="text-xs text-muted-foreground" htmlFor={`out-${c.id}`}>
            Outcome
          </label>
          <select id={`out-${c.id}`} className={field} value={outcome} onChange={(e) => setOutcome(e.target.value)}>
            <option value="">Choose the outcome</option>
            {list.outcomes.map((o) => (
              <option key={o} value={o}>
                {OUTCOME_WORD[o] ?? o}
              </option>
            ))}
          </select>
          <div className="flex flex-wrap gap-2 pt-1">
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() =>
                run(
                  () => ccApi.handleException(c.id, { action_taken: action, outcome: outcome || undefined, close: false }),
                  "Saved.",
                )
              }
            >
              Save
            </Button>
            <Button
              size="sm"
              disabled={busy || !action.trim() || !outcome}
              onClick={() =>
                run(() => ccApi.handleException(c.id, { action_taken: action, outcome, close: true }), "The case was closed.")
              }
            >
              Close the case
            </Button>
          </div>
        </div>
      )}
      <Button size="sm" variant="ghost" onClick={() => setOpen(false)}>
        Cancel
      </Button>
    </div>
  );
}

export function Exceptions({ me }: { me: CcMe }) {
  const [f, setF] = useState<DeskFilters>({ state: undefined });
  const q = useQuery({ queryKey: ["cc", "support", "exceptions", f], queryFn: () => ccApi.exceptions(f) });
  const d = q.data;
  const dl = useDownload(() => ccApi.exceptionsCsv(f), "exceptions.csv");
  const canDownload = me.areas.support?.export === true || me.areas.finance?.export === true;
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold">Exceptions</h1>
          {canDownload && (
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" variant="outline" onClick={dl.run}>
                <Download className="h-4 w-4 me-2" aria-hidden="true" />
                Download CSV
              </Button>
              {dl.error && <span className="text-sm text-destructive">{dl.error}</span>}
            </div>
          )}
        </div>
      </PageHero>
      <Filters f={f} setF={setF} assignees={d?.assignees ?? []} test={false} />
      <p className="text-xs text-muted-foreground">
        The platform opens these cases by itself when something needs a person. Each one is given to a person, who
        records the action taken and its outcome and closes it; every step is in the audit log.
      </p>
      {d?.scope === "assigned to me" && (
        <p className="text-sm text-muted-foreground">Your role sees the exceptions assigned to you only.</p>
      )}
      <State q={q} />
      {d && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Figure label="Exceptions open now" value={d.open_now} />
            <Figure label="Exceptions open with nobody handling them" value={d.open_unassigned} />
          </div>
          <div className="flex flex-wrap gap-2">
            <Chip on={!f.type} onClick={() => setF({ ...f, type: undefined })}>
              All types
            </Chip>
            {EXCEPTION_TYPES.filter((k) => (d.types[k]?.all ?? 0) > 0 || k !== "other").map((k) => (
              <Chip key={k} on={f.type === k} onClick={() => setF({ ...f, type: k })}>
                {EXCEPTION_WORD[k]}{" "}
                <span className="text-muted-foreground">
                  ({d.types[k]?.open ?? 0} / {d.types[k]?.all ?? 0})
                </span>
              </Chip>
            ))}
          </div>
          <p className="text-xs text-muted-foreground">Next to each type: open / all.</p>
          <StatePills value={f.state} counts={d.counts} onChange={(s) => setF({ ...f, state: s })} />
          {d.rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">Nothing here yet.</p>
          ) : (
            <>
              <Shown shown={d.rows.length} total={d.total} />
              <Table
                head={[
                  "Case no.",
                  "Type",
                  "Date opened (UTC)",
                  "State",
                  "Duration in hours",
                  "Handled by",
                  "Action taken",
                  "Outcome",
                  "Linked record",
                  "",
                ]}
              >
                {d.rows.map((r) => (
                  <tr key={r.id} className={row}>
                    <td className={cell} translate="no" dir="ltr">
                      {r.ticket_no}
                    </td>
                    <td className={cell}>
                      {EXCEPTION_WORD[r.type] ?? r.type}
                      <div className="text-xs text-muted-foreground">
                        <bdi translate="no">{r.subject ?? ""}</bdi>
                      </div>
                    </td>
                    <td className={cell}>{day(r.created_at)}</td>
                    <td className={cell}>{DESK_STATE_WORD[r.state] ?? r.state}</td>
                    <td className={cell}>{hours(r.hours)}</td>
                    <td className={cell}>
                      <Who me={me} who={r.assignee} />
                    </td>
                    <td className={cell}>
                      <bdi translate="no">{r.action_taken ?? "—"}</bdi>
                    </td>
                    <td className={cell}>{r.outcome ? (OUTCOME_WORD[r.outcome] ?? r.outcome) : "—"}</td>
                    <td className={cell}>
                      <Linked link={r.linked} />
                    </td>
                    <td className={cell}>
                      <div className="space-y-2">
                        <HandleCase list={d} c={r} />
                        <FileLink url={r.file_url} />
                      </div>
                    </td>
                  </tr>
                ))}
              </Table>
            </>
          )}
        </>
      )}
    </div>
  );
}

const SOURCE_WORD: Record<string, string> = {
  assistant: "The assistant",
  form: "The support form",
  email: "Email",
  system: "The platform",
};
const AUTHOR_WORD: Record<string, string> = {
  user: "The customer",
  staff: "Staff",
  system: "The platform",
};
const TICKET_ACTION: Record<string, string> = {
  "ticket.created": "Opened",
  "ticket.replied": "Replied",
  "ticket.status_changed": "Status changed",
  "ticket.assigned": "Given to a person",
  "ticket.handled": "Action and outcome recorded",
  "ticket.sla_breached": "Past its response time",
  "ops_case.opened": "Opened by the platform",
  "ops_case.resolved": "Resolved by the platform",
};

/** A ticket's file: the request, the conversation, who has it, and the reply form. */
export function TicketFile({ me }: { me: CcMe }) {
  const { ticketId = "" } = useParams();
  const qc = useQueryClient();
  const [body, setBody] = useState("");
  const [internal, setInternal] = useState(false);
  const [status, setStatus] = useState("");
  const [action, setAction] = useState("");
  const [outcome, setOutcome] = useState("");
  const q = useQuery({ queryKey: ["cc", "ticket", ticketId], queryFn: () => ccApi.ticket(ticketId) });
  const done = (t: TicketFileData, ok: string) => {
    qc.setQueryData(["cc", "ticket", ticketId], t);
    qc.invalidateQueries({ queryKey: ["cc", "support"] });
    toast.success(ok);
  };
  const reply = useMutation({
    mutationFn: () =>
      ccApi.ticketReply(ticketId, {
        body: body.trim(),
        internal,
        status: status || undefined,
        action_taken: action.trim() || undefined,
        outcome: outcome || undefined,
      }),
    onSuccess: (t) => {
      setBody("");
      setInternal(false);
      setStatus("");
      setAction("");
      setOutcome("");
      done(t, internal ? "The note is saved." : "The reply is sent. The customer was told.");
    },
    onError: (e) => {
      toast.error(errorText(e));
      qc.invalidateQueries({ queryKey: ["cc", "ticket", ticketId] });
    },
  });
  const setState = useMutation({
    mutationFn: (s: string) => ccApi.ticketStatus(ticketId, s),
    onSuccess: (t) => done(t, "The status is saved."),
    onError: (e) => {
      toast.error(errorText(e));
      qc.invalidateQueries({ queryKey: ["cc", "ticket", ticketId] });
    },
  });
  const take = useMutation({
    mutationFn: (yes: boolean) => ccApi.ticketTake(ticketId, yes),
    onSuccess: (t, yes) => done(t, yes ? "The request is with you now." : "The request is back in the queue."),
    onError: (e) => {
      toast.error(errorText(e));
      qc.invalidateQueries({ queryKey: ["cc", "ticket", ticketId] });
    },
  });
  const t = q.data;
  const busy = reply.isPending || setState.isPending || take.isPending;
  const back = t?.kind === "ops_case" ? "/control-center/exceptions" : "/control-center/requests";
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="space-y-2">
          <Link to={back} className="inline-flex items-center gap-1 text-sm text-primary hover:underline">
            <ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
            {t?.kind === "ops_case" ? "Exceptions" : "Requests and support"}
          </Link>
          <h1 className="text-2xl font-semibold">
            <bdi translate="no" className="font-mono">
              {t?.ticket_no ?? ""}
            </bdi>
          </h1>
          {t?.subject && (
            <p className="text-sm">
              <bdi translate="no">{t.subject}</bdi>
            </p>
          )}
        </div>
      </PageHero>
      <State q={q} />
      {t && (
        <>
          <section className="rounded-xl border bg-card p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="font-semibold">The request</h2>
              <div className="flex flex-wrap gap-2">
                {t.can.take && (
                  <Button size="sm" variant="outline" disabled={busy} onClick={() => take.mutate(true)}>
                    Take it
                  </Button>
                )}
                {t.can.release && (
                  <Button size="sm" variant="outline" disabled={busy} onClick={() => take.mutate(false)}>
                    Give it back
                  </Button>
                )}
                {t.can.status && (
                  <div className="space-y-1">
                    <Label htmlFor="tk-state">Change the status</Label>
                    <Select
                      value={t.state}
                      onValueChange={(v) => v !== t.state && setState.mutate(v)}
                      disabled={setState.isPending}
                    >
                      <SelectTrigger id="tk-state" className="w-44 h-9">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {(t.statuses.includes(t.state) ? t.statuses : [t.state, ...t.statuses]).map((s) => (
                          <SelectItem key={s} value={s}>
                            {DESK_STATE_WORD[s] ?? s}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                )}
              </div>
            </div>
            <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-3 text-sm">
              {(
                [
                  ["State", DESK_STATE_WORD[t.state] ?? t.state],
                  ["Priority", PRIORITY_WORD[t.priority] ?? t.priority],
                  ["Asked by", <Who key="r" me={me} who={t.requester} />],
                  ["Opened (UTC)", day(t.created_at)],
                  ["From", SOURCE_WORD[t.source] ?? t.source],
                  ["With", <Who key="a" me={me} who={t.assignee} />],
                  ["Resolved (UTC)", t.resolved_at ? day(t.resolved_at) : "—"],
                  ["Linked to", <Linked key="l" link={t.linked} />],
                  ["Customer rating", t.csat ? `${t.csat} / 5` : "—"],
                  ["Action taken", t.action_taken ? <bdi key="x" translate="no">{t.action_taken}</bdi> : "—"],
                  ["Outcome", t.outcome ? (OUTCOME_WORD[t.outcome] ?? t.outcome) : "—"],
                ] as [string, ReactNode][]
              ).map(([k, v]) => (
                <div key={k}>
                  <dt className="text-xs text-muted-foreground">{k}</dt>
                  <dd className="break-words">{v}</dd>
                </div>
              ))}
            </dl>
            {t.summary && (
              <div className="space-y-1">
                <p className="text-xs text-muted-foreground">Summary of the request</p>
                <p className="whitespace-pre-wrap rounded-md bg-muted/50 p-2 text-sm">
                  <bdi translate="no">{t.summary}</bdi>
                </p>
              </div>
            )}
            {t.kind === "ops_case" && (
              <p className="text-sm text-muted-foreground">
                An exception is given out, handled and closed from the exceptions list.
              </p>
            )}
          </section>
          <section className="rounded-xl border bg-card p-4 space-y-3">
            <h2 className="font-semibold">Conversation</h2>
            {t.messages.length === 0 ? (
              <p className="text-sm text-muted-foreground">Nothing here yet.</p>
            ) : (
              <ol className="space-y-3">
                {t.messages.map((m, i) => (
                  <li
                    key={`${m.at}-${i}`}
                    className={cn(
                      "rounded-md border p-3 text-sm",
                      m.internal && "border-dashed bg-muted/40",
                      m.author_type === "staff" && !m.internal && "bg-primary/5",
                    )}
                  >
                    <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                      <span className="font-medium text-foreground">
                        {AUTHOR_WORD[m.author_type] ?? m.author_type}
                      </span>
                      {m.author && <Who me={me} who={m.author} />}
                      <span>{day(m.at)}</span>
                      {m.internal && <span>Internal note (the customer does not see it)</span>}
                    </div>
                    <p className="mt-1 whitespace-pre-wrap">
                      <bdi translate="no">{m.body}</bdi>
                    </p>
                  </li>
                ))}
              </ol>
            )}
            {t.can.reply && (
              <div className="space-y-3 border-t pt-3">
                <label className="block space-y-1 text-sm">
                  <span className="block text-muted-foreground">Your reply</span>
                  <textarea
                    className="w-full rounded-md border bg-background p-2 text-sm"
                    rows={4}
                    value={body}
                    maxLength={4000}
                    onChange={(e) => setBody(e.target.value)}
                  />
                </label>
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={internal} onChange={(e) => setInternal(e.target.checked)} />
                  Internal note (the customer does not see it and is not told)
                </label>
                <div className="flex flex-wrap items-end gap-3">
                  <Pick
                    id="tk-new-state"
                    label="Then set the status to"
                    value={status || undefined}
                    onChange={(v) => setStatus(v ?? "")}
                    options={t.statuses.map((s) => ({ value: s, label: DESK_STATE_WORD[s] ?? s }))}
                  />
                  <Pick
                    id="tk-outcome"
                    label="Outcome"
                    value={outcome || undefined}
                    onChange={(v) => setOutcome(v ?? "")}
                    options={t.outcomes.map((o) => ({ value: o, label: OUTCOME_WORD[o] ?? o }))}
                  />
                  <label className="space-y-1 text-sm">
                    <span className="block text-muted-foreground">Action taken</span>
                    <Input value={action} maxLength={2000} onChange={(e) => setAction(e.target.value)} />
                  </label>
                </div>
                <Button disabled={busy || !body.trim()} onClick={() => reply.mutate()}>
                  {internal ? "Save the note" : "Send the reply"}
                </Button>
              </div>
            )}
          </section>
          <section className="rounded-xl border bg-card p-4 space-y-3">
            <h2 className="font-semibold">History</h2>
            {t.history.length === 0 ? (
              <p className="text-sm text-muted-foreground">Nothing here yet.</p>
            ) : (
              <ol className="space-y-2">
                {[...t.history].reverse().map((h, i) => (
                  <li key={`${h.at}-${i}`} className="flex flex-wrap gap-2 text-sm">
                    <span className="font-medium">{TICKET_ACTION[h.action] ?? h.action}</span>
                    {h.status && <span>{DESK_STATE_WORD[h.status] ?? h.status}</span>}
                    <span className="text-muted-foreground">{day(h.at)}</span>
                    {h.by && (
                      <bdi translate="no" className="text-muted-foreground">
                        {h.by}
                      </bdi>
                    )}
                  </li>
                ))}
              </ol>
            )}
          </section>
        </>
      )}
    </div>
  );
}
