import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  ccApi,
  type CcMe,
  type InvestorHoldings,
  type InvestorInvestments,
  type InvestorPlan,
  type InvestorReturns,
} from "@/lib/controlApi";
import { countryName } from "@/lib/residence";
import { Audit, Certificates, Exits, Payouts, Support, Transfers, Wallet } from "./InvestorActivity";
import { day, errorText, KYC_LABEL, opensStatements, usd, useTab, word } from "./fileFormat";
import InvestorStatements from "./InvestorStatements";
import { Field, Figure, Shown, State, Table } from "./fileParts";
import { PageHero } from "./PageHero";


function Investments({ id }: { id: string }) {
  const q = useTab<InvestorInvestments>(id, "investments");
  const d = q.data;
  return (
    <div className="space-y-4">
      <State q={q} empty={d?.purchases.length === 0} />
      {d && d.purchases.length > 0 && (
        <>
          <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <Figure label="Invested" value={usd(d.summary.invested)} />
            <Figure label="Direct purchases" value={usd(d.summary.direct)} />
            <Figure label="Charged for them, fees included" value={usd(d.summary.charged)} />
            <Figure label="Installment plans started" value={usd(d.summary.plans)} />
            <Figure label="Reinvested returns" value={usd(d.summary.reinvested)} />
            <Figure label="Different properties" value={d.summary.properties.length} />
          </div>
          {d.summary.properties.length > 0 && (
            <p className="text-sm text-muted-foreground">
              {d.summary.properties.map((p) => p.title ?? p.id).join(" · ")}
            </p>
          )}
          <Shown shown={d.purchases.length} total={d.total} />
          <Table
            head={["Date (UTC)", "Property", "Channel", "Units", "Unit price", "Value", "Platform fee", "Charged", "Status"]}
          >
            {d.purchases.map((p) => (
              <tr key={p.id} className="border-b last:border-0">
                <td className="py-2 pe-4 whitespace-nowrap">{day(p.at)}</td>
                <td className="py-2 pe-4">
                  <bdi>{p.property_title ?? "—"}</bdi>
                </td>
                <td className="py-2 pe-4">{word(p.channel)}</td>
                <td className="py-2 pe-4">{p.units}</td>
                <td className="py-2 pe-4">{usd(p.unit_price)}</td>
                <td className="py-2 pe-4">{usd(p.value)}</td>
                <td className="py-2 pe-4">{usd(p.platform_fee)}</td>
                <td className="py-2 pe-4">{usd(p.charged)}</td>
                <td className="py-2 pe-4">
                  {p.went_through ? word(p.status) : <Badge variant="outline">{word(p.status)}</Badge>}
                </td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </div>
  );
}

function Holdings({ id }: { id: string }) {
  const q = useTab<InvestorHoldings>(id, "holdings");
  const d = q.data;
  return (
    <div className="space-y-4">
      <State q={q} empty={d !== undefined && d.positions.length === 0 && d.movements.length === 0} />
      {d && (d.positions.length > 0 || d.movements.length > 0) && (
        <>
          <Figure label="Value today, at today's unit prices" value={usd(d.value)} />
          <Table head={["Property", "Units", "Unit price today", "Value"]}>
            {d.positions.map((p) => (
              <tr key={p.property_id} className="border-b last:border-0">
                <td className="py-2 pe-4">
                  <bdi>{p.title ?? "—"}</bdi>
                  {p.test && (
                    <Badge variant="outline" className="ms-2">
                      Test data
                    </Badge>
                  )}
                </td>
                <td className="py-2 pe-4">{p.units}</td>
                <td className="py-2 pe-4">{usd(p.unit_price)}</td>
                <td className="py-2 pe-4">{usd(p.value)}</td>
              </tr>
            ))}
          </Table>
          <h3 className="font-medium pt-2">Unit movements</h3>
          <Shown shown={d.movements_shown} total={d.movements_total} />
          <Table head={["Date (UTC)", "Property", "Movement", "Units", "Other party"]}>
            {d.movements.map((m) => (
              <tr key={m.id} className="border-b last:border-0">
                <td className="py-2 pe-4 whitespace-nowrap">{day(m.at)}</td>
                <td className="py-2 pe-4">
                  <bdi>{m.property_title ?? "—"}</bdi>
                </td>
                <td className="py-2 pe-4">{m.label}</td>
                <td className="py-2 pe-4" dir="ltr">
                  {m.units > 0 ? `+${m.units}` : m.units}
                </td>
                <td className="py-2 pe-4">
                  <bdi translate="no">{m.counterparty ?? "—"}</bdi>
                </td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </div>
  );
}

function Installments({ id }: { id: string }) {
  const q = useTab<{ plans: InvestorPlan[] }>(id, "installments");
  const plans = q.data?.plans;
  return (
    <div className="space-y-4">
      <State q={q} empty={plans?.length === 0} />
      {plans?.map((p) => (
        <Card key={p.id}>
          <CardHeader className="pb-2">
            <CardTitle className="text-base flex flex-wrap items-center gap-2">
              <bdi>{p.property_title ?? "—"}</bdi>
              <Badge variant="secondary">{word(p.status)}</Badge>
              {p.part_of_another && <Badge variant="outline">Part of another plan</Badge>}
              {p.late > 0 && (
                <Badge variant="destructive" className="gap-1">
                  <span>Late</span>
                  <span>{p.late}</span>
                </Badge>
              )}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {p.taken_over_at && (
              <p className="text-sm text-muted-foreground">
                <span>Taken over from another investor</span>
                <span> · </span>
                {day(p.taken_over_at)}
                {p.entry_price && (
                  <>
                    <span> · </span>
                    <span>Entry price per unit</span> {usd(p.entry_price)}
                  </>
                )}
              </p>
            )}
            <dl className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
              <Field label="Units (vested)">
                {p.units} ({p.vested_units})
              </Field>
              <Field label="Down payment">
                {p.down_payment ? `${usd(p.down_payment.amount)} · ${p.down_payment.pct}%` : "—"}
              </Field>
              <Field label="Principal paid">{usd(p.paid)}</Field>
              <Field label="Principal still to pay">
                {usd(p.remaining)}
                {Number(p.remaining_fees) > 0 && (
                  <div className="text-xs text-muted-foreground">
                    <span>Fees still to pay</span> {usd(p.remaining_fees)}
                  </div>
                )}
              </Field>
              <Field label="Next due (UTC)">{day(p.next_due)}</Field>
              <Field label="Late">{p.late > 0 ? usd(p.late_amount) : "—"}</Field>
            </dl>
            <Table head={["#", "Kind", "Due (UTC)", "Amount", "Status", "Paid (UTC)"]}>
              {p.schedule.map((s) => (
                <tr key={s.seq} className={s.late ? "border-b last:border-0 text-destructive" : "border-b last:border-0"}>
                  <td className="py-1.5 pe-4">{s.seq}</td>
                  <td className="py-1.5 pe-4">{word(s.kind)}</td>
                  <td className="py-1.5 pe-4">{day(s.due_date)}</td>
                  <td className="py-1.5 pe-4">{usd(s.amount)}</td>
                  <td className="py-1.5 pe-4">
                    {word(s.status)}
                    {s.late && (
                      <>
                        <span> · </span>
                        <span>Late</span>
                      </>
                    )}
                  </td>
                  <td className="py-1.5 pe-4">
                    {day(s.paid_at)}
                    {s.by_previous_holder && <div className="text-xs text-muted-foreground">By the previous holder</div>}
                  </td>
                </tr>
              ))}
            </Table>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

function Returns({ id }: { id: string }) {
  const q = useTab<InvestorReturns>(id, "returns");
  const d = q.data;
  return (
    <div className="space-y-4">
      <State q={q} empty={d?.lines.length === 0} />
      {d && d.lines.length > 0 && (
        <>
          <Figure label="Paid to the wallet" value={usd(d.paid)} />
          <Table head={["Period", "Property", "Units", "Gross", "Management fee", "Net", "State"]}>
            {d.lines.map((l) => (
              <tr key={l.id} className="border-b last:border-0">
                <td className="py-2 pe-4 whitespace-nowrap" translate="no">
                  {l.period}
                </td>
                <td className="py-2 pe-4">
                  <bdi>{l.property_title ?? "—"}</bdi>
                </td>
                <td className="py-2 pe-4">{l.units}</td>
                <td className="py-2 pe-4">{usd(l.gross)}</td>
                <td className="py-2 pe-4">{usd(l.management_fee)}</td>
                <td className="py-2 pe-4">{usd(l.net)}</td>
                <td className="py-2 pe-4">{l.paid ? "Paid" : "To be paid"}</td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </div>
  );
}

/** The tabs beyond the investor file's own area, and the area each also needs. */
const NEEDS: Record<string, keyof CcMe["areas"] | undefined> = {
  wallet: "finance",
  payouts: "finance",
  support: "support",
  audit: "audit",
};
const KNOWN = new Set([
  "overview",
  "investments",
  "holdings",
  "installments",
  "returns",
  "certificates",
  "exits",
  "wallet",
  "transfers",
  "payouts",
  "support",
  "audit",
]);

export default function InvestorFile({ me }: { me: CcMe }) {
  const opens = (t: string) => {
    const area = NEEDS[t];
    return !area || (me.areas[area]?.access ?? "none") !== "none";
  };
  const { investorId = "" } = useParams();
  // the tab is in the address, so a link can open one (the WD- trace opens "payouts")
  const [params, setParams] = useSearchParams();
  // a link may name a tab this role does not open, or none that exists: show the overview
  const asked = params.get("tab") ?? "overview";
  const tab = KNOWN.has(asked) && opens(asked) ? asked : "overview";
  const setTab = (t: string) => setParams(t === "overview" ? {} : { tab: t }, { replace: true });
  const marked = params.get("withdrawal");
  const q = useQuery({ queryKey: ["cc", "investor", investorId], queryFn: () => ccApi.investor(investorId) });
  const o = q.data;

  return (
    <div className="space-y-6">
      <Link to="/control-center/investors" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
        Investors
      </Link>
      {q.isLoading && <p className="text-sm text-muted-foreground">Loading…</p>}
      {q.error && <p className="text-sm text-destructive">{errorText(q.error)}</p>}
      {o && (
        <>
          <PageHero>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-2xl font-semibold">
                <bdi translate="no">{o.name || o.email || o.id}</bdi>
              </h1>
              {o.closed && <Badge variant="outline">Closed</Badge>}
              {o.test && <Badge variant="outline">Test data</Badge>}
              {o.staff && <Badge variant="secondary">Staff</Badge>}
              {!o.investor && !o.staff && <Badge variant="outline">Not an investor</Badge>}
            </div>
          </PageHero>

          <Tabs value={tab} onValueChange={setTab}>
            <TabsList className="flex-wrap h-auto">
              <TabsTrigger value="overview">Overview</TabsTrigger>
              <TabsTrigger value="investments">Investments</TabsTrigger>
              <TabsTrigger value="holdings">Holdings</TabsTrigger>
              <TabsTrigger value="installments">Installments</TabsTrigger>
              <TabsTrigger value="returns">Returns</TabsTrigger>
              <TabsTrigger value="certificates">Certificates</TabsTrigger>
              <TabsTrigger value="exits">Exit requests</TabsTrigger>
              {opens("wallet") && <TabsTrigger value="wallet">Wallet</TabsTrigger>}
              <TabsTrigger value="transfers">Transfers, gifts and family</TabsTrigger>
              {opens("payouts") && <TabsTrigger value="payouts">Bank accounts and withdrawals</TabsTrigger>}
              {opens("support") && <TabsTrigger value="support">Support</TabsTrigger>}
              {opens("audit") && <TabsTrigger value="audit">Audit trail</TabsTrigger>}
            </TabsList>

            <TabsContent value="overview" className="space-y-4 pt-2">
              <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
                <Figure label="Invested" value={usd(o.figures.invested)} />
                <Figure label="Purchases" value={o.figures.purchases} />
                <Figure label="Properties bought" value={o.figures.properties_bought} />
                <Figure label="Installment plans" value={o.figures.plans} />
                <Figure label="Properties held" value={`${o.figures.properties_held} · ${o.figures.units_held}`} />
                <Figure label="Returns paid" value={usd(o.figures.returns_paid)} />
              </div>
              <Card>
                <CardContent className="pt-6">
                  <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                    <Field label="Email">
                      <bdi translate="no" dir="ltr">
                        {o.email ?? "—"}
                      </bdi>
                    </Field>
                    <Field label="Phone">
                      <bdi translate="no" dir="ltr">
                        {o.phone ?? "—"}
                      </bdi>
                    </Field>
                    <Field label="Country of residence">{o.country ? countryName(o.country) : "Not given"}</Field>
                    <Field label="Joined (UTC)">{day(o.joined_at)}</Field>
                    <Field label="Signed up through">{word(o.source)}</Field>
                    <Field label="Two-factor sign-in">{o.two_factor ? "On" : "Off"}</Field>
                    <Field label="Identity check">
                      {KYC_LABEL[o.kyc.status] ?? o.kyc.status}
                      {o.kyc.verified_at && (
                        <>
                          <span> · </span>
                          {day(o.kyc.verified_at)}
                        </>
                      )}
                      {o.kyc.manual_review && (
                        <>
                          <span> · </span>
                          <span>Manual review</span>
                        </>
                      )}
                    </Field>
                    <Field label="Broker">
                      <bdi translate="no">{o.broker ? o.broker.name || o.broker.email : "—"}</bdi>
                    </Field>
                    <Field label="Account">
                      {o.closed ? (
                        <>
                          <span>Closed</span>
                          <span> · </span>
                          {day(o.closed_at)}
                          {o.closed_reason && (
                            <>
                              <span> · </span>
                              <bdi translate="no">{o.closed_reason}</bdi>
                            </>
                          )}
                        </>
                      ) : (
                        "Open"
                      )}
                    </Field>
                  </dl>
                </CardContent>
              </Card>
              {opensStatements(me) && <InvestorStatements id={o.id} me={me} />}
            </TabsContent>
            <TabsContent value="investments" className="pt-2">
              {tab === "investments" && <Investments id={o.id} />}
            </TabsContent>
            <TabsContent value="holdings" className="pt-2">
              {tab === "holdings" && <Holdings id={o.id} />}
            </TabsContent>
            <TabsContent value="installments" className="pt-2">
              {tab === "installments" && <Installments id={o.id} />}
            </TabsContent>
            <TabsContent value="returns" className="pt-2">
              {tab === "returns" && <Returns id={o.id} />}
            </TabsContent>
            <TabsContent value="certificates" className="pt-2">
              {tab === "certificates" && <Certificates id={o.id} />}
            </TabsContent>
            <TabsContent value="exits" className="pt-2">
              {tab === "exits" && <Exits id={o.id} />}
            </TabsContent>
            <TabsContent value="wallet" className="pt-2">
              {tab === "wallet" && opens("wallet") && <Wallet id={o.id} />}
            </TabsContent>
            <TabsContent value="transfers" className="pt-2">
              {tab === "transfers" && <Transfers id={o.id} />}
            </TabsContent>
            <TabsContent value="payouts" className="pt-2">
              {tab === "payouts" && opens("payouts") && <Payouts id={o.id} marked={marked} />}
            </TabsContent>
            <TabsContent value="support" className="pt-2">
              {tab === "support" && opens("support") && <Support id={o.id} />}
            </TabsContent>
            <TabsContent value="audit" className="pt-2">
              {tab === "audit" && opens("audit") && <Audit id={o.id} />}
            </TabsContent>
          </Tabs>
        </>
      )}
    </div>
  );
}
