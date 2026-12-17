/** S-35 / S-36: bank statements matched to the platform's records, and the money differences. */
import { Fragment, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Upload } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { saveBlob } from "@/lib/certificates";
import {
  ccApi,
  type CcMe,
  type LineAction,
  type LineActionBody,
  type LineFilters,
  type LineState,
  type ReconRecord,
  type StatementLine,
} from "@/lib/controlApi";
import { Chip, Num } from "./BankDesk";
import { day, errorText, money, usd } from "./fileFormat";
import { Figure, Person, Pick, State, Table } from "./fileParts";
import { PageHero } from "./PageHero";

const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";
const PAGE = 100;

const STATES: LineState[] = [
  "unmatched",
  "matched",
  "duplicate",
  "reversed",
  "excluded",
];
const STATE_WORD: Record<LineState, string> = {
  unmatched: "Open, not matched",
  matched: "Matched",
  duplicate: "Duplicate",
  reversed: "Reversed",
  excluded: "Excluded",
};
const METHOD_WORD: Record<string, string> = {
  reference: "Matched automatically by reference",
  amount_date: "Matched automatically by amount, date and name",
  manual: "Matched by staff",
};
const RECORD_STATE: Record<string, string> = {
  pending: "Awaiting confirmation",
  succeeded: "Confirmed",
  pending_review: "Awaiting review",
  approved: "Approved, awaiting payment",
  processing: "Being paid",
  completed: "Paid",
};

function Record({ me, r }: { me: CcMe; r: ReconRecord }) {
  return (
    <div className="space-y-0.5">
      <div>
        {r.type === "payment" ? "Bank transfer deposit" : <Num v={r.label} />}{" "}
        <span dir="ltr">{usd(r.amount)}</span>
      </div>
      <div className="text-xs text-muted-foreground">
        <Person me={me} who={r.party} />
      </div>
      <div className="text-xs text-muted-foreground">
        {RECORD_STATE[r.state] ?? r.state} · {day(r.date)}
        {r.reference && (
          <>
            {" · "}
            <Num v={r.reference} />
          </>
        )}
      </div>
    </div>
  );
}

function LineText({ l }: { l: StatementLine }) {
  return (
    <div className="space-y-0.5">
      <bdi translate="no">{l.description ?? "—"}</bdi>
      {(l.reference || l.counterparty) && (
        <div className="text-xs text-muted-foreground">
          {l.reference && <Num v={l.reference} />}
          {l.reference && l.counterparty && " · "}
          {l.counterparty && <bdi translate="no">{l.counterparty}</bdi>}
        </div>
      )}
    </div>
  );
}

/** What staff can do with one line, by its state. */
function Work({
  me,
  line,
  onDone,
}: {
  me: CcMe;
  line: StatementLine;
  onDone: () => void;
}) {
  const qc = useQueryClient();
  const [text, setText] = useState("");
  const open = line.state === "unmatched";
  const c = useQuery({
    queryKey: ["cc", "recon-candidates", line.id],
    queryFn: () => ccApi.lineCandidates(line.id),
    enabled: open,
  });
  const run = useMutation({
    mutationFn: ({
      action,
      body,
    }: {
      action: LineAction;
      body: LineActionBody;
    }) => ccApi.lineAction(line.id, action, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["cc", "recon"] });
      qc.invalidateQueries({ queryKey: ["cc", "recon-candidates"] });
      onDone();
    },
  });
  const note = (
    <Textarea
      value={text}
      onChange={(e) => setText(e.target.value)}
      maxLength={1000}
      rows={2}
      aria-label="Note"
      placeholder={
        line.state === "matched" ? "Why the match is undone" : "Note"
      }
    />
  );
  return (
    <div className="space-y-3 rounded-md border bg-muted/30 p-3">
      {run.error && (
        <p className="text-sm text-destructive">{errorText(run.error)}</p>
      )}
      {open && (
        <>
          <State q={c} />
          {c.data && (
            <>
              <h4 className="text-sm font-medium">
                Records of the same amount, not matched yet
              </h4>
              {c.data.other_currency && c.data.records.length > 0 && (
                <p className="text-xs text-amber-700">
                  This account is not in USD and the records are in USD: match
                  only when you are sure.
                </p>
              )}
              {c.data.records.length === 0 ? (
                <p className="text-sm text-muted-foreground">
                  No record of this amount is waiting.
                </p>
              ) : (
                <ul className="space-y-2">
                  {c.data.records.map((r) => (
                    <li
                      key={r.id}
                      className="flex flex-wrap items-start justify-between gap-2"
                    >
                      <div>
                        <Record me={me} r={r} />
                        {!r.in_window && (
                          <p className="text-xs text-amber-700">
                            Its date is far from the line's date.
                          </p>
                        )}
                      </div>
                      <Button
                        size="sm"
                        disabled={run.isPending}
                        onClick={() =>
                          run.mutate({
                            action: "match",
                            body: { target_type: r.type, target_id: r.id },
                          })
                        }
                      >
                        Match to this record
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
              {c.data.reversals.length > 0 && (
                <>
                  <h4 className="text-sm font-medium">
                    Open lines that could have reversed it
                  </h4>
                  <ul className="space-y-2">
                    {c.data.reversals.map((x) => (
                      <li
                        key={x.id}
                        className="flex flex-wrap items-start justify-between gap-2"
                      >
                        <div className="text-sm">
                          {day(x.booked_on)} ·{" "}
                          <span dir="ltr">{money(x.amount, x.currency)}</span>
                          <LineText l={x} />
                        </div>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={run.isPending}
                          onClick={() =>
                            run.mutate({
                              action: "reverse",
                              body: {
                                other_line_id: x.id,
                                text: text || undefined,
                              },
                            })
                          }
                        >
                          Pair as a reversal
                        </Button>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </>
          )}
          <h4 className="text-sm font-medium">
            Not a customer movement (a bank charge, an internal transfer)
          </h4>
          {note}
          <Button
            size="sm"
            variant="outline"
            disabled={run.isPending || !text.trim()}
            onClick={() => run.mutate({ action: "exclude", body: { text } })}
          >
            Exclude with this note
          </Button>
        </>
      )}
      {line.state === "matched" && (
        <>
          {note}
          <Button
            size="sm"
            variant="outline"
            disabled={run.isPending || !text.trim()}
            onClick={() => run.mutate({ action: "unmatch", body: { text } })}
          >
            Undo the match
          </Button>
        </>
      )}
      {(line.state === "excluded" ||
        line.state === "reversed" ||
        line.state === "duplicate") && (
        <>
          {note}
          <Button
            size="sm"
            variant="outline"
            disabled={run.isPending}
            onClick={() =>
              run.mutate({
                action: "reopen",
                body: { text: text || undefined },
              })
            }
          >
            Reopen
          </Button>
        </>
      )}
    </div>
  );
}

function ImportBox({
  accounts,
}: {
  accounts: { id: string; label: string | null }[];
}) {
  const qc = useQueryClient();
  const file = useRef<HTMLInputElement>(null);
  const [account, setAccount] = useState<string | undefined>(accounts[0]?.id);
  const [order, setOrder] = useState<string | undefined>();
  const [chosen, setChosen] = useState<File | null>(null);
  const imp = useMutation({
    mutationFn: () =>
      ccApi.importStatement(account as string, chosen as File, order),
    onSuccess: () => {
      setChosen(null);
      if (file.current) file.current.value = "";
      qc.invalidateQueries({ queryKey: ["cc", "recon"] });
    },
  });
  const again = useMutation({
    mutationFn: () => ccApi.autoMatch(account as string),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["cc", "recon"] }),
  });
  if (accounts.length === 0)
    return (
      <p className="text-sm text-muted-foreground">
        The platform has no bank account to import a statement for.
      </p>
    );
  return (
    <div className="space-y-3 rounded-md border p-4">
      <h2 className="text-lg font-medium">Import a bank statement</h2>
      <p className="text-xs text-muted-foreground">
        A CSV or Excel file as the bank gives it, up to 5 MB. Every line is kept
        as written; lines an earlier statement already brought are marked
        duplicate, then lines are matched to deposit claims and withdrawals
        where only one record fits. Matching never confirms a deposit or pays a
        withdrawal.
      </p>
      <div className="flex flex-wrap items-end gap-3">
        <Pick
          id="recon-import-account"
          label="Platform bank account"
          value={account}
          onChange={(v) => setAccount(v ?? accounts[0]?.id)}
          options={accounts.map((a) => ({
            value: a.id,
            label: a.label ?? a.id,
          }))}
        />
        <label className="space-y-1 text-sm">
          <span className="block text-muted-foreground">Dates written as</span>
          <select
            className="h-9 w-44 rounded-md border bg-background px-2"
            value={order ?? ""}
            onChange={(e) => setOrder(e.target.value || undefined)}
          >
            <option value="">Read from the file</option>
            <option value="dmy">Day / month / year</option>
            <option value="mdy">Month / day / year</option>
          </select>
        </label>
        <Input
          ref={file}
          type="file"
          accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
          className="w-72"
          aria-label="Statement file"
          onChange={(e) => setChosen(e.target.files?.[0] ?? null)}
        />
        <Button
          disabled={!account || !chosen || imp.isPending}
          onClick={() => imp.mutate()}
        >
          <Upload className="h-4 w-4 me-2" aria-hidden="true" />
          Import
        </Button>
        <Button
          variant="outline"
          disabled={!account || again.isPending}
          onClick={() => again.mutate()}
        >
          Match again automatically
        </Button>
      </div>
      {imp.error && (
        <p className="text-sm text-destructive">{errorText(imp.error)}</p>
      )}
      {imp.data && (
        <p className="text-sm">
          <span>Imported:</span>{" "}
          <span dir="ltr">
            {imp.data.lines} / {imp.data.by_state.matched} /{" "}
            {imp.data.by_state.duplicate}
          </span>{" "}
          <span className="text-muted-foreground">
            (lines / matched / duplicates)
          </span>
          {imp.data.skipped_rows > 0 && (
            <span className="text-muted-foreground">
              {" "}
              · <span>Rows skipped (no amount):</span>{" "}
              <span dir="ltr">{imp.data.skipped_rows}</span>
            </span>
          )}
        </p>
      )}
      {again.data && (
        <p className="text-sm">
          <span>Lines matched now:</span>{" "}
          <span dir="ltr">{again.data.matched}</span>
        </p>
      )}
    </div>
  );
}

export default function Reconciliation({ me }: { me: CcMe }) {
  const [params] = useSearchParams();
  const fromUrl = params.get("state");
  const [f, setF] = useState<LineFilters>(() => ({
    ...(STATES.includes(fromUrl as LineState)
      ? { state: fromUrl as LineState }
      : {}),
    ...(params.get("account")
      ? { account: params.get("account") as string }
      : {}),
  }));
  const [offset, setOffset] = useState(0);
  const [working, setWorking] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const canAct = me.areas.finance?.access === "act";
  const pick = (next: LineFilters) => {
    setF(next);
    setOffset(0);
    setWorking(null);
  };
  const st = useQuery({
    queryKey: ["cc", "recon", "statements"],
    queryFn: () => ccApi.statements(),
  });
  const q = useQuery({
    queryKey: ["cc", "recon", "lines", f, offset],
    queryFn: () => ccApi.statementLines(f, PAGE, offset),
  });
  const d = q.data;
  const all = d ? Object.values(d.counts).reduce((a, b) => a + b, 0) : 0;
  const statementName = st.data?.rows.find(
    (r) => r.id === f.statement,
  )?.file_name;
  const download = async () => {
    setError(null);
    try {
      saveBlob(await ccApi.statementLinesCsv(f), "bank-lines.csv");
    } catch (e) {
      setError(errorText(e));
    }
  };
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold">Bank reconciliation</h1>
          <div className="flex flex-wrap items-center gap-3">
            <Link
              to="/control-center/differences"
              className="text-sm text-primary hover:underline"
            >
              Money differences
            </Link>
            {me.areas.finance?.export === true && (
              <Button size="sm" variant="outline" onClick={download}>
                <Download className="h-4 w-4 me-2" aria-hidden="true" />
                Download CSV
              </Button>
            )}
          </div>
        </div>
      </PageHero>
      {error && <p className="text-sm text-destructive">{error}</p>}
      <State q={st} />
      {st.data && canAct && <ImportBox accounts={st.data.accounts} />}
      {st.data && (
        <section className="space-y-2">
          <h2 className="text-lg font-medium">Statements imported</h2>
          {st.data.rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No statement has been imported yet.
            </p>
          ) : (
            <Table
              head={[
                "File",
                "Platform bank account",
                "Period",
                "Lines",
                "Matched",
                "Open lines",
                "Duplicates",
                "Imported by",
              ]}
            >
              {st.data.rows.map((r) => (
                <tr key={r.id} className={row}>
                  <td className={cell}>
                    <button
                      type="button"
                      className="text-primary hover:underline"
                      onClick={() => pick({ ...f, statement: r.id })}
                    >
                      <bdi translate="no">{r.file_name}</bdi>
                    </button>
                  </td>
                  <td className={cell}>
                    <Num v={r.account} />
                  </td>
                  <td className={cell}>
                    {day(r.period_from)} – {day(r.period_to)}
                  </td>
                  <td className={cell} dir="ltr">
                    {r.lines}
                  </td>
                  <td className={cell} dir="ltr">
                    {r.by_state.matched}
                  </td>
                  <td className={cell} dir="ltr">
                    {r.by_state.unmatched}
                  </td>
                  <td className={cell} dir="ltr">
                    {r.by_state.duplicate}
                  </td>
                  <td className={cell}>
                    {r.imported_by ? (
                      <bdi translate="no">{r.imported_by}</bdi>
                    ) : (
                      "—"
                    )}
                    <div className="text-xs text-muted-foreground">
                      {day(r.imported_at)}
                    </div>
                  </td>
                </tr>
              ))}
            </Table>
          )}
        </section>
      )}

      <section className="space-y-3">
        <h2 className="text-lg font-medium">Statement lines</h2>
        <div className="flex flex-wrap items-end gap-3">
          {st.data && (
            <Pick
              id="recon-account"
              label="Platform bank account"
              value={f.account}
              onChange={(v) => pick({ ...f, account: v })}
              options={st.data.accounts.map((a) => ({
                value: a.id,
                label: a.label ?? a.id,
              }))}
            />
          )}
          <Pick
            id="recon-direction"
            label="Direction"
            value={f.direction}
            onChange={(v) =>
              pick({ ...f, direction: v as LineFilters["direction"] })
            }
            options={[
              { value: "in", label: "Money in" },
              { value: "out", label: "Money out" },
            ]}
          />
          <label className="space-y-1 text-sm">
            <span className="block text-muted-foreground">From</span>
            <Input
              type="date"
              value={f.start ?? ""}
              onChange={(e) =>
                pick({ ...f, start: e.target.value || undefined })
              }
            />
          </label>
          <label className="space-y-1 text-sm">
            <span className="block text-muted-foreground">To</span>
            <Input
              type="date"
              value={f.end ?? ""}
              onChange={(e) => pick({ ...f, end: e.target.value || undefined })}
            />
          </label>
        </div>
        {f.statement && (
          <p className="text-sm">
            <span>Statement:</span>{" "}
            <bdi translate="no">{statementName ?? f.statement}</bdi>{" "}
            <button
              type="button"
              className="text-primary hover:underline"
              onClick={() => pick({ ...f, statement: undefined })}
            >
              Show all statements
            </button>
          </p>
        )}
        <State q={q} />
        {d && (
          <>
            <div className="flex flex-wrap gap-2">
              <Chip
                on={!f.state}
                onClick={() => pick({ ...f, state: undefined })}
              >
                All <span className="text-muted-foreground">({all})</span>
              </Chip>
              {STATES.map((s) => (
                <Chip
                  key={s}
                  on={f.state === s}
                  onClick={() => pick({ ...f, state: s })}
                >
                  {STATE_WORD[s]}{" "}
                  <span className="text-muted-foreground">
                    ({d.counts[s] ?? 0})
                  </span>
                </Chip>
              ))}
            </div>
            {d.rows.length === 0 ? (
              <p className="text-sm text-muted-foreground">Nothing here yet.</p>
            ) : (
              <Table
                head={["Booked on", "Amount", "On the statement", "Result", ""]}
              >
                {d.rows.map((l) => (
                  <Fragment key={l.id}>
                    <tr className={row}>
                      <td className={cell}>
                        {day(l.booked_on)}
                        <div className="text-xs text-muted-foreground">
                          <bdi translate="no">{l.statement}</bdi> ·{" "}
                          <span dir="ltr">#{l.row_no}</span>
                        </div>
                      </td>
                      <td className={cell} dir="ltr">
                        {money(l.amount, l.currency)}
                      </td>
                      <td className={cell}>
                        <LineText l={l} />
                      </td>
                      <td className={cell}>
                        {STATE_WORD[l.state]}
                        {l.match?.record && (
                          <div className="mt-1 text-xs">
                            <Record me={me} r={l.match.record} />
                            <div className="text-muted-foreground">
                              {METHOD_WORD[l.match.method] ?? l.match.method}
                            </div>
                          </div>
                        )}
                        {l.note && (
                          <div className="text-xs text-muted-foreground">
                            <bdi>{l.note}</bdi>
                          </div>
                        )}
                        {l.reviewed_by && (
                          <div className="text-xs text-muted-foreground">
                            <bdi translate="no">{l.reviewed_by}</bdi> ·{" "}
                            {day(l.reviewed_at)}
                          </div>
                        )}
                      </td>
                      <td className={cell}>
                        {canAct && (
                          <Button
                            size="sm"
                            variant="outline"
                            aria-expanded={working === l.id}
                            onClick={() =>
                              setWorking(working === l.id ? null : l.id)
                            }
                          >
                            {working === l.id ? "Close" : "Work on it"}
                          </Button>
                        )}
                      </td>
                    </tr>
                    {working === l.id && (
                      <tr>
                        <td colSpan={5} className="pb-3">
                          <Work
                            me={me}
                            line={l}
                            onDone={() => setWorking(null)}
                          />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </Table>
            )}
            {d.total > PAGE && (
              <div className="flex items-center gap-3 text-sm">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - PAGE))}
                >
                  Previous
                </Button>
                <span dir="ltr">
                  {offset + 1}–{Math.min(offset + PAGE, d.total)} / {d.total}
                </span>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={offset + PAGE >= d.total}
                  onClick={() => setOffset(offset + PAGE)}
                >
                  Next
                </Button>
              </div>
            )}
          </>
        )}
      </section>
    </div>
  );
}

export function MoneyDifferences({ me }: { me: CcMe }) {
  const [account, setAccount] = useState<string | undefined>();
  const [includeTest, setIncludeTest] = useState(false);
  const st = useQuery({
    queryKey: ["cc", "recon", "statements"],
    queryFn: () => ccApi.statements(),
  });
  const q = useQuery({
    queryKey: ["cc", "recon", "differences", account, includeTest],
    queryFn: () => ccApi.differences(account, includeTest),
  });
  const d = q.data;
  const lineKinds = [
    ["unmatched", "Open lines: money the bank shows that no record explains"],
    ["duplicate", "Duplicate lines"],
    ["reversed", "Reversed lines (paired)"],
    ["excluded", "Excluded lines (not customer movements)"],
  ] as const;
  const records = (
    title: string,
    part: { count: number; amount: string; rows: ReconRecord[] },
  ) => (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{title}</h2>
      <p className="text-sm">
        <span>Total:</span>{" "}
        <span dir="ltr">
          {usd(part.amount)} ({part.count})
        </span>
      </p>
      {part.rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nothing here.</p>
      ) : (
        <ul className="space-y-2">
          {part.rows.map((r) => (
            <li key={r.id} className="rounded-md border p-2 text-sm">
              <Record me={me} r={r} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold">Money differences</h1>
          <Link
            to="/control-center/reconciliation"
            className="text-sm text-primary hover:underline"
          >
            Bank reconciliation
          </Link>
        </div>
        <p className="text-xs text-muted-foreground">
          Both sides of what does not agree: statement lines no record explains,
          and the platform's records the bank does not show. A record counts only
          when a statement of its account covers its date.
        </p>
      </PageHero>
      <div className="flex flex-wrap items-end gap-3">
        {st.data && (
          <Pick
            id="diff-account"
            label="Platform bank account"
            value={account}
            onChange={setAccount}
            options={st.data.accounts.map((a) => ({
              value: a.id,
              label: a.label ?? a.id,
            }))}
          />
        )}
        <label className="flex items-center gap-2 pb-2 text-sm">
          <input
            type="checkbox"
            checked={includeTest}
            onChange={(e) => setIncludeTest(e.target.checked)}
          />
          Show test data
        </label>
      </div>
      <State q={q} />
      {d && (
        <>
          <section className="space-y-2">
            <h2 className="text-lg font-medium">On the bank statements</h2>
            <div className="grid gap-3 sm:grid-cols-2">
              {lineKinds.map(([k, label]) => (
                <Figure
                  key={k}
                  label={label}
                  value={
                    <Link
                      to={`/control-center/reconciliation?state=${k}${account ? `&account=${account}` : ""}`}
                      className="hover:underline"
                    >
                      <span dir="ltr">{d.lines[k].count}</span>
                      {d.lines[k].by_currency.map((c) => (
                        <span
                          key={c.currency}
                          className="block text-xs font-normal text-muted-foreground"
                        >
                          <span>In</span>{" "}
                          <span dir="ltr">{money(c.money_in, c.currency)}</span>{" "}
                          · <span>Out</span>{" "}
                          <span dir="ltr">
                            {money(c.money_out, c.currency)}
                          </span>
                        </span>
                      ))}
                      {d.lines[k].oldest && (
                        <span className="block text-xs font-normal text-muted-foreground">
                          <span>Oldest</span> {day(d.lines[k].oldest)}
                        </span>
                      )}
                    </Link>
                  }
                />
              ))}
            </div>
          </section>
          {records(
            "Deposits confirmed but not on a statement",
            d.deposits_not_on_statement,
          )}
          {records(
            "Withdrawals paid but not on a statement",
            d.withdrawals_not_on_statement,
          )}
        </>
      )}
    </div>
  );
}
