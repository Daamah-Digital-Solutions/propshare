/** S-19: a property's file: its data and dealings, and one tab per kind of activity on it. */
import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Download } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { saveBlob } from "@/lib/certificates";
import { Card, CardContent } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  ccApi,
  type CcMe,
  type PropertyBuyers,
  type PropertyLiquidity,
  type PropertyOverdue,
  type PropertyPrices,
  type PropertyReturns,
  type PropertySecondary,
  type PropertyTransfers,
  type PropertyValuation,
} from "@/lib/controlApi";
import { countryName } from "@/lib/residence";
import { day, errorText, money, word } from "./fileFormat";
import { Field, Figure, Person, Shown, State, Table } from "./fileParts";
import { BUILD_STATE, DOC_TYPE, LISTING_STATE } from "./propertyWords";
import { PageHero } from "./PageHero";

const TABS = ["overview", "buyers", "overdue", "transfers", "secondary", "liquidity", "prices", "returns"];
const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";


function useTab<T>(id: string, tab: string, includeTest = false) {
  return useQuery({
    queryKey: ["cc", "property", id, tab, includeTest],
    queryFn: () => ccApi.propertyTab<T>(id, tab, includeTest),
  });
}

/** The tab's list as CSV, for a role with the download right (the download is logged). */
function TabDownload({
  id,
  tab,
  me,
  includeTest = false,
}: {
  id: string;
  tab: "buyers" | "prices" | "returns";
  me: CcMe;
  includeTest?: boolean;
}) {
  const [error, setError] = useState<string | null>(null);
  if (me.areas.properties?.export !== true) return null;
  const run = async () => {
    setError(null);
    try {
      saveBlob(await ccApi.propertyTabCsv(id, tab, includeTest), `property-${tab}-${id.slice(0, 8)}.csv`);
    } catch (e) {
      setError(errorText(e));
    }
  };
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" variant="outline" onClick={run}>
        <Download className="h-4 w-4 me-2" aria-hidden="true" />
        Download CSV
      </Button>
      {error && <span className="text-sm text-destructive">{error}</span>}
    </div>
  );
}

function Valuations({ rows, currency }: { rows: PropertyValuation[]; currency: string }) {
  if (rows.length === 0) return <p className="text-sm text-muted-foreground">No valuation recorded.</p>;
  return (
    <Table head={["Value", "Valued on", "Provider", "Source", "Added (UTC)"]}>
      {rows.map((v) => (
        <tr key={v.id} className={row}>
          <td className={cell} dir="ltr">
            {money(v.value, currency)}
          </td>
          <td className={cell}>{v.valued_on ? day(v.valued_on) : (v.report_date ?? "—")}</td>
          <td className={cell}>
            <bdi translate="no">{v.provider ?? "—"}</bdi>
          </td>
          <td className={cell}>{word(v.source)}</td>
          <td className={cell}>{day(v.added_at)}</td>
        </tr>
      ))}
    </Table>
  );
}

function Buyers({ id, me, currency }: { id: string; me: CcMe; currency: string }) {
  const [withTest, setWithTest] = useState(false);
  const q = useTab<PropertyBuyers>(id, "buyers", withTest);
  const d = q.data;
  return (
    <div className="space-y-3">
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={withTest} onChange={(e) => setWithTest(e.target.checked)} />
        Show test data
      </label>
      <State q={q} empty={d?.rows.length === 0} />
      {d && (
        <>
          <div className="grid gap-3 sm:grid-cols-4">
            <Figure label="Different buyers" value={d.people} />
            <Figure label="Purchases" value={d.purchases} />
            <Figure label="Installment plans" value={d.plans} />
            <Figure label="All" value={d.total} />
          </div>
          <TabDownload id={id} tab="buyers" me={me} includeTest={withTest} />
          <p className="text-xs text-muted-foreground">
            Purchases that went through and installment plans started, as the property card counts them.
          </p>
          {!withTest && d.test_people > 0 && (
            <p className="text-xs text-muted-foreground">
              Test accounts left out here: <span dir="ltr">{d.test_people}</span>. The property card counts them, so its
              figure is this list's buyers plus them.
            </p>
          )}
          <Shown shown={d.rows.length} total={d.total} />
          {d.rows.length > 0 && (
            <Table head={["Buyer", "Kind", "Units", "Amount", "Paid by", "State", "Date (UTC)"]}>
              {d.rows.map((r) => (
                <tr key={`${r.kind}-${r.id}`} className={row}>
                  <td className={cell}>
                    <Person me={me} who={r.buyer} />
                  </td>
                  <td className={cell}>{r.kind === "plan" ? "Installment plan" : "Purchase"}</td>
                  <td className={cell}>{r.units}</td>
                  <td className={cell} dir="ltr">
                    {money(r.amount, currency)}
                  </td>
                  <td className={cell}>{word(r.method)}</td>
                  <td className={cell}>{word(r.status)}</td>
                  <td className={cell}>{day(r.at)}</td>
                </tr>
              ))}
            </Table>
          )}
        </>
      )}
    </div>
  );
}

function Overdue({ id, me, currency }: { id: string; me: CcMe; currency: string }) {
  const q = useTab<PropertyOverdue>(id, "overdue");
  const d = q.data;
  return (
    <div className="space-y-3">
      <State q={q} />
      {d && (
        <>
          <div className="grid gap-3 sm:grid-cols-3">
            <Figure label="Late installments" value={d.total} />
            <Figure label="Amount late" value={<span dir="ltr">{money(d.amount, currency)}</span>} />
            <Figure label="Plans with a late installment" value={d.plans} />
          </div>
          <p className="text-xs text-muted-foreground">
            Installments of running plans that were missed, or were due before today and are still unpaid.
          </p>
          <Shown shown={d.rows.length} total={d.total} />
          {d.rows.length > 0 && (
            <Table head={["Investor", "Installment", "Due (UTC)", "Days late", "Amount", "Reminded (UTC)"]}>
              {d.rows.map((r) => (
                <tr key={r.id} className={row}>
                  <td className={cell}>
                    <Person me={me} who={r.investor} />
                  </td>
                  <td className={cell}>
                    {word(r.kind)} <span dir="ltr">#{r.seq}</span>
                  </td>
                  <td className={cell}>{day(r.due_date)}</td>
                  <td className={cell}>{r.days_late}</td>
                  <td className={cell} dir="ltr">
                    {money(r.amount, currency)}
                  </td>
                  <td className={cell}>{day(r.reminded_at)}</td>
                </tr>
              ))}
            </Table>
          )}
        </>
      )}
    </div>
  );
}

function Transfers({ id, me }: { id: string; me: CcMe }) {
  const q = useTab<PropertyTransfers>(id, "transfers");
  const d = q.data;
  return (
    <div className="space-y-3">
      <State q={q} empty={d?.rows.length === 0} />
      {d && d.rows.length > 0 && (
        <>
          <Shown shown={d.rows.length} total={d.total} />
          <Table head={["Reference", "From", "To", "Units", "State", "Sent (UTC)", "Delivered (UTC)"]}>
            {d.rows.map((t) => (
              <tr key={t.id} className={row}>
                <td className={cell} translate="no">
                  <bdi>{t.reference}</bdi>
                  {t.plan && (
                    <Badge variant="outline" className="ms-2">
                      Installment plan
                    </Badge>
                  )}
                </td>
                <td className={cell}>
                  <Person me={me} who={t.from} />
                </td>
                <td className={cell}>
                  <Person me={me} who={t.to} />
                </td>
                <td className={cell}>{t.units ?? "—"}</td>
                <td className={cell}>{word(t.status)}</td>
                <td className={cell}>{day(t.created_at)}</td>
                <td className={cell}>{day(t.delivered_at)}</td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </div>
  );
}

function Secondary({ id, me, currency }: { id: string; me: CcMe; currency: string }) {
  const q = useTab<PropertySecondary>(id, "secondary");
  const d = q.data;
  return (
    <div className="space-y-4">
      <State q={q} />
      {d && (
        <>
          <div className="grid gap-3 sm:grid-cols-4">
            <Figure label="Resale listings" value={d.listings_total} />
            <Figure label="Active now" value={d.active} />
            <Figure label="Trades" value={d.trades_total} />
            <Figure label="Value traded" value={<span dir="ltr">{money(d.value_traded, currency)}</span>} />
          </div>
          {d.plan_trades > 0 && (
            <p className="text-xs text-muted-foreground">
              <span>
                Value traded counts unit trades. Trades of an installment plan position carry only the cash paid for it
                and are left out of it:
              </span>{" "}
              <span dir="ltr">{d.plan_trades}</span>
            </p>
          )}
          {d.listings.length > 0 && (
            <>
              <h3 className="font-medium">Resale listings</h3>
              <Shown shown={d.listings.length} total={d.listings_total} />
              <Table head={["Seller", "Units", "Sold", "Price per unit", "State", "Listed (UTC)"]}>
                {d.listings.map((x) => (
                  <tr key={x.id} className={row}>
                    <td className={cell}>
                      <Person me={me} who={x.seller} />
                    </td>
                    <td className={cell}>{x.units}</td>
                    <td className={cell}>{x.sold}</td>
                    <td className={cell} dir="ltr">
                      {money(x.price_per_unit, currency)}
                    </td>
                    <td className={cell}>{word(x.status)}</td>
                    <td className={cell}>{day(x.created_at)}</td>
                  </tr>
                ))}
              </Table>
            </>
          )}
          {d.trades.length > 0 && (
            <>
              <h3 className="font-medium">Trades</h3>
              <Shown shown={d.trades.length} total={d.trades_total} />
              <Table head={["Seller", "Buyer", "Units", "Price per unit", "Gross", "Fees", "Date (UTC)"]}>
                {d.trades.map((t) => (
                  <tr key={t.id} className={row}>
                    <td className={cell}>
                      <Person me={me} who={t.seller} />
                    </td>
                    <td className={cell}>
                      <Person me={me} who={t.buyer} />
                    </td>
                    <td className={cell}>{t.units}</td>
                    <td className={cell} dir="ltr">
                      {money(t.price_per_unit, currency)}
                    </td>
                    <td className={cell} dir="ltr">
                      {money(t.gross, currency)}
                    </td>
                    <td className={cell} dir="ltr">
                      {money(t.fees, currency)}
                    </td>
                    <td className={cell}>{day(t.at)}</td>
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

function Liquidity({ id, me, currency }: { id: string; me: CcMe; currency: string }) {
  const q = useTab<PropertyLiquidity>(id, "liquidity");
  const d = q.data;
  return (
    <div className="space-y-4">
      <State q={q} />
      {d && (
        <>
          <div className="grid gap-3 sm:grid-cols-3">
            <Figure label="Requests to sell to a provider" value={d.requests_total} />
            <Figure label="Provider positions" value={d.positions_total} />
            <Figure label="Units bought by providers" value={d.units_bought_by_providers} />
          </div>
          {d.requests.length > 0 && (
            <>
              <h3 className="font-medium">Requests</h3>
              <Shown shown={d.requests.length} total={d.requests_total} />
              <Table head={["Seller", "Units", "Filled", "Provider price", "State", "Asked (UTC)"]}>
                {d.requests.map((r) => (
                  <tr key={r.id} className={row}>
                    <td className={cell}>
                      <Person me={me} who={r.seller} />
                    </td>
                    <td className={cell}>{r.units}</td>
                    <td className={cell}>{r.filled}</td>
                    <td className={cell} dir="ltr">
                      {money(r.lp_price, currency)}
                    </td>
                    <td className={cell}>{word(r.status)}</td>
                    <td className={cell}>{day(r.created_at)}</td>
                  </tr>
                ))}
              </Table>
            </>
          )}
          {d.positions.length > 0 && (
            <>
              <h3 className="font-medium">Positions</h3>
              <Shown shown={d.positions.length} total={d.positions_total} />
              <Table head={["Provider", "Units", "Paid", "State", "Opened (UTC)", "Closed (UTC)"]}>
                {d.positions.map((x) => (
                  <tr key={x.id} className={row}>
                    <td className={cell}>
                      <Person me={me} who={x.provider} />
                    </td>
                    <td className={cell}>{x.units ?? "—"}</td>
                    <td className={cell} dir="ltr">
                      {money(x.principal, currency)}
                    </td>
                    <td className={cell}>{word(x.status)}</td>
                    <td className={cell}>{day(x.opened_at)}</td>
                    <td className={cell}>{day(x.closed_at)}</td>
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

function Prices({ id, me }: { id: string; me: CcMe }) {
  const q = useTab<PropertyPrices>(id, "prices");
  const d = q.data;
  return (
    <div className="space-y-4">
      <State q={q} />
      {d && (
        <>
          <div className="grid gap-3 sm:grid-cols-2">
            <Figure label="Unit price now" value={<span dir="ltr">{money(d.unit_price, d.currency)}</span>} />
            <Figure label="Launch price" value={<span dir="ltr">{money(d.launch_price, d.currency)}</span>} />
          </div>
          <h3 className="font-medium">Unit price changes</h3>
          <TabDownload id={id} tab="prices" me={me} />
          {d.history.length === 0 ? (
            <p className="text-sm text-muted-foreground">The price has not changed.</p>
          ) : (
            <Table head={["Before", "After", "In effect from (UTC)", "Reason", "Set by"]}>
              {d.history.map((x) => (
                <tr key={x.id} className={row}>
                  <td className={cell} dir="ltr">
                    {money(x.previous_price, d.currency)}
                  </td>
                  <td className={cell} dir="ltr">
                    {money(x.price, d.currency)}
                  </td>
                  <td className={cell}>{day(x.effective_from)}</td>
                  <td className={cell}>
                    <bdi>{x.label ?? "—"}</bdi>
                  </td>
                  <td className={cell} translate="no" dir="ltr">
                    {x.set_by ?? "—"}
                  </td>
                </tr>
              ))}
            </Table>
          )}
          <h3 className="font-medium">Valuations</h3>
          <Valuations rows={d.valuations} currency={d.currency} />
          <h3 className="font-medium">Prices paid on the secondary market</h3>
          {d.trades.length === 0 ? (
            <p className="text-sm text-muted-foreground">No resale yet.</p>
          ) : (
            <Table head={["Date (UTC)", "Units", "Price per unit"]}>
              {d.trades.map((t, i) => (
                <tr key={i} className={row}>
                  <td className={cell}>{day(t.at)}</td>
                  <td className={cell}>{t.units}</td>
                  <td className={cell} dir="ltr">
                    {money(t.price_per_unit, d.currency)}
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

function Returns({ id, me }: { id: string; me: CcMe }) {
  const q = useTab<PropertyReturns>(id, "returns");
  const d = q.data;
  return (
    <div className="space-y-4">
      <State q={q} />
      {d && (
        <>
          <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <Figure label="Expected yield" value={d.expected_yield ? `${d.expected_yield}%` : "—"} />
            <Figure label="Realised, last 12 months" value={d.realised_yield_12m ? `${d.realised_yield_12m}%` : "—"} />
            <Figure label="Collected" value={<span dir="ltr">{money(d.collected, d.currency)}</span>} />
            <Figure label="Paid to holders" value={<span dir="ltr">{money(d.paid, d.currency)}</span>} />
            <Figure label="Management fee" value={<span dir="ltr">{money(d.management_fee, d.currency)}</span>} />
            <Figure label="Left over" value={<span dir="ltr">{money(d.left, d.currency)}</span>} />
          </div>
          <p className="text-xs text-muted-foreground">
            The totals are the rental distributions paid. Realised: what was collected for periods ending in the last 12
            months, over the property's value.
          </p>
          <TabDownload id={id} tab="returns" me={me} />
          {d.rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">No distribution yet.</p>
          ) : (
            <Table
              head={["Period", "Kind", "Collected", "Paid to holders", "Management fee", "Left over", "Holders paid", "State"]}
            >
              {d.rows.map((r) => (
                <tr key={r.id} className={row}>
                  <td className={cell}>
                    <span dir="ltr">
                      {day(r.start)} – {day(r.end)}
                    </span>
                  </td>
                  <td className={cell}>{word(r.kind)}</td>
                  <td className={cell} dir="ltr">
                    {money(r.collected, d.currency)}
                  </td>
                  <td className={cell} dir="ltr">
                    {money(r.paid, d.currency)}
                  </td>
                  <td className={cell} dir="ltr">
                    {money(r.management_fee, d.currency)}
                  </td>
                  <td className={cell} dir="ltr">
                    {money(r.left, d.currency)}
                  </td>
                  <td className={cell}>{r.beneficiaries}</td>
                  <td className={cell}>{word(r.status)}</td>
                </tr>
              ))}
            </Table>
          )}
        </>
      )}
    </div>
  );
}

export default function PropertyFile({ me }: { me: CcMe }) {
  const { propertyId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const asked = params.get("tab") ?? "overview";
  const tab = TABS.includes(asked) ? asked : "overview";
  const setTab = (t: string) => setParams(t === "overview" ? {} : { tab: t }, { replace: true });
  const q = useQuery({ queryKey: ["cc", "property", propertyId], queryFn: () => ccApi.property(propertyId) });
  const p = q.data;

  return (
    <div className="space-y-6">
      <Link
        to="/control-center/properties"
        className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
        Properties
      </Link>
      {q.isLoading && <p className="text-sm text-muted-foreground">Loading…</p>}
      {q.error && <p className="text-sm text-destructive">{errorText(q.error)}</p>}
      {p && (
        <>
          <PageHero>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-2xl font-semibold">
                <bdi translate="no">{p.title}</bdi>
              </h1>
              <Badge variant="secondary">{LISTING_STATE[p.status] ?? p.status}</Badge>
              <Badge variant="outline">{BUILD_STATE[p.construction] ?? p.construction}</Badge>
              {p.test && <Badge variant="outline">Test data</Badge>}
            </div>
          </PageHero>

          <Tabs value={tab} onValueChange={setTab}>
            <TabsList className="flex-wrap h-auto">
              <TabsTrigger value="overview">Data</TabsTrigger>
              <TabsTrigger value="buyers">Buyers</TabsTrigger>
              <TabsTrigger value="overdue">Late installments</TabsTrigger>
              <TabsTrigger value="transfers">Transfers</TabsTrigger>
              <TabsTrigger value="secondary">Secondary market</TabsTrigger>
              <TabsTrigger value="liquidity">Liquidity providers</TabsTrigger>
              <TabsTrigger value="prices">Prices and valuations</TabsTrigger>
              <TabsTrigger value="returns">Rental returns</TabsTrigger>
            </TabsList>

            <TabsContent value="overview" className="space-y-4 pt-2">
              <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
                <Figure label="Units offered" value={p.dealings.units_offered.toLocaleString()} />
                <Figure label="Units sold" value={p.dealings.units_sold.toLocaleString()} />
                <Figure label="Units still for sale" value={p.dealings.units_for_sale.toLocaleString()} />
                <Figure label="Different buyers" value={p.dealings.buyers.toLocaleString()} />
                <Figure label="Holders now" value={p.dealings.holders.toLocaleString()} />
                <Figure label="Units held now" value={p.dealings.units_held.toLocaleString()} />
              </div>
              {p.dealings.entered_investors > p.dealings.buyers && (
                <p className="text-xs text-muted-foreground">
                  <span>The site's card shows the investor figure an admin entered, which is larger than the one counted here:</span>{" "}
                  <span dir="ltr">{p.dealings.entered_investors.toLocaleString()}</span>
                </p>
              )}
              <Card>
                <CardContent className="pt-4">
                  <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                    <Field label="Location">
                      <bdi translate="no">{p.location}</bdi>
                      {p.city && (
                        <span>
                          {" "}
                          · <bdi translate="no">{p.city}</bdi>
                        </span>
                      )}
                    </Field>
                    <Field label="Country">{p.country ? countryName(p.country) : "—"}</Field>
                    <Field label="Project">
                      {p.project ? (
                        <Link to={`/control-center/projects/${p.project.id}`} className="hover:underline">
                          <bdi translate="no">{p.project.name}</bdi>
                        </Link>
                      ) : (
                        "—"
                      )}
                    </Field>
                    <Field label="Developer">
                      {p.developer ? (
                <Link to={`/control-center/developers/${p.developer.id}`} className="hover:underline">
                  <bdi translate="no">{p.developer.name ?? p.developer.id}</bdi>
                </Link>
              ) : (
                "—"
              )}
                    </Field>
                    <Field label="Owner">
                      {p.owner ? (
                        <Link to={`/control-center/owners/${p.owner.id}`} className="hover:underline">
                          <bdi translate="no">{p.owner.name || p.owner.email || p.owner.id}</bdi>
                        </Link>
                      ) : (
                        "—"
                      )}
                    </Field>
                    <Field label="Legal entity (SPV)">
                      <bdi translate="no">{p.spv.name ?? "—"}</bdi>
                      {p.spv.registration && (
                        <div className="text-xs text-muted-foreground" translate="no">
                          {p.spv.registration}
                        </div>
                      )}
                    </Field>
                    <Field label="Total value">
                      <span dir="ltr">{money(p.total_value, p.currency)}</span>
                    </Field>
                    <Field label="Approved value">
                      <span dir="ltr">{money(p.approved_value, p.currency)}</span>
                      {p.approved_value_at && (
                        <div className="text-xs text-muted-foreground">{day(p.approved_value_at)}</div>
                      )}
                    </Field>
                    <Field label="Unit price">
                      <span dir="ltr">{money(p.unit_price, p.currency)}</span>
                    </Field>
                    <Field label="Expected completion">{day(p.expected_completion)}</Field>
                    <Field label="Expected yield">{p.expected_yield ? `${p.expected_yield}%` : "—"}</Field>
                    <Field label="Listed (UTC)">{day(p.created_at)}</Field>
                  </dl>
                </CardContent>
              </Card>
              <h3 className="font-medium">Documents</h3>
              {p.documents.length === 0 ? (
                <p className="text-sm text-muted-foreground">No document on file.</p>
              ) : (
                <Table head={["Kind", "Title", "Issued by", "Issued on", "Added (UTC)"]}>
                  {p.documents.map((d) => (
                    <tr key={d.id} className={row}>
                      <td className={cell}>{DOC_TYPE[d.type] ?? d.type}</td>
                      <td className={cell}>
                        <bdi translate="no">{d.title}</bdi>
                      </td>
                      <td className={cell}>
                        <bdi translate="no">{d.issuer ?? "—"}</bdi>
                      </td>
                      <td className={cell}>{day(d.issued_on)}</td>
                      <td className={cell}>{day(d.added_at)}</td>
                    </tr>
                  ))}
                </Table>
              )}
              <p className="text-xs text-muted-foreground">Documents open from the listing editor.</p>
              <h3 className="font-medium">Valuations</h3>
              <Valuations rows={p.valuations} currency={p.currency} />
            </TabsContent>
            <TabsContent value="buyers" className="pt-2">
              {tab === "buyers" && <Buyers id={p.id} me={me} currency={p.currency} />}
            </TabsContent>
            <TabsContent value="overdue" className="pt-2">
              {tab === "overdue" && <Overdue id={p.id} me={me} currency={p.currency} />}
            </TabsContent>
            <TabsContent value="transfers" className="pt-2">
              {tab === "transfers" && <Transfers id={p.id} me={me} />}
            </TabsContent>
            <TabsContent value="secondary" className="pt-2">
              {tab === "secondary" && <Secondary id={p.id} me={me} currency={p.currency} />}
            </TabsContent>
            <TabsContent value="liquidity" className="pt-2">
              {tab === "liquidity" && <Liquidity id={p.id} me={me} currency={p.currency} />}
            </TabsContent>
            <TabsContent value="prices" className="pt-2">
              {tab === "prices" && <Prices id={p.id} me={me} />}
            </TabsContent>
            <TabsContent value="returns" className="pt-2">
              {tab === "returns" && <Returns id={p.id} me={me} />}
            </TabsContent>
          </Tabs>
        </>
      )}
    </div>
  );
}
