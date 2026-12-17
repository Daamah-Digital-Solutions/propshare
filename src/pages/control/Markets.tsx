/** S-27 … S-31: the secondary market, the liquidity market and the liquidity providers. */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Download } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { saveBlob } from "@/lib/certificates";
import { ccApi, type CcMe, type LpRequestFile, type OfferState, type Period, type RequestState } from "@/lib/controlApi";
import { cn } from "@/lib/utils";
import { day, errorText, money, word } from "./fileFormat";
import { Field, Figure, Person, Shown, State, Table } from "./fileParts";
import { ENTRY_TYPE, MOVE_REASON, OFFER_STATE, POSITION_STATE, REQUEST_STATE } from "./marketWords";
import { PageHero } from "./PageHero";

const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";
const usd = (v: string | null | undefined) => <span dir="ltr">{money(v ?? "0", "USD")}</span>;
const hours = (v: string | null) => (v === null ? "—" : <span dir="ltr">{v}</span>);

function Back({ to, label }: { to: string; label: string }) {
  return (
    <Link to={to} className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
      {label}
    </Link>
  );
}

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

function PeriodPicker({ value, onChange }: { value: Period; onChange: (p: Period) => void }) {
  return (
    <div className="flex flex-wrap items-end gap-3">
      <label className="space-y-1 text-sm">
        <span className="block text-muted-foreground">From</span>
        <Input type="date" value={value.start ?? ""} onChange={(e) => onChange({ ...value, start: e.target.value || undefined })} />
      </label>
      <label className="space-y-1 text-sm">
        <span className="block text-muted-foreground">To</span>
        <Input type="date" value={value.end ?? ""} onChange={(e) => onChange({ ...value, end: e.target.value || undefined })} />
      </label>
      <span className="text-xs text-muted-foreground">Without dates: the last 30 days.</span>
    </div>
  );
}

function Tabs<T extends string>({
  keys,
  value,
  onChange,
  label,
  counts,
}: {
  keys: readonly T[];
  value: T;
  onChange: (v: T) => void;
  label: Record<string, string>;
  counts?: Record<string, number>;
}) {
  return (
    <div className="flex flex-wrap gap-2">
      {keys.map((k) => (
        <button
          key={k}
          type="button"
          aria-pressed={value === k}
          onClick={() => onChange(k)}
          className={cn("rounded-md border px-3 py-1.5 text-sm hover:border-primary", value === k && "border-primary bg-primary/10")}
        >
          {label[k] ?? k} {counts && <span className="text-muted-foreground">({counts[k] ?? 0})</span>}
        </button>
      ))}
    </div>
  );
}

const canDownload = (me: CcMe) => me.areas.after_sales?.export === true;

/** Test accounts and test listings are left out unless asked for (DF-02). */
function TestToggle({ value, onChange }: { value: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="flex items-center gap-2 text-sm">
      <input type="checkbox" checked={value} onChange={(e) => onChange(e.target.checked)} />
      Show test data
    </label>
  );
}

// ---------------------------------------------------------------- S-27 / S-28 / S-29
export function SecondaryMarket({ me }: { me: CcMe }) {
  const [period, setPeriod] = useState<Period>({});
  const [offer, setOffer] = useState<OfferState>("active");
  const [withTest, setWithTest] = useState(false);
  const s = useQuery({
    queryKey: ["cc", "secondary", period, withTest],
    queryFn: () => ccApi.secondary(period, withTest),
  });
  const o = useQuery({ queryKey: ["cc", "offers", offer, withTest], queryFn: () => ccApi.offers(offer, withTest) });
  const t = useQuery({ queryKey: ["cc", "trades", period, withTest], queryFn: () => ccApi.trades(period, withTest) });
  const d = s.data;
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold">Secondary market</h1>
          <Button asChild variant="outline" size="sm">
            <Link to="/control-center/liquidity">Liquidity market</Link>
          </Button>
        </div>
      </PageHero>
      <PeriodPicker value={period} onChange={setPeriod} />
      <TestToggle value={withTest} onChange={setWithTest} />
      <State q={s} />
      {d && (
        <>
          <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <Figure label="Trades" value={d.trades} />
            <Figure label="Different sellers" value={d.sellers} />
            <Figure label="Different buyers" value={d.buyers} />
            <Figure label="Units traded" value={d.units} />
            <Figure label="Value traded" value={usd(d.value)} />
            <Figure label="Average hours from offer to trade" value={hours(d.avg_hours_to_trade)} />
            <Figure label="Buyer fees" value={usd(d.buyer_fees)} />
            <Figure label="Seller fees" value={usd(d.seller_fees)} />
            <Figure label="Providers' share of the fees" value={usd(d.provider_share)} />
            <Figure label="Open offers now" value={d.open_now} />
          </div>
          {d.plan_trades > 0 && (
            <p className="text-xs text-muted-foreground">
              <span>Trades of an installment plan position carry only the cash paid for them and are kept out of the value traded:</span>{" "}
              <span dir="ltr">{d.plan_trades}</span> · {usd(d.plan_cash)}
            </p>
          )}
          <p className="text-xs text-muted-foreground">
            A trade settles when it executes: the money and the units move together.
          </p>
          {d.plan_trades > 0 && d.by_property.length > 0 && (
            <p className="text-xs text-muted-foreground">
              In the tables below, trades and units include the installment plan positions; the value leaves them out.
            </p>
          )}
          {d.by_property.length > 0 && (
            <>
              <h2 className="text-lg font-medium">By property</h2>
              <Table head={["Property", "Trades", "Units", "Value", "Fees"]}>
                {d.by_property.map((r) => (
                  <tr key={r.property_id} className={row}>
                    <td className={cell}>
                      <Link to={`/control-center/properties/${r.property_id}`} className="hover:underline">
                        <bdi translate="no">{r.property ?? r.property_id}</bdi>
                      </Link>
                    </td>
                    <td className={cell}>{r.trades}</td>
                    <td className={cell}>{r.units}</td>
                    <td className={cell}>{usd(r.value)}</td>
                    <td className={cell}>{usd(r.fees)}</td>
                  </tr>
                ))}
              </Table>
              <h2 className="text-lg font-medium">By month</h2>
              <Table head={["Month", "Trades", "Units", "Value", "Fees"]}>
                {d.by_month.map((r) => (
                  <tr key={r.month} className={row}>
                    <td className={cell} dir="ltr">
                      {r.month}
                    </td>
                    <td className={cell}>{r.trades}</td>
                    <td className={cell}>{r.units}</td>
                    <td className={cell}>{usd(r.value)}</td>
                    <td className={cell}>{usd(r.fees)}</td>
                  </tr>
                ))}
              </Table>
            </>
          )}
        </>
      )}
      <h2 className="text-lg font-medium">Offers</h2>
      <p className="text-xs text-muted-foreground">All offers, whatever the period above.</p>
      <Tabs<OfferState> keys={["active", "sold", "cancelled", "all"]} value={offer} onChange={setOffer} label={OFFER_STATE} counts={o.data?.counts} />
      <State q={o} empty={o.data?.rows.length === 0} />
      {o.data && o.data.rows.length > 0 && (
        <>
          <Shown shown={o.data.rows.length} total={o.data.counts[offer]} />
          <Table head={["Seller", "Property", "Offered", "Units sold", "Still offered", "Price per unit", "State", "Offered on (UTC)"]}>
            {o.data.rows.map((x) => (
              <tr key={x.id} className={row}>
                <td className={cell}>
                  <Person me={me} who={x.seller} />
                </td>
                <td className={cell}>
                  {x.property_id ? (
                    <Link to={`/control-center/properties/${x.property_id}`} className="hover:underline">
                      <bdi translate="no">{x.property ?? x.property_id}</bdi>
                    </Link>
                  ) : (
                    "—"
                  )}
                  {x.plan && (
                    <Badge variant="outline" className="ms-2">
                      Installment position
                    </Badge>
                  )}
                </td>
                <td className={cell}>{x.units}</td>
                <td className={cell}>{x.sold}</td>
                <td className={cell}>{x.remaining}</td>
                <td className={cell}>{usd(x.price)}</td>
                <td className={cell}>{OFFER_STATE[x.state] ?? x.state}</td>
                <td className={cell}>{day(x.at)}</td>
              </tr>
            ))}
          </Table>
        </>
      )}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg font-medium">Trades in the period</h2>
        {canDownload(me) && <DownloadButton run={() => ccApi.tradesCsv(period, withTest)} file="secondary-trades.csv" />}
      </div>
      <State q={t} empty={t.data?.rows.length === 0} />
      {t.data && t.data.rows.length > 0 && (
        <>
          <Shown shown={t.data.rows.length} total={t.data.total} />
          <Table head={["Date (UTC)", "Property", "Seller", "Buyer", "Units", "Price per unit", "Value", "Fees", ""]}>
            {t.data.rows.map((x) => (
              <tr key={x.id} className={row}>
                <td className={cell}>{day(x.at)}</td>
                <td className={cell}>
                  <bdi translate="no">{x.property ?? x.property_id}</bdi>
                  {x.plan && (
                    <Badge variant="outline" className="ms-2">
                      Installment position
                    </Badge>
                  )}
                </td>
                <td className={cell}>
                  <Person me={me} who={x.seller} />
                </td>
                <td className={cell}>
                  <Person me={me} who={x.buyer} />
                </td>
                <td className={cell}>{x.units}</td>
                <td className={cell}>{usd(x.price)}</td>
                <td className={cell}>{usd(x.value)}</td>
                <td className={cell}>{usd((Number(x.buyer_fee) + Number(x.seller_fee)).toFixed(2))}</td>
                <td className={cell}>
                  <Link to={`/control-center/secondary/trades/${x.id}`} className="text-primary hover:underline">
                    View the trade
                  </Link>
                </td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </div>
  );
}

export function TradeFile({ me }: { me: CcMe }) {
  const { tradeId = "" } = useParams();
  const q = useQuery({ queryKey: ["cc", "trade", tradeId], queryFn: () => ccApi.trade(tradeId) });
  const t = q.data;
  return (
    <div className="space-y-6">
      <Back to="/control-center/secondary" label="Secondary market" />
      <State q={q} />
      {t && (
        <>
          <PageHero>
            <h1 className="text-2xl font-semibold">
              <span>Secondary market trade</span> <bdi translate="no">{t.property ?? t.property_id}</bdi>
            </h1>
          </PageHero>
          <dl className="grid gap-4 sm:grid-cols-4">
            <Field label="Seller">
              <Person me={me} who={t.seller} />
            </Field>
            <Field label="Buyer">
              <Person me={me} who={t.buyer} />
            </Field>
            <Field label="Property">
              <Link to={`/control-center/properties/${t.property_id}`} className="hover:underline">
                <bdi translate="no">{t.property ?? t.property_id}</bdi>
              </Link>
            </Field>
            <Field label="Date (UTC)">{day(t.at)}</Field>
            <Field label="How it settled">Settled at execution</Field>
            <Field label="Hours from offer to trade">{hours(t.hours_to_trade)}</Field>
          </dl>
          <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <Figure label="Units offered" value={t.offer?.units ?? "—"} />
            <Figure label="Units sold in this trade" value={t.units} />
            <Figure label="Still offered" value={t.offer?.remaining ?? "—"} />
            <Figure label="Price per unit" value={usd(t.price)} />
            <Figure label="Value" value={usd(t.value)} />
            <Figure label="Charged to the buyer" value={usd(t.total_charged)} />
            <Figure label="Buyer fee" value={usd(t.buyer_fee)} />
            <Figure label="Seller fee" value={usd(t.seller_fee)} />
            <Figure label="Units from providers" value={t.provider_units} />
            <Figure label="Seller held after the trade" value={t.seller_held_after} />
            <Figure label="Seller holds now" value={t.seller_holds_now} />
          </div>
          {t.plan_position && (
            <div className="rounded-lg border p-3 text-sm space-y-2">
              <div className="font-medium">Installment plan position</div>
              <p className="text-muted-foreground">
                {t.plan_position.whole
                  ? "The whole plan passed to the buyer, with the installments still to pay."
                  : "A part of the seller's plan became the buyer's own plan; the seller's plan keeps the rest."}
              </p>
              <dl className="grid gap-4 sm:grid-cols-3">
                {t.plan_position.seller_plan_id && (
                  <Field label="Seller's plan">
                    <span translate="no" dir="ltr">
                      {t.plan_position.seller_plan_id.slice(0, 8)}
                    </span>
                  </Field>
                )}
                <Field label="Buyer's plan">
                  <span translate="no" dir="ltr">
                    {(t.plan_position.buyer_plan_id ?? t.plan_position.id).slice(0, 8)}
                  </span>
                </Field>
                <Field label="Holds the plan now">
                  <Person me={me} who={t.plan_position.holder_now} />
                </Field>
              </dl>
              <div className="grid gap-3 sm:grid-cols-4">
                <Figure label="Position value" value={usd(t.plan_position.position_value)} />
                <Figure label="Principal already paid" value={usd(t.plan_position.paid_principal)} />
                <Figure label="Principal the buyer takes on" value={usd(t.plan_position.assumed_principal)} />
                <Figure label="Fees the buyer takes on" value={usd(t.plan_position.assumed_fees)} />
              </div>
            </div>
          )}
          <h2 className="text-lg font-medium">Wallet entries</h2>
          {t.wallet_entries.length === 0 ? (
            <p className="text-sm text-muted-foreground">No wallet entry names this trade.</p>
          ) : (
            <Table head={["Whose", "Entry kind", "Amount", "State", "Date (UTC)"]}>
              {t.wallet_entries.map((e) => (
                <tr key={e.id} className={row}>
                  <td className={cell}>
                    <Person me={me} who={e.who} />
                  </td>
                  <td className={cell}>{ENTRY_TYPE[e.type] ?? e.type}</td>
                  <td className={cell}>{usd(e.amount)}</td>
                  <td className={cell}>{word(e.status)}</td>
                  <td className={cell}>{day(e.at)}</td>
                </tr>
              ))}
            </Table>
          )}
          <h2 className="text-lg font-medium">Unit movements</h2>
          {t.unit_movements.length === 0 ? (
            <p className="text-sm text-muted-foreground">No unit moved with this trade.</p>
          ) : (
            <Table head={["Whose", "Units", "Why", "Date (UTC)"]}>
              {t.unit_movements.map((m) => (
                <tr key={m.id} className={row}>
                  <td className={cell}>
                    <Person me={me} who={m.who} />
                  </td>
                  <td className={cell} dir="ltr">
                    {m.units > 0 ? `+${m.units}` : m.units}
                  </td>
                  <td className={cell}>{MOVE_REASON[m.reason] ?? m.reason}</td>
                  <td className={cell}>{day(m.at)}</td>
                </tr>
              ))}
            </Table>
          )}
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- S-31
export function LiquidityMarket({ me }: { me: CcMe }) {
  const [period, setPeriod] = useState<Period>({});
  const [state, setState] = useState<RequestState>("open");
  const [withTest, setWithTest] = useState(false);
  const s = useQuery({
    queryKey: ["cc", "liquidity", period, withTest],
    queryFn: () => ccApi.liquidity(period, withTest),
  });
  const r = useQuery({
    queryKey: ["cc", "lp-requests", state, withTest],
    queryFn: () => ccApi.lpRequests(state, withTest),
  });
  const d = s.data;
  const parties = (me.areas.parties?.access ?? "none") !== "none";
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold">Liquidity market</h1>
          <div className="flex flex-wrap gap-2">
            <Button asChild variant="outline" size="sm">
              <Link to="/control-center/secondary">Secondary market</Link>
            </Button>
            {parties && (
              <Button asChild variant="outline" size="sm">
                <Link to="/control-center/providers">Liquidity providers</Link>
              </Button>
            )}
          </div>
        </div>
      </PageHero>
      <PeriodPicker value={period} onChange={setPeriod} />
      <TestToggle value={withTest} onChange={setWithTest} />
      <State q={s} />
      {d && (
        <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
          <Figure label="Providers" value={d.providers} />
          <Figure label="Active providers in the period" value={d.active_providers} />
          <Figure label="Requests made" value={d.incoming} />
          <Figure label="Requests filled" value={d.filled} />
          <Figure label="Open now" value={d.open_now} />
          <Figure label="Fills" value={d.fills} />
          <Figure label="Units bought" value={d.units} />
          <Figure label="Paid by providers" value={usd(d.value)} />
          <Figure label="Liquidity fees" value={usd(d.fees)} />
          <Figure label="Paid to sellers" value={usd(d.paid_to_sellers)} />
          <Figure label="Average hours to fill" value={hours(d.avg_hours_to_fill)} />
        </div>
      )}
      {d && (
        <p className="text-xs text-muted-foreground">
          The units, amounts and fees come from the fills in the period, partial ones included; a request partly filled
          and then cancelled or expired still counts what was bought. An open request past its time counts as expired, here and in the list.
        </p>
      )}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg font-medium">Exit requests</h2>
        {canDownload(me) && <DownloadButton run={() => ccApi.lpRequestsCsv(state, withTest)} file="liquidity-requests.csv" />}
      </div>
      <Tabs<RequestState>
        keys={["open", "filled", "cancelled", "expired", "all"]}
        value={state}
        onChange={setState}
        label={REQUEST_STATE}
        counts={r.data?.counts}
      />
      <State q={r} empty={r.data?.rows.length === 0} />
      {r.data && r.data.rows.length > 0 && (
        <>
          <Shown shown={r.data.rows.length} total={r.data.counts[state]} />
          <Table head={["Made (UTC)", "Property", "Seller", "Providers", "Units", "Value", "Discount", "Liquidity fee", "Seller's net", "State", ""]}>
            {r.data.rows.map((x) => (
              <tr key={x.id} className={row}>
                <td className={cell}>{day(x.at)}</td>
                <td className={cell}>
                  <bdi translate="no">{x.property ?? x.property_id}</bdi>
                </td>
                <td className={cell}>
                  <Person me={me} who={x.seller} />
                </td>
                <td className={cell}>
                  {x.providers.length === 0
                    ? "—"
                    : x.providers.map((p, i) =>
                        p === null ? null : (
                          <div key={p.id ?? i}>
                            {parties ? (
                              <Link to={`/control-center/providers/${p.id}`} className="hover:underline">
                                <bdi translate="no">{p.name || p.email || p.id}</bdi>
                              </Link>
                            ) : (
                              <bdi translate="no">{p.name || p.email || p.id}</bdi>
                            )}
                          </div>
                        ),
                      )}
                </td>
                <td className={cell}>{x.units}</td>
                <td className={cell}>{usd(x.gross)}</td>
                <td className={cell} dir="ltr">
                  {x.discount_pct}%
                </td>
                <td className={cell}>{usd(x.fee)}</td>
                <td className={cell}>{usd(x.seller_net)}</td>
                <td className={cell}>{REQUEST_STATE[x.state] ?? x.state}</td>
                <td className={cell}>
                  <Link to={`/control-center/liquidity/requests/${x.id}`} className="text-primary hover:underline">
                    View the request
                  </Link>
                </td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </div>
  );
}

function Entries({ me, rows }: { me: CcMe; rows: LpRequestFile["fills"][number]["wallet_entries"] }) {
  if (rows.length === 0) return <p className="text-sm text-muted-foreground">No wallet entry names this fill.</p>;
  return (
    <Table head={["Whose", "Entry kind", "Amount", "State", "Date (UTC)"]}>
      {rows.map((e) => (
        <tr key={e.id} className={row}>
          <td className={cell}>
            <Person me={me} who={e.who} />
          </td>
          <td className={cell}>{ENTRY_TYPE[e.type] ?? e.type}</td>
          <td className={cell}>{usd(e.amount)}</td>
          <td className={cell}>{word(e.status)}</td>
          <td className={cell}>{day(e.at)}</td>
        </tr>
      ))}
    </Table>
  );
}

function Moves({ me, rows }: { me: CcMe; rows: LpRequestFile["fills"][number]["unit_movements"] }) {
  if (rows.length === 0) return <p className="text-sm text-muted-foreground">No unit moved with this fill.</p>;
  return (
    <Table head={["Whose", "Units", "Why", "Date (UTC)"]}>
      {rows.map((m) => (
        <tr key={m.id} className={row}>
          <td className={cell}>
            <Person me={me} who={m.who} />
          </td>
          <td className={cell} dir="ltr">
            {m.units > 0 ? `+${m.units}` : m.units}
          </td>
          <td className={cell}>{MOVE_REASON[m.reason] ?? m.reason}</td>
          <td className={cell}>{day(m.at)}</td>
        </tr>
      ))}
    </Table>
  );
}

/** S-31: one exit request, each fill of it by a provider, and what each fill moved. */
export function RequestFile({ me }: { me: CcMe }) {
  const { requestId = "" } = useParams();
  const q = useQuery({ queryKey: ["cc", "lp-request", requestId], queryFn: () => ccApi.lpRequest(requestId) });
  const r = q.data;
  return (
    <div className="space-y-6">
      <Back to="/control-center/liquidity" label="Liquidity market" />
      <State q={q} />
      {r && (
        <>
          <PageHero>
            <h1 className="text-2xl font-semibold">
              <span>Exit request to the providers</span> <bdi translate="no">{r.property ?? r.property_id}</bdi>
            </h1>
          </PageHero>
          <dl className="grid gap-4 sm:grid-cols-4">
            <Field label="Seller">
              <Person me={me} who={r.seller} />
            </Field>
            <Field label="Property">
              <Link to={`/control-center/properties/${r.property_id}`} className="hover:underline">
                <bdi translate="no">{r.property ?? r.property_id}</bdi>
              </Link>
            </Field>
            <Field label="State">{REQUEST_STATE[r.state] ?? r.state}</Field>
            <Field label="Made (UTC)">{day(r.at)}</Field>
            <Field label="Filled (UTC)">{r.filled_at ? day(r.filled_at) : "—"}</Field>
            <Field label="Hours to fill">{hours(r.hours_to_fill)}</Field>
          </dl>
          <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <Figure label="Units" value={r.units} />
            <Figure label="Units still open" value={r.units_remaining} />
            <Figure label="Unit price" value={usd(r.unit_price)} />
            <Figure label="Discount" value={<span dir="ltr">{r.discount_pct}%</span>} />
            <Figure label="Value" value={usd(r.gross)} />
            <Figure label="Liquidity fee" value={usd(r.fee)} />
            <Figure label="Seller's net" value={usd(r.seller_net)} />
          </div>
          <h2 className="text-lg font-medium">Fills</h2>
          {r.fills.length === 0 ? (
            <p className="text-sm text-muted-foreground">No provider has filled this request.</p>
          ) : (
            r.fills.map((f) => (
              <section key={f.id} className="rounded-lg border p-3 space-y-3">
                <dl className="grid gap-4 sm:grid-cols-5">
                  <Field label="Provider">
                    <Person me={me} who={f.provider} />
                  </Field>
                  <Field label="Units">{f.units}</Field>
                  <Field label="Paid by the provider">{usd(f.paid)}</Field>
                  <Field label="Liquidity fee">{usd(f.fee)}</Field>
                  <Field label="Date (UTC)">{day(f.at)}</Field>
                </dl>
                <h3 className="font-medium">Wallet entries</h3>
                <Entries me={me} rows={f.wallet_entries} />
                <h3 className="font-medium">Unit movements</h3>
                <Moves me={me} rows={f.unit_movements} />
              </section>
            ))
          )}
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- S-30
export function ProviderList() {
  const [withTest, setWithTest] = useState(false);
  const q = useQuery({ queryKey: ["cc", "providers", withTest], queryFn: () => ccApi.providers(withTest) });
  const d = q.data;
  return (
    <div className="space-y-6">
      <Back to="/control-center/liquidity" label="Liquidity market" />
      <PageHero>
        <h1 className="text-2xl font-semibold">Liquidity providers</h1>
      </PageHero>
      <TestToggle value={withTest} onChange={setWithTest} />
      <State q={q} empty={d?.rows.length === 0} />
      {d && d.rows.length > 0 && (
        <>
          <Shown shown={d.rows.length} total={d.total} />
          <Table head={["Provider", "Account state", "Positions", "Open positions", "Paid for positions", "Available in the wallet", "Joined (UTC)"]}>
            {d.rows.map((p) => (
              <tr key={p.id} className={row}>
                <td className={cell}>
                  <Link to={`/control-center/providers/${p.id}`} className="font-medium hover:underline">
                    <bdi translate="no">{p.name || p.email || p.id}</bdi>
                  </Link>
                  {p.test && (
                    <Badge variant="outline" className="ms-2">
                      Test data
                    </Badge>
                  )}
                </td>
                <td className={cell}>{p.account === "closed" ? "Closed" : "Active"}</td>
                <td className={cell}>{p.positions}</td>
                <td className={cell}>{p.active_positions}</td>
                <td className={cell}>{usd(p.bought)}</td>
                <td className={cell}>{usd(p.available)}</td>
                <td className={cell}>{day(p.joined_at)}</td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </div>
  );
}

export function ProviderFile({ me }: { me: CcMe }) {
  const { providerId = "" } = useParams();
  const q = useQuery({ queryKey: ["cc", "provider", providerId], queryFn: () => ccApi.provider(providerId) });
  const p = q.data;
  const download = me.areas.parties?.export === true || me.areas.finance?.export === true;
  return (
    <div className="space-y-6">
      <Back to="/control-center/providers" label="Liquidity providers" />
      <State q={q} />
      {p && (
        <>
          <PageHero>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h1 className="text-2xl font-semibold">
                <bdi translate="no">{p.name || p.email || p.id}</bdi>
              </h1>
              {download && <DownloadButton run={() => ccApi.providerCsv(p.id)} file={`provider-${p.id.slice(0, 8)}.csv`} />}
            </div>
          </PageHero>
          <dl className="grid gap-4 sm:grid-cols-4">
            <Field label="Email">
              <span translate="no" dir="ltr">
                {p.email ?? "—"}
              </span>
            </Field>
            <Field label="Phone">
              <span translate="no" dir="ltr">
                {p.phone ?? "—"}
              </span>
            </Field>
            <Field label="Account state">{p.account === "closed" ? "Closed" : "Active"}</Field>
            <Field label="Provider role">{p.role ? "Granted" : "Not granted"}</Field>
            <Field label="Joined (UTC)">{day(p.joined_at)}</Field>
            <Field label="Investor file">
              <Person me={me} who={{ id: p.id, name: p.name, email: p.email }} />
            </Field>
          </dl>
          <div className="grid gap-3 sm:grid-cols-4">
            <Figure label="Available in the wallet" value={usd(p.liquidity.available)} />
            <Figure label="Committed" value={p.liquidity.committed === null ? "—" : usd(p.liquidity.committed)} />
            <Figure label="Paid for positions" value={usd(p.liquidity.bought)} />
            <Figure label="Liquidity fees" value={usd(p.liquidity.fees)} />
            <Figure label="Units sold on" value={p.liquidity.sold_units} />
            <Figure label="Value sold on" value={usd(p.liquidity.sold_value)} />
            <Figure label="Provider's share of the fees" value={usd(p.liquidity.fee_share)} />
          </div>
          <p className="text-xs text-muted-foreground">
            Committed liquidity is empty: the passive liquidity pool is switched off on the platform, so no provider
            commits money ahead of a request.
          </p>
          <p className="text-xs text-muted-foreground">
            The account statement (opening and closing balance, deposits, withdrawals and the reference of each entry) is
            the wallet statement in the person's file.
          </p>
          {(me.areas.finance?.access ?? "none") !== "none" && (
            <Link to={`/control-center/investors/${p.id}?tab=wallet`} className="text-sm text-primary hover:underline">
              Open the wallet statement
            </Link>
          )}
          <h2 className="text-lg font-medium">Held now</h2>
          {p.holdings.length === 0 ? (
            <p className="text-sm text-muted-foreground">Holds no unit now.</p>
          ) : (
            <Table head={["Property", "Units"]}>
              {p.holdings.map((h) => (
                <tr key={h.property_id} className={row}>
                  <td className={cell}>
                    <Link to={`/control-center/properties/${h.property_id}`} className="hover:underline">
                      <bdi translate="no">{h.property ?? h.property_id}</bdi>
                    </Link>
                  </td>
                  <td className={cell}>{h.units}</td>
                </tr>
              ))}
            </Table>
          )}
          <h2 className="text-lg font-medium">Requests filled</h2>
          {p.positions.length === 0 ? (
            <p className="text-sm text-muted-foreground">This provider has not filled a request.</p>
          ) : (
            <>
              <Shown shown={p.positions.length} total={p.positions_total} />
              <Table
                head={["Settled (UTC)", "Property", "Seller", "Units", "Unit price", "Discount", "Paid", "Liquidity fee", "State"]}
              >
                {p.positions.map((x) => (
                  <tr key={x.id} className={row}>
                    <td className={cell}>{day(x.settled_at)}</td>
                    <td className={cell}>
                      <bdi translate="no">{x.property ?? "—"}</bdi>
                      {x.plan && (
                        <Badge variant="outline" className="ms-2">
                          Installment position
                        </Badge>
                      )}
                    </td>
                    <td className={cell}>
                      <Person me={me} who={x.seller} />
                    </td>
                    <td className={cell}>{x.units ?? "—"}</td>
                    <td className={cell}>{x.unit_price ? usd(x.unit_price) : "—"}</td>
                    <td className={cell} dir="ltr">
                      {x.discount_pct !== null ? `${x.discount_pct}%` : "—"}
                    </td>
                    <td className={cell}>{usd(x.paid)}</td>
                    <td className={cell}>{usd(x.fee)}</td>
                    <td className={cell}>{POSITION_STATE[x.state] ?? x.state}</td>
                  </tr>
                ))}
              </Table>
            </>
          )}
          <h2 className="text-lg font-medium">Sales on the secondary market</h2>
          {p.sales.length === 0 ? (
            <p className="text-sm text-muted-foreground">This provider has not sold on the secondary market.</p>
          ) : (
            <>
              <Shown shown={p.sales.length} total={p.sales_total} />
              <Table head={["Date (UTC)", "Property", "Buyer", "Units", "Price per unit", "Value", "Provider's share of the fees", ""]}>
                {p.sales.map((x) => (
                  <tr key={x.id} className={row}>
                    <td className={cell}>{day(x.at)}</td>
                    <td className={cell}>
                      <bdi translate="no">{x.property ?? x.property_id}</bdi>
                    </td>
                    <td className={cell}>
                      <Person me={me} who={x.buyer} />
                    </td>
                    <td className={cell}>{x.units}</td>
                    <td className={cell}>{usd(x.price)}</td>
                    <td className={cell}>{usd(x.value)}</td>
                    <td className={cell}>{usd(x.fee_share)}</td>
                    <td className={cell}>
                      {(me.areas.after_sales?.access ?? "none") !== "none" && (
                        <Link to={`/control-center/secondary/trades/${x.id}`} className="text-primary hover:underline">
                          View the trade
                        </Link>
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
