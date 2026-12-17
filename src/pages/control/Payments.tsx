/** S-33 / S-34: the payments register and the payment-gateway messages (read only, L-06). */
import { useRef, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { saveBlob } from "@/lib/certificates";
import {
  ccApi,
  type CcMe,
  type GatewayBody,
  type GatewayFilters,
  type PayFilters,
} from "@/lib/controlApi";
import { cn } from "@/lib/utils";
import { day, errorText, money, usd } from "./fileFormat";
import { Figure, Person, Pick, Shown, State, Table } from "./fileParts";
import { PageHero } from "./PageHero";

const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

const PAY_STATES = [
  "succeeded",
  "pending",
  "requires_action",
  "failed",
  "cancelled",
] as const;
const PAY_STATE_WORD: Record<string, string> = {
  succeeded: "Succeeded",
  pending: "Pending",
  requires_action: "Waiting for the payer",
  failed: "Failed",
  cancelled: "Cancelled",
};
const METHOD_WORD: Record<string, string> = {
  card: "Card",
  crypto: "Crypto",
  bank_transfer: "Bank transfer",
  pronova: "Pronova",
  other: "Other",
};
const PURPOSE_WORD: Record<string, string> = {
  deposit: "Wallet deposit",
  investment: "Purchase of units",
  installment: "Installment down payment",
};
const MATCH_WORD: Record<string, string> = {
  none: "Not matched",
  reference: "Matched by reference",
  amount_date: "Matched by amount and date",
  manual: "Matched by hand",
};
const KINDS = ["handled", "error", "refused", "unfinished"] as const;
const KIND_WORD: Record<string, string> = {
  handled: "Handled",
  error: "Failed while handled",
  refused: "Refused (sender not verified)",
  unfinished: "Not finished",
};
const PROVIDER_WORD: Record<string, string> = {
  stripe: "Stripe",
  nowpayments: "NOWPayments",
  manual_bank: "Bank",
};
const CHANNEL_WORD: Record<string, string> = {
  payment: "Payments",
  payout: "Payouts",
};

function Chip({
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

function PeriodInputs<T extends { start?: string; end?: string }>({
  f,
  setF,
}: {
  f: T;
  setF: (f: T) => void;
}) {
  return (
    <>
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
    </>
  );
}

function Register({ me }: { me: CcMe }) {
  const [f, setF] = useState<PayFilters>({});
  const [error, setError] = useState<string | null>(null);
  const filters: PayFilters = f;
  const q = useQuery({
    queryKey: ["cc", "payments", filters],
    queryFn: () => ccApi.payments(filters),
  });
  const d = q.data;
  const all = d ? Object.values(d.counts).reduce((a, b) => a + b, 0) : 0;
  const download = async () => {
    setError(null);
    try {
      saveBlob(await ccApi.paymentsCsv(filters), "payments.csv");
    } catch (e) {
      setError(errorText(e));
    }
  };
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <PeriodInputs f={f} setF={setF} />
        <Pick
          id="pay-method"
          label="Payment method"
          value={f.method}
          onChange={(v) => setF({ ...f, method: v })}
          options={Object.entries(METHOD_WORD).map(([value, label]) => ({
            value,
            label,
          }))}
        />
        <Pick
          id="pay-purpose"
          label="Paid for"
          value={f.purpose}
          onChange={(v) => setF({ ...f, purpose: v })}
          options={Object.entries(PURPOSE_WORD).map(([value, label]) => ({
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
        {me.areas.finance?.export === true && (
          <Button size="sm" variant="outline" onClick={download}>
            <Download className="h-4 w-4 me-2" aria-hidden="true" />
            Download CSV
          </Button>
        )}
      </div>
      {error && <p className="text-sm text-destructive">{error}</p>}
      <State q={q} />
      {d && (
        <>
          <div className="grid gap-3 sm:grid-cols-3">
            {(["deposit", "investment", "installment"] as const).map((p) => (
              <Figure
                key={p}
                label={PURPOSE_WORD[p]}
                value={
                  <span>
                    {usd(d.succeeded_by_purpose[p]?.amount ?? "0")}{" "}
                    <span className="text-xs text-muted-foreground" dir="ltr">
                      ({d.succeeded_by_purpose[p]?.count ?? 0})
                    </span>
                  </span>
                }
              />
            ))}
          </div>
          <p className="text-xs text-muted-foreground">
            Money taken in by succeeded payments, in USD; a wallet deposit is
            counted apart from the funding of a purchase.
            {d.succeeded_other_currency > 0 && (
              <>
                {" "}
                <span>Payments in another currency, not added:</span>{" "}
                <span dir="ltr">{d.succeeded_other_currency}</span>
              </>
            )}
          </p>
          <div className="flex flex-wrap gap-2">
            <Chip
              on={!f.state}
              onClick={() => setF({ ...f, state: undefined })}
            >
              All <span className="text-muted-foreground">({all})</span>
            </Chip>
            {PAY_STATES.map((s) => (
              <Chip
                key={s}
                on={f.state === s}
                onClick={() => setF({ ...f, state: s })}
              >
                {PAY_STATE_WORD[s]}{" "}
                <span className="text-muted-foreground">
                  ({d.counts[s] ?? 0})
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
                  "Payment made (UTC)",
                  "Party",
                  "Payment method",
                  "Paid for",
                  "Amount",
                  "State",
                  "Reference",
                  "Credited to the wallet (UTC)",
                  "Bank statement",
                ]}
              >
                {d.rows.map((r) => (
                  <tr key={r.id} className={row}>
                    <td className={cell}>{day(r.created_at)}</td>
                    <td className={cell}>
                      <Person me={me} who={r.party} />
                    </td>
                    <td className={cell}>
                      {METHOD_WORD[r.method] ?? r.method}
                      {r.bank && (
                        <div className="text-xs text-muted-foreground">
                          <bdi translate="no">{r.bank}</bdi>
                        </div>
                      )}
                    </td>
                    <td className={cell}>
                      {PURPOSE_WORD[r.purpose] ?? r.purpose}
                    </td>
                    <td className={cell}>
                      <span dir="ltr">
                        {money(r.captured ?? r.amount, r.currency)}
                      </span>
                      {r.captured !== null && r.captured !== r.amount && (
                        <div className="text-xs text-muted-foreground">
                          <span>Asked</span>{" "}
                          <span dir="ltr">{money(r.amount, r.currency)}</span>
                        </div>
                      )}
                    </td>
                    <td className={cell}>
                      {PAY_STATE_WORD[r.state] ?? r.state}
                    </td>
                    <td className={cell}>
                      <bdi
                        translate="no"
                        className="font-mono text-xs break-all"
                      >
                        {r.reference ?? "—"}
                      </bdi>
                    </td>
                    <td className={cell}>{day(r.credited_at)}</td>
                    <td className={cell}>
                      {r.bank_match
                        ? (MATCH_WORD[r.bank_match] ?? r.bank_match)
                        : "—"}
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

function Messages() {
  const [f, setF] = useState<GatewayFilters>({});
  const [open, setOpen] = useState<GatewayBody | null>(null);
  const [error, setError] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ["cc", "gateway", f],
    queryFn: () => ccApi.gatewayMessages(f),
  });
  // a message opened under other filters is closed with them
  // each opening is numbered: an answer that arrives after the filters changed (or after a
  // later opening) is dropped
  const asked = useRef(0);
  const pick = (next: GatewayFilters) => {
    asked.current += 1;
    setOpen(null);
    setError(null);
    setF(next);
  };
  const d = q.data;
  const all = d ? Object.values(d.counts).reduce((a, b) => a + b, 0) : 0;
  const show = async (id: string) => {
    setError(null);
    const mine = ++asked.current;
    try {
      const body = await ccApi.gatewayMessage(id);
      if (mine === asked.current) setOpen(body);
    } catch (e) {
      if (mine === asked.current) setError(errorText(e));
    }
  };
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <PeriodInputs f={f} setF={pick} />
        <Pick
          id="gw-provider"
          label="Gateway"
          value={f.provider}
          onChange={(v) => pick({ ...f, provider: v })}
          options={[
            { value: "stripe", label: "Stripe" },
            { value: "nowpayments", label: "NOWPayments" },
          ]}
        />
        <Pick
          id="gw-channel"
          label="Channel"
          value={f.channel}
          onChange={(v) => pick({ ...f, channel: v })}
          options={Object.entries(CHANNEL_WORD).map(([value, label]) => ({
            value,
            label,
          }))}
        />
      </div>
      <p className="text-xs text-muted-foreground">
        Every message a payment gateway sent, kept as it arrived. A message can
        carry personal and bank data: opening one is recorded in the audit log.
      </p>
      {error && <p className="text-sm text-destructive">{error}</p>}
      <State q={q} />
      {d && (
        <>
          <div className="flex flex-wrap gap-2">
            <Chip on={!f.kind} onClick={() => pick({ ...f, kind: undefined })}>
              All <span className="text-muted-foreground">({all})</span>
            </Chip>
            {KINDS.map((k) => (
              <Chip
                key={k}
                on={f.kind === k}
                onClick={() => pick({ ...f, kind: k })}
              >
                {KIND_WORD[k]}{" "}
                <span className="text-muted-foreground">
                  ({d.counts[k] ?? 0})
                </span>
              </Chip>
            ))}
          </div>
          {open && (
            <div className="space-y-2 rounded-md border p-3">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-medium">
                  The message as it arrived
                </h3>
                <button
                  type="button"
                  aria-label="Close"
                  onClick={() => setOpen(null)}
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              </div>
              {open.truncated && (
                <p className="text-xs text-muted-foreground">
                  Only the start of this message was kept.
                </p>
              )}
              <pre
                dir="ltr"
                translate="no"
                className="max-h-80 overflow-auto whitespace-pre-wrap break-all text-xs"
              >
                {open.body}
              </pre>
            </div>
          )}
          {d.rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">Nothing here yet.</p>
          ) : (
            <>
              <Shown shown={d.rows.length} total={d.total} />
              <Table
                head={[
                  "Received (UTC)",
                  "Gateway",
                  "Channel",
                  "Event",
                  "Outcome",
                  "Payment",
                  "Message",
                ]}
              >
                {d.rows.map((r) => (
                  <tr key={r.id} className={row}>
                    <td className={cell}>{day(r.received_at)}</td>
                    <td className={cell}>
                      {PROVIDER_WORD[r.provider] ?? r.provider}
                    </td>
                    <td className={cell}>
                      {CHANNEL_WORD[r.channel] ?? r.channel}
                    </td>
                    <td className={cell}>
                      <bdi translate="no" className="font-mono text-xs">
                        {r.event_key ?? "—"}
                      </bdi>
                    </td>
                    <td className={cell}>
                      {KIND_WORD[r.kind] ?? r.kind}
                      {(r.error || r.outcome) && (
                        <div className="text-xs text-muted-foreground">
                          <bdi translate="no">{r.error ?? r.outcome}</bdi>
                        </div>
                      )}
                    </td>
                    <td className={cell}>
                      {r.payment_key ? (
                        <>
                          <bdi translate="no" className="font-mono text-xs">
                            {r.payment_key}
                          </bdi>
                          {!r.payment_id && (
                            <div className="text-xs text-destructive">
                              No payment on the platform
                            </div>
                          )}
                        </>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className={cell}>
                      {d.opens_body ? (
                        <button
                          type="button"
                          onClick={() => show(r.id)}
                          className="text-primary hover:underline"
                        >
                          Open the message
                        </button>
                      ) : (
                        <span className="text-muted-foreground">Hidden</span>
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

export default function Payments({ me }: { me: CcMe }) {
  const [tab, setTab] = useState<"payments" | "messages">("payments");
  return (
    <div className="space-y-6">
      <PageHero>
        <h1 className="text-2xl font-semibold">Payments</h1>
      </PageHero>
      <div className="flex gap-2" role="tablist">
        <Chip on={tab === "payments"} onClick={() => setTab("payments")}>
          Payments register
        </Chip>
        <Chip on={tab === "messages"} onClick={() => setTab("messages")}>
          Gateway messages
        </Chip>
      </div>
      {tab === "payments" ? <Register me={me} /> : <Messages />}
    </div>
  );
}
