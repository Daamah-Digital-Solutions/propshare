/** S-39 / S-40: the wallets, checked against their ledger, and a wallet's statement (AC-17). */
import { useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft, Download } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { saveBlob } from "@/lib/certificates";
import { ccApi, type CcMe, type Period, type WalletFilters } from "@/lib/controlApi";
import { cn } from "@/lib/utils";
import { day, errorText, usd, word } from "./fileFormat";
import { Figure, Person, Shown, State, Table } from "./fileParts";
import { PageHero } from "./PageHero";

const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

const LISTS = ["balance", "held", "mismatch", "unknown_source"] as const;
const LIST_WORD: Record<string, string> = {
  balance: "Has a balance",
  held: "Has money held",
  mismatch: "Does not agree with its ledger",
  unknown_source: "Has entries without a source",
};

// the event behind a wallet entry (DF-03, app/core/sources.py)
const SOURCE_WORD: Record<string, string> = {
  payment: "A payment",
  investment: "Purchase",
  installment_payment: "Installment payment",
  ownership_ledger: "Reinvestment",
  secondary_trade: "Secondary market trade",
  lp_position: "Liquidity provider buyback",
  transfer: "Transfer",
  scheduled_gift: "Gift",
  family_transfer: "Family transfer",
  family_return_allocation: "Family returns allocation",
  family_member: "Returns released to a family member",
  estate_transfer: "Estate transfer",
  withdrawal: "Withdrawal",
  broker_commission: "Broker commission",
  distribution_item: "Return distribution",
};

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

/** A difference: nothing when zero, in red otherwise. */
function Diff({ v }: { v: string }) {
  return Number(v) === 0 ? (
    <span className="text-muted-foreground">—</span>
  ) : (
    <span className="text-destructive" dir="ltr">
      {usd(v)}
    </span>
  );
}

export function WalletList({ me }: { me: CcMe }) {
  const [f, setF] = useState<WalletFilters>({});
  const [error, setError] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["cc", "wallets", f], queryFn: () => ccApi.wallets(f) });
  const d = q.data;
  const download = async () => {
    setError(null);
    try {
      saveBlob(await ccApi.walletsCsv(f), "wallets.csv");
    } catch (e) {
      setError(errorText(e));
    }
  };
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold">Wallets</h1>
          {me.areas.finance?.export === true && (
            <Button size="sm" variant="outline" onClick={download}>
              <Download className="h-4 w-4 me-2" aria-hidden="true" />
              Download CSV
            </Button>
          )}
        </div>
      </PageHero>
      {error && <p className="text-sm text-destructive">{error}</p>}
      <p className="text-xs text-muted-foreground">
        Each wallet is checked against its ledger: the balance against the sum of its entries, and the money held against
        the withdrawals still in flight. Amounts are in USD.
      </p>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={f.includeTest === true}
          onChange={(e) => setF({ ...f, includeTest: e.target.checked })}
        />
        Show test data
      </label>
      <State q={q} />
      {d && (
        <>
          <div className="grid gap-3 sm:grid-cols-3">
            <Figure label="Wallets" value={<span dir="ltr">{d.wallets.toLocaleString()}</span>} />
            <Figure label="Available" value={<span dir="ltr">{usd(d.available)}</span>} />
            <Figure label="Held amount" value={<span dir="ltr">{usd(d.held)}</span>} />
          </div>
          <div className="flex flex-wrap gap-2">
            <Chip on={!f.has} onClick={() => setF({ ...f, has: undefined })}>
              All <span className="text-muted-foreground">({d.wallets})</span>
            </Chip>
            {LISTS.map((k) => (
              <Chip key={k} on={f.has === k} onClick={() => setF({ ...f, has: k })}>
                {LIST_WORD[k]} <span className="text-muted-foreground">({d.lists[k] ?? 0})</span>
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
                  "Account holder",
                  "Available",
                  "Held amount",
                  "Difference to the ledger",
                  "Difference to the withdrawals",
                  "Entries without a source",
                  "Last entry (UTC)",
                  "",
                ]}
              >
                {d.rows.map((r) => (
                  <tr key={r.id} className={row}>
                    <td className={cell}>
                      <Person me={me} who={r} />
                    </td>
                    <td className={cell} dir="ltr">
                      {usd(r.available)}
                    </td>
                    <td className={cell} dir="ltr">
                      {usd(r.held)}
                    </td>
                    <td className={cell}>
                      <Diff v={r.difference} />
                    </td>
                    <td className={cell}>
                      <Diff v={r.held_difference} />
                    </td>
                    <td className={cell}>{r.unknown_entries || "—"}</td>
                    <td className={cell}>{day(r.last_entry_at)}</td>
                    <td className={cell}>
                      <Link to={`/control-center/wallets/${r.id}`} className="text-primary hover:underline">
                        Statement
                      </Link>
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

export function WalletStatement({ me }: { me: CcMe }) {
  const { id = "" } = useParams();
  // the last 90 days to start with: a busy wallet's whole history can pass the entries cap
  const [p, setP] = useState<Period>(() => {
    const today = new Date();
    const from = new Date(today.getTime() - 90 * 86_400_000);
    return { start: from.toISOString().slice(0, 10), end: today.toISOString().slice(0, 10) };
  });
  const q = useQuery({ queryKey: ["cc", "wallet", id, p], queryFn: () => ccApi.walletStatement(id, p) });
  const d = q.data;
  return (
    <div className="space-y-6">
      <Link to="/control-center/wallets" className="inline-flex items-center gap-1 text-sm hover:underline">
        <ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
        Wallets
      </Link>
      <PageHero>
        <h1 className="text-2xl font-semibold">Wallet statement</h1>
      </PageHero>
      {d && (
        <div className="text-sm">
          <Person me={me} who={d.party} />
        </div>
      )}
      <div className="flex flex-wrap items-end gap-3">
        <label className="space-y-1 text-sm">
          <span className="block text-muted-foreground">From</span>
          <Input type="date" value={p.start ?? ""} onChange={(e) => setP({ ...p, start: e.target.value || undefined })} />
        </label>
        <label className="space-y-1 text-sm">
          <span className="block text-muted-foreground">To</span>
          <Input type="date" value={p.end ?? ""} onChange={(e) => setP({ ...p, end: e.target.value || undefined })} />
        </label>
      </div>
      <State q={q} />
      {d && (
        <>
          <div className="grid gap-3 sm:grid-cols-4">
            <Figure label="Opening balance" value={<span dir="ltr">{usd(d.opening)}</span>} />
            <Figure label="Money in" value={<span dir="ltr">{usd(d.money_in)}</span>} />
            <Figure label="Money out" value={<span dir="ltr">{usd(d.money_out)}</span>} />
            <Figure label="Closing balance" value={<span dir="ltr">{usd(d.closing)}</span>} />
          </div>
          <div
            className={cn(
              "rounded-md border p-3 text-sm",
              d.ties_to_wallet ? "border-emerald-300" : "border-destructive text-destructive",
            )}
          >
            {d.ties_to_wallet ? (
              <span>The ledger, read forward, reaches the wallet's balance.</span>
            ) : (
              <span>
                <span>The ledger does not reach the wallet's balance. Difference:</span>{" "}
                <span dir="ltr">{usd(d.difference)}</span>
              </span>
            )}
            <div className="mt-1 text-xs text-muted-foreground">
              <span>Balance now</span> <span dir="ltr">{usd(d.balance_now)}</span> · <span>Held for withdrawals now</span>{" "}
              <span dir="ltr">{usd(d.held_now)}</span>
              {d.unknown_entries > 0 && (
                <>
                  {" "}
                  · <span>Entries without a source:</span> <span dir="ltr">{d.unknown_entries}</span>
                </>
              )}
            </div>
          </div>
          {d.entries.length === 0 ? (
            <p className="text-sm text-muted-foreground">No entries in this period.</p>
          ) : (
            <Table head={["Date (UTC)", "Entry type", "Description", "Amount", "Balance after", "State", "Source"]}>
              {d.entries.map((e) => (
                <tr key={e.id} className={row}>
                  <td className={cell}>{day(e.at)}</td>
                  <td className={cell}>{word(e.type)}</td>
                  <td className={cell}>
                    <bdi translate="no">{e.description ?? "—"}</bdi>
                  </td>
                  <td className={cell} dir="ltr">
                    {usd(e.amount)}
                  </td>
                  <td className={cell} dir="ltr">
                    {usd(e.running)}
                  </td>
                  <td className={cell}>{word(e.status)}</td>
                  <td className={cell}>
                    {e.source_type ? (SOURCE_WORD[e.source_type] ?? e.source_type) : <span className="text-destructive">Unknown</span>}
                  </td>
                </tr>
              ))}
            </Table>
          )}
        </>
      )}
    </div>
  );
}
