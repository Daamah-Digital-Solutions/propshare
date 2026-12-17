/** S-32 / S-37: bank accounts and the withdrawals desk. */
import { useState, type ReactNode } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ArrowLeft, Download } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { saveBlob } from "@/lib/certificates";
import {
  ccApi,
  type CcMe,
  type WithdrawalFile as WithdrawalFileData,
  type WithdrawalFilters,
  type WithdrawalStep,
} from "@/lib/controlApi";
import { Block, Facts, FormDialog, ReasonDialog } from "./records/common";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";
import { day, errorText, usd } from "./fileFormat";
import { Figure, Person, Pick, Shown, State, Table } from "./fileParts";
import { PageHero } from "./PageHero";

const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

const STATES = [
  "in_flight",
  "pending_review",
  "approved",
  "processing",
  "completed",
  "failed",
  "returned",
  "rejected",
] as const;
const STATE_WORD: Record<string, string> = {
  in_flight: "Not finished yet",
  pending_review: "Waiting for review",
  approved: "Approved, to be paid",
  processing: "Being paid",
  completed: "Paid",
  failed: "Payment failed",
  returned: "Returned to the wallet",
  rejected: "Refused",
};
const METHOD_WORD: Record<string, string> = {
  bank: "Bank account",
  crypto: "Crypto wallet",
};

export function Chip({
  on,
  onClick,
  children,
}: {
  on: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={cn(
        "rounded-md border px-3 py-1.5 text-sm hover:border-primary",
        on && "border-primary bg-primary/10",
      )}
    >
      {children}
    </button>
  );
}

export function Num({ v }: { v: string | null }) {
  return v ? (
    <bdi translate="no" className="font-mono text-xs break-all">
      {v}
    </bdi>
  ) : (
    <span>—</span>
  );
}

export function BankAccounts({ me }: { me: CcMe }) {
  const [includeTest, setIncludeTest] = useState(false);
  const q = useQuery({
    queryKey: ["cc", "bank-accounts", includeTest],
    queryFn: () => ccApi.bankAccounts(includeTest),
  });
  const d = q.data;
  return (
    <div className="space-y-6">
      <PageHero>
        <h1 className="text-2xl font-semibold">Bank accounts</h1>
        <p className="text-xs text-muted-foreground">
          The platform's accounts, where bank transfers are paid in, and the
          accounts the parties saved to be paid to. The payments register shows
          the platform account each bank deposit was sent to; the withdrawals show
          the account each one was paid to.
        </p>
      </PageHero>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={includeTest}
          onChange={(e) => setIncludeTest(e.target.checked)}
        />
        Show test data
      </label>
      <State q={q} />
      {d && (
        <>
          <section className="space-y-2">
            <h2 className="text-lg font-medium">The platform's accounts</h2>
            {d.platform.length === 0 ? (
              <p className="text-sm text-muted-foreground">Nothing here yet.</p>
            ) : (
              <Table
                head={[
                  "Bank",
                  "Account number",
                  "Currency",
                  "State",
                  "Deposits claimed",
                  "Deposits confirmed",
                  "Statements imported",
                ]}
              >
                {d.platform.map((a) => (
                  <tr key={a.id} className={row}>
                    <td className={cell}>
                      <bdi translate="no">{a.bank_name}</bdi>
                      {a.country && (
                        <div className="text-xs text-muted-foreground">
                          {a.country}
                        </div>
                      )}
                    </td>
                    <td className={cell}>
                      <Num v={a.number} />
                      {a.swift && (
                        <div>
                          <Num v={a.swift} />
                        </div>
                      )}
                    </td>
                    <td className={cell}>{a.currency}</td>
                    <td className={cell}>
                      {a.active ? "In use" : "Not in use"}
                    </td>
                    <td className={cell} dir="ltr">
                      {a.deposits_claimed}
                    </td>
                    <td className={cell}>
                      <span dir="ltr">{a.deposits_confirmed}</span>{" "}
                      <span className="text-xs text-muted-foreground" dir="ltr">
                        ({usd(a.confirmed_amount)})
                      </span>
                    </td>
                    <td className={cell}>
                      <span dir="ltr">{a.statements_imported}</span>
                      {a.last_import_at && (
                        <div className="text-xs text-muted-foreground">
                          {day(a.last_import_at)}
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </Table>
            )}
            {d.deposits_without_account > 0 && (
              <p className="text-xs text-muted-foreground">
                <span>Bank deposits that name no platform account:</span>{" "}
                <span dir="ltr">{d.deposits_without_account}</span>
              </p>
            )}
          </section>

          <section className="space-y-2">
            <h2 className="text-lg font-medium">The parties' bank accounts</h2>
            {d.party_banks.length === 0 ? (
              <p className="text-sm text-muted-foreground">Nothing here yet.</p>
            ) : (
              <>
                <Shown
                  shown={d.party_banks.length}
                  total={d.party_banks_total}
                />
                <Table
                  head={[
                    "Party",
                    "Bank",
                    "Account holder",
                    "Account number",
                    "Currency",
                    "Withdrawals paid to it",
                    "Last paid (UTC)",
                  ]}
                >
                  {d.party_banks.map((b) => (
                    <tr key={b.id} className={row}>
                      <td className={cell}>
                        <Person me={me} who={b.party} />
                      </td>
                      <td className={cell}>
                        <bdi translate="no">{b.label || b.bank_name}</bdi>
                        {b.default && (
                          <div className="text-xs text-muted-foreground">
                            Default
                          </div>
                        )}
                      </td>
                      <td className={cell}>
                        <bdi translate="no">{b.holder}</bdi>
                      </td>
                      <td className={cell}>
                        <Num v={b.number} />
                      </td>
                      <td className={cell}>{b.currency}</td>
                      <td className={cell} dir="ltr">
                        {b.withdrawals}
                      </td>
                      <td className={cell}>{day(b.last_used_at)}</td>
                    </tr>
                  ))}
                </Table>
              </>
            )}
          </section>

          <section className="space-y-2">
            <h2 className="text-lg font-medium">The parties' crypto wallets</h2>
            {d.party_wallets.length === 0 ? (
              <p className="text-sm text-muted-foreground">Nothing here yet.</p>
            ) : (
              <>
                <Shown
                  shown={d.party_wallets.length}
                  total={d.party_wallets_total}
                />
                <Table
                  head={[
                    "Party",
                    "Network",
                    "Address",
                    "Withdrawals paid to it",
                    "Last paid (UTC)",
                  ]}
                >
                  {d.party_wallets.map((c) => (
                    <tr key={c.id} className={row}>
                      <td className={cell}>
                        <Person me={me} who={c.party} />
                      </td>
                      <td className={cell}>
                        <bdi translate="no">{c.label || c.network}</bdi>
                      </td>
                      <td className={cell}>
                        <Num v={c.address} />
                      </td>
                      <td className={cell} dir="ltr">
                        {c.withdrawals}
                      </td>
                      <td className={cell}>{day(c.last_used_at)}</td>
                    </tr>
                  ))}
                </Table>
              </>
            )}
          </section>
        </>
      )}
    </div>
  );
}

export function WithdrawalsDesk({ me }: { me: CcMe }) {
  const [f, setF] = useState<WithdrawalFilters>({});
  const [error, setError] = useState<string | null>(null);
  const filters: WithdrawalFilters = f;
  const q = useQuery({
    queryKey: ["cc", "withdrawals", filters],
    queryFn: () => ccApi.withdrawals(filters),
  });
  const d = q.data;
  const all = d ? Object.values(d.counts).reduce((a, b) => a + b, 0) : 0;
  const inFlight = d
    ? (d.counts.pending_review ?? 0) +
      (d.counts.approved ?? 0) +
      (d.counts.processing ?? 0)
    : 0;
  const download = async () => {
    setError(null);
    try {
      saveBlob(await ccApi.withdrawalsCsv(filters), "withdrawals.csv");
    } catch (e) {
      setError(errorText(e));
    }
  };
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold">Withdrawals</h1>
          <div className="flex flex-wrap items-center gap-2">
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
      <p className="text-xs text-muted-foreground">
        Open a withdrawal by its number to see where it is paid to and to
        close it: being paid, paid with the transfer number, or failed with the
        reason.
      </p>
      <div className="flex flex-wrap items-end gap-3">
        <label className="space-y-1 text-sm">
          <span className="block text-muted-foreground">From</span>
          <Input
            type="date"
            value={f.start ?? ""}
            onChange={(e) => setF({ ...f, start: e.target.value || undefined })}
          />
        </label>
        <label className="space-y-1 text-sm">
          <span className="block text-muted-foreground">To</span>
          <Input
            type="date"
            value={f.end ?? ""}
            onChange={(e) => setF({ ...f, end: e.target.value || undefined })}
          />
        </label>
        <Pick
          id="wd-method"
          label="Paid to"
          value={f.method}
          onChange={(v) => setF({ ...f, method: v })}
          options={Object.entries(METHOD_WORD).map(([value, label]) => ({
            value,
            label,
          }))}
        />
        <label className="flex items-center gap-2 pb-2 text-sm">
          <input
            type="checkbox"
            checked={f.includeTest === true}
            onChange={(e) => setF({ ...f, includeTest: e.target.checked })}
          />
          Show test data
        </label>
      </div>
      <State q={q} />
      {d && (
        <>
          <div className="grid gap-3 sm:grid-cols-2">
            <Figure
              label="Held for withdrawals not finished"
              value={<span dir="ltr">{usd(d.in_flight)}</span>}
            />
            <Figure
              label="Paid to the people (after fees)"
              value={<span dir="ltr">{usd(d.paid_out)}</span>}
            />
          </div>
          <div className="flex flex-wrap gap-2">
            <Chip
              on={!f.state}
              onClick={() => setF({ ...f, state: undefined })}
            >
              All <span className="text-muted-foreground">({all})</span>
            </Chip>
            {STATES.map((s) => (
              <Chip
                key={s}
                on={f.state === s}
                onClick={() => setF({ ...f, state: s })}
              >
                {STATE_WORD[s]}{" "}
                <span className="text-muted-foreground">
                  ({s === "in_flight" ? inFlight : (d.counts[s] ?? 0)})
                </span>
              </Chip>
            ))}
          </div>
          {d.rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">Nothing here yet.</p>
          ) : (
            <>
              <Shown shown={d.rows.length} total={d.total} />
              <Table
                head={[
                  "Number",
                  "Date requested (UTC)",
                  "Party",
                  "Amount",
                  "Paid to the person",
                  "Paid to",
                  "State",
                  "Bank transfer / hash",
                  "Reviewed by",
                ]}
              >
                {d.rows.map((r) => (
                  <tr key={r.id} className={row}>
                    <td className={cell}>
                      <Link
                        to={`/control-center/withdrawals/${r.id}`}
                        className="text-primary hover:underline"
                      >
                        <Num v={r.reference ?? r.id.slice(0, 8)} />
                      </Link>
                    </td>
                    <td className={cell}>{day(r.created_at)}</td>
                    <td className={cell}>
                      <Person me={me} who={r.party} />
                    </td>
                    <td className={cell} dir="ltr">
                      {usd(r.amount)}
                    </td>
                    <td className={cell}>
                      <span dir="ltr">{usd(r.net)}</span>
                      {Number(r.fee) > 0 && (
                        <div className="text-xs text-muted-foreground">
                          <span>Fee</span> <span dir="ltr">{usd(r.fee)}</span>
                        </div>
                      )}
                    </td>
                    <td className={cell}>
                      {METHOD_WORD[r.method] ?? r.method}
                      {r.account && (
                        <div className="text-xs text-muted-foreground">
                          <Num v={r.account} />
                        </div>
                      )}
                    </td>
                    <td className={cell}>
                      {STATE_WORD[r.state] ?? r.state}
                      {r.failure_reason && (
                        <div className="text-xs text-destructive">
                          <bdi translate="no">{r.failure_reason}</bdi>
                        </div>
                      )}
                      {r.completed_at && (
                        <div className="text-xs text-muted-foreground">
                          {day(r.completed_at)}
                        </div>
                      )}
                    </td>
                    <td className={cell}>
                      <Num v={r.transfer_reference} />
                    </td>
                    <td className={cell}>
                      {r.reviewed_by ? (
                        <bdi translate="no">{r.reviewed_by}</bdi>
                      ) : (
                        "—"
                      )}
                      {r.reviewed_at && (
                        <div className="text-xs text-muted-foreground">
                          {day(r.reviewed_at)}
                        </div>
                      )}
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

const ACTION_WORD: Record<string, string> = {
  "withdrawal.requested": "Asked for",
  "withdrawal.submitted": "Sent to the payment provider",
  "withdrawal.submit_deferred": "Waiting to be sent",
  "withdrawal.submit_failed": "Could not be sent",
  "withdrawal.marked_processing": "Marked as being paid",
  "withdrawal.marked_paid": "Marked as paid",
  "withdrawal.marked_failed": "Marked as failed (returned)",
  "withdrawal.completed": "Paid",
  "withdrawal.reconciled_completed": "Paid",
  "withdrawal.failed": "Payment failed",
  "withdrawal.instant_failed": "Payment failed",
  "withdrawal.approved": "Approved",
  "withdrawal.rejected": "Refused",
};
const PAY_TO_WORD: Record<string, string> = {
  bank_name: "Bank",
  account_holder: "Account holder",
  iban: "IBAN",
  account_number: "Account number",
  swift_bic: "SWIFT / BIC",
  country: "Country",
  currency: "Currency",
  network: "Network",
  address: "Wallet address",
  connect_account_id: "Stripe account",
  admin_note: "Note",
};

/** A withdrawal's file: where it is paid to, its history, and the steps that close it. */
export function WithdrawalFile({ me }: { me: CcMe }) {
  const { withdrawalId = "" } = useParams();
  const qc = useQueryClient();
  const [paying, setPaying] = useState(false);
  const [failing, setFailing] = useState(false);
  const [reference, setReference] = useState("");
  const q = useQuery({
    queryKey: ["cc", "withdrawal", withdrawalId],
    queryFn: () => ccApi.withdrawal(withdrawalId),
  });
  const act = useMutation({
    mutationFn: (a: { step: WithdrawalStep; reference?: string; reason?: string }) =>
      ccApi.withdrawalStep(withdrawalId, a.step, {
        reference: a.reference,
        reason: a.reason,
      }),
    onSuccess: (w: WithdrawalFileData, a) => {
      qc.setQueryData(["cc", "withdrawal", withdrawalId], w);
      qc.invalidateQueries({ queryKey: ["cc", "withdrawals"] });
      setPaying(false);
      setFailing(false);
      setReference("");
      toast.success(
        a.step === "processing"
          ? "Marked as being paid. The member was told."
          : a.step === "paid"
            ? "Marked as paid. The member was told by notice and email."
            : "Marked as failed. The amount is back in the member's wallet.",
      );
    },
    onError: (e) => {
      toast.error(errorText(e));
      // a colleague may have closed it meanwhile: show it as it is now
      qc.invalidateQueries({ queryKey: ["cc", "withdrawal", withdrawalId] });
    },
  });
  const w = q.data;
  const anyStep = w ? Object.values(w.steps).some(Boolean) : false;
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="space-y-2">
          <Link
            to="/control-center/withdrawals"
            className="inline-flex items-center gap-1 text-sm text-primary hover:underline"
          >
            <ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
            Withdrawals
          </Link>
          <h1 className="text-2xl font-semibold">
            <span>Withdrawal</span>{" "}
            <bdi translate="no" className="font-mono">
              {w?.reference ?? ""}
            </bdi>
          </h1>
        </div>
      </PageHero>
      <State q={q} />
      {w && (
        <>
          <Block
            title="The request"
            actions={
              anyStep && (
                <>
                  {w.steps.processing && (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={act.isPending}
                      onClick={() => act.mutate({ step: "processing" })}
                    >
                      Mark as being paid
                    </Button>
                  )}
                  {w.steps.paid && (
                    <Button size="sm" disabled={act.isPending} onClick={() => setPaying(true)}>
                      Mark as paid
                    </Button>
                  )}
                  {w.steps.failed && (
                    <Button
                      size="sm"
                      variant="destructive"
                      disabled={act.isPending}
                      onClick={() => setFailing(true)}
                    >
                      Mark as failed
                    </Button>
                  )}
                </>
              )
            }
          >
            <Facts
              items={[
                ["State", STATE_WORD[w.state] ?? w.state],
                ["Party", <Person key="p" me={me} who={w.party} />],
                ["Date requested (UTC)", day(w.created_at)],
                ["Amount", <span key="a" dir="ltr">{usd(w.amount)}</span>],
                ["Fee", <span key="f" dir="ltr">{usd(w.fee)}</span>],
                ["Paid to the person", <span key="n" dir="ltr">{usd(w.net)}</span>],
                ["Paid to", METHOD_WORD[w.method] ?? w.method],
                ["Kind", w.provider === "manual" ? "Manual" : "Automatic"],
                ["Bank transfer / hash", w.transfer_reference ? <Num key="t" v={w.transfer_reference} /> : null],
                ["Failure reason", w.failure_reason ? <bdi key="r" translate="no">{w.failure_reason}</bdi> : null],
                ["Reviewed by", w.reviewed_by ? <bdi key="b" translate="no">{w.reviewed_by}</bdi> : null],
                ["Completed (UTC)", w.completed_at ? day(w.completed_at) : null],
              ]}
            />
            {w.with_provider && (
              <p className="text-sm text-muted-foreground">
                This one is with the payment provider: it settles or fails there.
              </p>
            )}
            {!anyStep && me.areas.finance?.access !== "act" && w.state !== "completed" && (
              <p className="text-sm text-muted-foreground">
                Your role reads withdrawals; a role that acts in finance closes them.
              </p>
            )}
          </Block>
          <Block title="Pay to">
            {w.pay_to.length === 0 ? (
              <p className="text-sm text-muted-foreground">Nothing recorded yet.</p>
            ) : (
              <Facts
                items={w.pay_to.map((x) => [
                  PAY_TO_WORD[x.key] ?? x.label,
                  <Num key={x.key} v={x.value} />,
                ])}
              />
            )}
            {w.account && (
              <p className="text-xs text-muted-foreground">
                <span>Saved account</span> <Num v={w.account} />
              </p>
            )}
          </Block>
          <Block title="History">
            {w.history.length === 0 ? (
              <p className="text-sm text-muted-foreground">Nothing recorded yet.</p>
            ) : (
              <ol className="space-y-2">
                {[...w.history].reverse().map((h, i) => (
                  <li key={`${h.at}-${i}`} className="flex flex-wrap gap-2 text-sm">
                    <span className="font-medium">{ACTION_WORD[h.action] ?? h.action}</span>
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
          </Block>
          <FormDialog
            open={paying}
            onOpenChange={setPaying}
            title="Mark as paid"
            submit="Mark as paid"
            busy={act.isPending || reference.trim().length < 3}
            onSubmit={() => act.mutate({ step: "paid", reference: reference.trim() })}
          >
            <div className="space-y-1 sm:col-span-2">
              <Label htmlFor="wd-ref">Bank transfer number or transaction hash</Label>
              <Input
                id="wd-ref"
                dir="ltr"
                value={reference}
                maxLength={200}
                onChange={(e) => setReference(e.target.value)}
              />
              <p className="text-xs text-muted-foreground">
                The member is told by notice and email.
              </p>
            </div>
          </FormDialog>
          <ReasonDialog
            open={failing}
            onOpenChange={setFailing}
            title="Mark as failed"
            label="Why it was not sent (the member reads this)"
            submit="Mark as failed"
            maxLength={500}
            busy={act.isPending}
            onSubmit={(reason) => act.mutate({ step: "failed", reason })}
          />
        </>
      )}
    </div>
  );
}
