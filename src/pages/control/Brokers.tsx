/** S-24 / S-25 / S-26: brokers, their referrals and commissions. */
import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Download } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { saveBlob } from "@/lib/certificates";
import {
  ccApi,
  type BrokerLeadRow,
  type BrokerScope,
  type CcMe,
  type CommissionState,
  type Period,
} from "@/lib/controlApi";
import { cn } from "@/lib/utils";
import { COMMISSION_EVENT, COMMISSION_STATE, LEAD_KIND, LEAD_STATE, REFERRAL_STATE } from "./brokerWords";
import { day, errorText, money } from "./fileFormat";
import { Field, Figure, Person, Shown, State, Table } from "./fileParts";
import { PageHero } from "./PageHero";

const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

const downloads = (me: CcMe) => me.areas.parties?.export === true || me.areas.finance?.export === true;

function DownloadButton({ run, file }: { run: () => Promise<Blob>; file: string }) {
  const [error, setError] = useState<string | null>(null);
  const go = async () => {
    setError(null);
    try {
      saveBlob(await run(), file);
    } catch (e) {
      setError(errorText(e));
    }
  };
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" variant="outline" onClick={go}>
        <Download className="h-4 w-4 me-2" aria-hidden="true" />
        Download CSV
      </Button>
      {error && <span className="text-sm text-destructive">{error}</span>}
    </div>
  );
}

const usd = (v: string) => <span dir="ltr">{money(v, "USD")}</span>;

// ---------------------------------------------------------------- list (S-24)
export function BrokerList({ me }: { me: CcMe }) {
  // the filters live in the address: a broker's file gets them, and Back keeps them
  const [params, setParams] = useSearchParams();
  const withTest = params.get("include_test") === "true";
  const period: Period = { start: params.get("start") ?? undefined, end: params.get("end") ?? undefined };
  const setScope = (s: BrokerScope) => setParams(new URLSearchParams(scopeSearch(s).slice(1)), { replace: true });
  const setWithTest = (v: boolean) => setScope({ ...period, includeTest: v });
  const setPeriod = (p: Period) => setScope({ ...p, includeTest: withTest });
  const q = useQuery({
    queryKey: ["cc", "brokers", withTest, period],
    queryFn: () => ccApi.brokers(withTest, period),
  });
  const d = q.data;
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold">Brokers</h1>
          {downloads(me) && <DownloadButton run={() => ccApi.brokersCsv(withTest, period)} file="brokers.csv" />}
        </div>
      </PageHero>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={withTest} onChange={(e) => setWithTest(e.target.checked)} />
        Show test data
      </label>
      <div className="flex flex-wrap items-end gap-3">
        <label className="space-y-1 text-sm">
          <span className="block text-muted-foreground">From</span>
          <Input
            type="date"
            value={period.start ?? ""}
            onChange={(e) => setPeriod({ ...period, start: e.target.value || undefined })}
          />
        </label>
        <label className="space-y-1 text-sm">
          <span className="block text-muted-foreground">To</span>
          <Input
            type="date"
            value={period.end ?? ""}
            onChange={(e) => setPeriod({ ...period, end: e.target.value || undefined })}
          />
        </label>
        <span className="text-xs text-muted-foreground">
          Without dates: all time. With dates: the referrals, property referrals and commissions made in the period.
        </span>
      </div>
      <State q={q} empty={d?.rows.length === 0} />
      {d && (
        <>
          <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <Figure label="Brokers" value={d.total} />
            <Figure label="Investor referrals" value={d.referrals.investors} />
            <Figure label="Property referrals" value={d.referrals.properties} />
            <Figure label="Accrued" value={usd(d.commissions.accrued)} />
            <Figure label="Approved" value={usd(d.commissions.approved)} />
            <Figure label="Paid" value={usd(d.commissions.paid)} />
          </div>
          <p className="text-xs text-muted-foreground">
            Commissions are paid into the broker's wallet as soon as the purchase or the installment is confirmed, so
            none waits for approval.{" "}
            {withTest
              ? "Test accounts and their clients are counted."
              : "Test accounts and the referrals and commissions of test clients are left out."}
          </p>
          {d.rows.length > 0 && (
            <>
              <Shown shown={d.rows.length} total={d.total} />
              <Table
                head={["Broker", "Account state", "Codes", "Investor referrals", "Property referrals", "Commissions paid", "Joined (UTC)"]}
              >
                {d.rows.map((b) => (
                  <tr key={b.id} className={row}>
                    <td className={cell}>
                      <Link to={`/control-center/brokers/${b.id}${scopeSearch({ ...period, includeTest: withTest })}`} className="font-medium hover:underline">
                        <bdi translate="no">{b.name || b.email || b.id}</bdi>
                      </Link>
                      {b.name && b.email && (
                        <div className="text-xs text-muted-foreground" translate="no" dir="ltr">
                          {b.email}
                        </div>
                      )}
                    </td>
                    <td className={cell}>{b.account === "closed" ? "Closed" : "Active"}</td>
                    <td className={cell} translate="no" dir="ltr">
                      {b.codes.join(" ") || "—"}
                    </td>
                    <td className={cell}>{b.investors}</td>
                    <td className={cell}>{b.properties}</td>
                    <td className={cell}>{usd(b.commissions.paid)}</td>
                    <td className={cell}>{day(b.joined_at)}</td>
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

// ---------------------------------------------------------------- file (S-24 / S-25 / S-26)
type BrokerTab = "referrals" | "commissions";

/** The list's period and test-data choice, carried to a broker's file in the address. */
function scopeSearch(p: BrokerScope): string {
  const q = new URLSearchParams();
  if (p.start) q.set("start", p.start);
  if (p.end) q.set("end", p.end);
  if (p.includeTest) q.set("include_test", "true");
  const s = q.toString();
  return s ? `?${s}` : "";
}

export function BrokerFile({ me }: { me: CcMe }) {
  const { brokerId = "" } = useParams();
  const [params] = useSearchParams();
  const period: BrokerScope = {
    start: params.get("start") ?? undefined,
    end: params.get("end") ?? undefined,
    includeTest: params.get("include_test") === "true",
  };
  const [tab, setTab] = useState<BrokerTab>("referrals");
  const q = useQuery({
    queryKey: ["cc", "broker", brokerId, period],
    queryFn: () => ccApi.broker(brokerId, period),
  });
  const b = q.data;
  const finance = (me.areas.finance?.access ?? "none") !== "none";
  return (
    <div className="space-y-6">
      <Link to={`/control-center/brokers${scopeSearch(period)}`} className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
        Brokers
      </Link>
      <State q={q} />
      {b && (
        <>
          <PageHero>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h1 className="text-2xl font-semibold">
                <bdi translate="no">{b.name || b.email || b.id}</bdi>
                {b.test && (
                  <Badge variant="outline" className="ms-2">
                    Test data
                  </Badge>
                )}
              </h1>
              {downloads(me) && (
                <DownloadButton
                  run={() => ccApi.brokerStatementCsv(b.id, period)}
                  file={`broker-${b.id.slice(0, 8)}.csv`}
                />
              )}
            </div>
          </PageHero>
          <p className="text-sm text-muted-foreground">
            {period.start || period.end ? (
              <>
                <span>Referrals and commissions in the period</span>{" "}
                <span dir="ltr">
                  {period.start ?? "…"} – {period.end ?? "…"}
                </span>
                <span>. The wallet and the withdrawals are as they stand now.</span>
              </>
            ) : (
              "All time. The wallet and the withdrawals are as they stand now."
            )}
            {period.includeTest && <span className="ms-1">Test data included.</span>}
          </p>
          <dl className="grid gap-4 sm:grid-cols-4">
            <Field label="Email">
              <span translate="no" dir="ltr">
                {b.email ?? "—"}
              </span>
            </Field>
            <Field label="Phone">
              <span translate="no" dir="ltr">
                {b.phone ?? "—"}
              </span>
            </Field>
            <Field label="Account state">{b.account === "closed" ? "Closed" : "Active"}</Field>
            <Field label="Broker role">{b.role ? "Granted" : "Not granted"}</Field>
            <Field label="Referral codes">
              <span translate="no" dir="ltr">
                {b.codes.join(" ") || "—"}
              </span>
            </Field>
            <Field label="Joined (UTC)">{day(b.joined_at)}</Field>
            <Field label="Investor file">
              <Person me={me} who={{ id: b.id, name: b.name, email: b.email }} />
            </Field>
          </dl>
          <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <Figure label="Investor referrals" value={b.investors} />
            <Figure label="Invited, not signed up" value={b.invited} />
            <Figure label="Property referrals" value={b.properties} />
            <Figure label="Accrued" value={usd(b.commissions.accrued)} />
            <Figure label="Approved" value={usd(b.commissions.approved)} />
            <Figure label="Paid" value={usd(b.commissions.paid)} />
            <Figure label="Remaining" value={usd(b.remaining)} />
            <Figure label="Basis of the commissions" value={usd(b.basis)} />
          </div>
          {b.settlement && (
            <div className="rounded-lg border p-3 text-sm space-y-2">
              <div className="font-medium">The broker's wallet</div>
              <p className="text-muted-foreground">
                Each commission is paid into the broker's wallet; the money leaves through the broker's own
                withdrawals. These figures are the whole wallet, with anything else it holds.
              </p>
              <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-5">
                <Figure label="Wallet balance now" value={usd(b.settlement.wallet_balance)} />
                <Figure label="Withdrawn" value={usd(b.settlement.withdrawn)} />
                <Figure label="Completed withdrawals" value={b.settlement.withdrawals} />
                <Figure label="Amount in withdrawals in progress" value={usd(b.settlement.in_progress)} />
                <Figure label="Withdrawals in progress (count)" value={b.settlement.withdrawals_in_progress} />
              </div>
              {finance && (
                <Link to={`/control-center/investors/${b.id}?tab=payouts`} className="text-primary hover:underline">
                  The withdrawals, the accounts they went to and their bank references
                </Link>
              )}
            </div>
          )}
          <div className="flex flex-wrap gap-2" role="tablist">
            {(
              [
                ["referrals", "Referrals"],
                ["commissions", "Commissions"],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={tab === key}
                onClick={() => setTab(key)}
                className={cn(
                  "rounded-md border px-3 py-1.5 text-sm hover:border-primary",
                  tab === key && "border-primary bg-primary/10",
                )}
              >
                {label}
              </button>
            ))}
          </div>
          {tab === "referrals" ? (
            <Referrals id={b.id} me={me} period={period} />
          ) : (
            <Commissions id={b.id} me={me} period={period} />
          )}
        </>
      )}
    </div>
  );
}

function Referrals({ id, me, period }: { id: string; me: CcMe; period: BrokerScope }) {
  const q = useQuery({
    queryKey: ["cc", "broker", id, "referrals", period],
    queryFn: () => ccApi.brokerReferrals(id, period),
  });
  const d = q.data;
  return (
    <div className="space-y-4">
      <State q={q} />
      {d && (
        <>
          <h2 className="text-lg font-medium">Investors</h2>
          {d.investors.length === 0 ? (
            <p className="text-sm text-muted-foreground">No investor signed up with this broker's code.</p>
          ) : (
            <>
              <Shown shown={d.investors.length} total={d.investors_total} />
              <Table head={["Investor", "Code", "Signed up (UTC)", "Where it stands", "Operations", "Their value", "Commission"]}>
                {d.investors.map((r) => (
                  <tr key={r.id} className={row}>
                    <td className={cell}>
                      <Person me={me} who={r.client} />
                      {r.test && (
                        <Badge variant="outline" className="ms-2">
                          Test data
                        </Badge>
                      )}
                    </td>
                    <td className={cell} translate="no" dir="ltr">
                      {r.code ?? "—"}
                    </td>
                    <td className={cell}>{day(r.at)}</td>
                    <td className={cell}>{REFERRAL_STATE[r.state] ?? r.state}</td>
                    <td className={cell}>{r.operations}</td>
                    <td className={cell}>{usd(r.operations_value)}</td>
                    <td className={cell}>{usd(r.commission)}</td>
                  </tr>
                ))}
              </Table>
            </>
          )}
          {d.invited.length > 0 && (
            <>
              <h2 className="text-lg font-medium">Invited, not signed up</h2>
              <Shown shown={d.invited.length} total={d.invited_total} />
              <Leads rows={d.invited} />
            </>
          )}
          {d.cancelled.length > 0 && (
            <>
              <h2 className="text-lg font-medium">Cancelled invitations</h2>
              <Shown shown={d.cancelled.length} total={d.cancelled_total} />
              <Leads rows={d.cancelled} />
            </>
          )}
          <h2 className="text-lg font-medium">Properties and projects</h2>
          {d.properties.length === 0 ? (
            <p className="text-sm text-muted-foreground">This broker has not brought a property or a project.</p>
          ) : (
            <>
              <Shown shown={d.properties.length} total={d.properties_total} />
              <Leads rows={d.properties} />
            </>
          )}
        </>
      )}
    </div>
  );
}

function Leads({ rows }: { rows: BrokerLeadRow[] }) {
  return (
    <Table head={["Name", "Kind", "Where it stands", "Brought (UTC)", "Decided (UTC)", "Listed property"]}>
      {rows.map((x) => (
        <tr key={x.id} className={row}>
          <td className={cell}>
            <bdi translate="no">{x.name ?? "—"}</bdi>
            {x.email && (
              <div className="text-xs text-muted-foreground" translate="no" dir="ltr">
                {x.email}
              </div>
            )}
          </td>
          <td className={cell}>{LEAD_KIND[x.kind] ?? x.kind}</td>
          <td className={cell}>{LEAD_STATE[x.state] ?? x.state}</td>
          <td className={cell}>{day(x.at)}</td>
          <td className={cell}>{day(x.decided_at)}</td>
          <td className={cell}>
            {x.property_id ? (
              <Link to={`/control-center/properties/${x.property_id}`} className="hover:underline">
                <bdi translate="no">{x.property ?? x.property_id}</bdi>
              </Link>
            ) : (
              "—"
            )}
          </td>
        </tr>
      ))}
    </Table>
  );
}

function Commissions({ id, me, period }: { id: string; me: CcMe; period: BrokerScope }) {
  const [state, setState] = useState<CommissionState | null>(null);
  const q = useQuery({
    queryKey: ["cc", "broker", id, "commissions", state, period],
    queryFn: () => ccApi.brokerCommissions(id, state, period),
  });
  const d = q.data;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2">
        {([null, "accrued", "approved", "paid"] as const).map((s) => (
          <button
            key={s ?? "all"}
            type="button"
            aria-pressed={state === s}
            onClick={() => setState(s)}
            className={cn(
              "rounded-md border px-3 py-1.5 text-sm hover:border-primary",
              state === s && "border-primary bg-primary/10",
            )}
          >
            {s ? COMMISSION_STATE[s] : "All"}
          </button>
        ))}
      </div>
      <State q={q} empty={d?.rows.length === 0} />
      {d && d.rows.length > 0 && (
        <>
          <Shown shown={d.rows.length} total={d.total} />
          <Table
            head={["Date (UTC)", "Investor", "From", "Property", "Basis", "Rate", "Commission", "State", "Paid (UTC)", "Wallet entry"]}
          >
            {d.rows.map((c) => (
              <tr key={c.id} className={row}>
                <td className={cell}>{day(c.at)}</td>
                <td className={cell}>
                  <Person me={me} who={c.client} />
                </td>
                <td className={cell}>{COMMISSION_EVENT[c.event] ?? c.event}</td>
                <td className={cell}>
                  {c.property_id ? (
                    <Link to={`/control-center/properties/${c.property_id}`} className="hover:underline">
                      <bdi translate="no">{c.property ?? c.property_id}</bdi>
                    </Link>
                  ) : (
                    "—"
                  )}
                </td>
                <td className={cell}>{usd(c.basis)}</td>
                <td className={cell} dir="ltr">
                  {c.rate}%
                </td>
                <td className={cell}>{usd(c.amount)}</td>
                <td className={cell}>{COMMISSION_STATE[c.state] ?? c.state}</td>
                <td className={cell}>{day(c.paid_at)}</td>
                <td className={cell} translate="no" dir="ltr">
                  <span className="font-mono text-xs">{c.wallet_entry ? c.wallet_entry.slice(0, 8) : "—"}</span>
                </td>
              </tr>
            ))}
          </Table>
          <p className="text-xs text-muted-foreground">Basis: the amount invested or the installment principal paid.</p>
        </>
      )}
    </div>
  );
}
