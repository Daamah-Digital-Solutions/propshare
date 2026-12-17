/** Service providers and their fees (PRV-1 … PRV-6, FEE-1 … FEE-9): the fee register, the cost of
 * each service against the revenue it brings, the providers with their agreed prices, imports
 * (a statement file, Stripe, estimates from our own records), and a fee's file. */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Download, Plus, Upload } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { saveBlob } from "@/lib/certificates";
import type { CcMe } from "@/lib/controlApi";
import {
  recordsApi,
  type FeeFile,
  type ImportResult,
  type ProviderFile,
  type ProviderRow,
  type Query,
} from "@/lib/recordsApi";
import { day, errorText } from "../fileFormat";
import { Figure, State, Table } from "../fileParts";
import { PageHero } from "../PageHero";
import {
  acts,
  Amount,
  Block,
  Choose,
  codes,
  CsvButton,
  Documents,
  Facts,
  Field,
  FormDialog,
  HistoryList,
  LongField,
  Name,
  nm,
  Period,
  ReasonDialog,
  StateBadge,
  thisMonth,
  Usd,
  useAct,
  useListOptions,
  useSetup,
  views,
  w,
  WORD,
} from "./common";

const KINDS = ["fee", "refund", "adjustment", "reversal"];
const PAY_STATES = ["unpaid", "paid", "deducted"];
const BORNE = ["platform", "investor", "owner", "shared"];
const BASES = ["transaction", "verification", "usage", "monthly", "yearly", "one_time"];
const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

const useProviders = () =>
  useQuery({ queryKey: ["cc", "records", "providers"], queryFn: recordsApi.providers });

export function FeesPage({ me }: { me: CcMe }) {
  return (
    <div className="space-y-6">
      <PageHero>
        <h1 className="text-2xl font-bold">Service providers and fees</h1>
        <p className="text-sm opacity-90">
          What each provider charges, entered by hand, imported from its statement or estimated from
          our own records; and what each service costs against the revenue it brings.
        </p>
      </PageHero>
      <Tabs defaultValue="fees">
        <TabsList className="flex-wrap h-auto">
          <TabsTrigger value="fees">Fees</TabsTrigger>
          <TabsTrigger value="costs">Cost of each service</TabsTrigger>
          <TabsTrigger value="providers">Providers</TabsTrigger>
          {acts(me.areas.costs) && <TabsTrigger value="import">Import and estimates</TabsTrigger>}
        </TabsList>
        <TabsContent value="fees" className="pt-4">
          <FeeRegister me={me} />
        </TabsContent>
        <TabsContent value="costs" className="pt-4">
          <Costs me={me} />
        </TabsContent>
        <TabsContent value="providers" className="pt-4">
          <Providers me={me} />
        </TabsContent>
        {acts(me.areas.costs) && (
          <TabsContent value="import" className="pt-4">
            <Imports />
          </TabsContent>
        )}
      </Tabs>
    </div>
  );
}

function FeeRegister({ me }: { me: CcMe }) {
  const [q, setQ] = useState<Query>(thisMonth());
  const set = (k: string, v: string | undefined) => setQ((p) => ({ ...p, [k]: v }));
  const [adding, setAdding] = useState(false);
  const [chosen, setChosen] = useState<string[]>([]);
  const providers = useProviders();
  const data = useQuery({
    queryKey: ["cc", "records", "fees", q],
    queryFn: () => recordsApi.fees(q),
  });
  const post = useAct(
    () => recordsApi.postFees(chosen),
    (e) => {
      setChosen([]);
      toast.success(`Draft expense ${e.ref} made from the fees.`);
    },
  );
  const t = data.data?.totals;
  const postable = (r: { borne_by: string; expense: unknown; void_reason: string | null }) =>
    r.borne_by === "platform" && !r.expense && !r.void_reason;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <Period q={q} set={set} />
        <Choose
          id="fee-prov"
          label="Provider"
          value={q.provider}
          onChange={(v) => set("provider", v)}
          options={(providers.data ?? []).map((p) => ({ value: p.id, label: p.name }))}
          all
        />
        <Choose id="fee-kind" label="Kind" value={q.kind} onChange={(v) => set("kind", v)} options={codes(KINDS)} all />
        <Choose id="fee-pay" label="Payment" value={q.payment_status} onChange={(v) => set("payment_status", v)} options={codes(PAY_STATES)} all />
        <Choose id="fee-borne" label="Borne by" value={q.borne_by} onChange={(v) => set("borne_by", v)} options={codes(BORNE)} all />
        <Choose
          id="fee-posted"
          label="Posted to an expense"
          value={q.posted}
          onChange={(v) => set("posted", v)}
          options={codes(["yes", "no"])}
          all
        />
        <Choose id="fee-est" label="Estimated" value={q.estimated} onChange={(v) => set("estimated", v)} options={codes(["yes", "no"])} all />
      </div>
      <div className="flex flex-wrap gap-2">
        {acts(me.areas.costs) && (
          <Button size="sm" onClick={() => setAdding(true)}>
            <Plus className="h-4 w-4 me-1" aria-hidden="true" />
            New fee
          </Button>
        )}
        {acts(me.areas.costs) && chosen.length > 0 && (
          <Button size="sm" variant="secondary" disabled={post.isPending} onClick={() => post.mutate(undefined)}>
            {`Make one expense of the ${chosen.length} chosen fees`}
          </Button>
        )}
        {me.areas.costs?.export && <CsvButton path="/fees/export.csv" q={q} name="provider-fees.csv" />}
      </div>
      {t && (
        <div className="grid gap-3 sm:grid-cols-3">
          <Figure label="Cost in USD (fees less refunds)" value={<Usd v={t.cost_usd} />} />
          <Figure label="Without an exchange rate" value={t.without_rate} />
          <Figure label="Estimated, not invoiced yet" value={t.estimated} />
        </div>
      )}
      <State q={data} empty={data.data?.rows.length === 0} />
      {data.data && data.data.rows.length > 0 && (
        <Table head={["", "Reference", "Date", "Provider", "Service", "Kind", "Total", "Cost in USD", "Borne by", "Payment", "Expense"]}>
          {data.data.rows.map((r) => (
            <tr key={r.id} className={row}>
              <td className={cell}>
                {acts(me.areas.costs) && postable(r) && (
                  <Checkbox
                    aria-label="Choose the fee"
                    checked={chosen.includes(r.id)}
                    onCheckedChange={(c) => setChosen((all) => (c ? [...all, r.id] : all.filter((x) => x !== r.id)))}
                  />
                )}
              </td>
              <td className={cell}>
                <Link to={`/control-center/records/fees/${r.id}`} className="font-medium hover:underline" dir="ltr">
                  {r.ref}
                </Link>
                {r.estimated && <div className="text-xs text-amber-700">Estimated</div>}
                {r.void_reason && <div className="text-xs text-red-700">Voided</div>}
              </td>
              <td className={`${cell} whitespace-nowrap`}>{day(r.fee_date)}</td>
              <td className={cell}>
                <Name>{r.provider.name}</Name>
              </td>
              <td className={cell}>
                <Name>{r.service}</Name>
              </td>
              <td className={cell}>{w(r.kind)}</td>
              <td className={cell}>
                <Amount v={r.total} currency={r.currency} />
              </td>
              <td className={cell}>
                <Usd v={r.cost_usd} />
              </td>
              <td className={cell}>{w(r.borne_by)}</td>
              <td className={cell}>{w(r.payment_status)}</td>
              <td className={cell}>
                {r.expense ? (
                  <Link to={`/control-center/records/expenses/${r.expense.id}`} className="hover:underline" dir="ltr">
                    {r.expense.ref}
                  </Link>
                ) : (
                  "—"
                )}
              </td>
            </tr>
          ))}
        </Table>
      )}
      {acts(me.areas.costs) && (
        <p className="text-xs text-muted-foreground">
          Fees the platform bears can be turned into one draft expense: choose fees of one provider in one currency.
        </p>
      )}
      {adding && <FeeForm onClose={() => setAdding(false)} />}
    </div>
  );
}

function FeeForm({ onClose, fee }: { onClose: () => void; fee?: FeeFile }) {
  const providers = useProviders();
  const platforms = useListOptions("platform");
  const entities = useListOptions("entity");
  const [f, setF] = useState<Record<string, string | undefined>>(
    fee
      ? {
          provider_id: fee.provider.id,
          service: fee.service ?? undefined,
          kind: fee.kind,
          basis: fee.basis ?? undefined,
          platform_id: fee.platform?.id,
          entity_id: fee.entity?.id,
          currency: fee.currency,
          amount: fee.amount,
          tax: fee.tax,
          fee_date: fee.fee_date,
          invoice_date: fee.invoice_date ?? undefined,
          due_date: fee.due_date ?? undefined,
          paid_date: fee.paid_date ?? undefined,
          payment_status: fee.payment_status,
          operation_ref: fee.operation_ref ?? undefined,
          source_ref: fee.source_ref ?? undefined,
          borne_by: fee.borne_by,
          notes: fee.notes ?? undefined,
        }
      : {
          fee_date: new Date().toISOString().slice(0, 10),
          currency: "USD",
          tax: "0",
          kind: "fee",
          payment_status: "unpaid",
          borne_by: "platform",
        },
  );
  const set = (k: string) => (v: string | undefined) => setF((p) => ({ ...p, [k]: v || undefined }));
  const save = useAct(
    () => (fee ? recordsApi.updateFee(fee.id, f) : recordsApi.addFee(f)),
    onClose,
    "The fee is saved.",
  );
  return (
    <FormDialog
      open
      wide
      onOpenChange={(o) => !o && onClose()}
      title={fee ? `Edit ${fee.ref}` : "New fee"}
      busy={save.isPending}
      onSubmit={() => save.mutate(undefined)}
    >
      <Choose
        id="fe-prov"
        label="Provider"
        value={f.provider_id}
        onChange={set("provider_id")}
        options={(providers.data ?? []).map((p) => ({ value: p.id, label: p.name }))}
        className="w-full"
      />
      <Field id="fe-service" label="Service" value={f.service} onChange={set("service")} className="w-full" />
      <Choose id="fe-kind" label="Kind" value={f.kind} onChange={set("kind")} options={codes(KINDS)} className="w-full" />
      <Choose id="fe-basis" label="Charged" value={f.basis} onChange={set("basis")} options={codes(BASES)} none className="w-full" />
      <Field id="fe-date" label="Fee date" type="date" value={f.fee_date} onChange={set("fee_date")} className="w-full" required />
      <Field id="fe-inv" label="Invoice date" type="date" value={f.invoice_date} onChange={set("invoice_date")} className="w-full" />
      <Field id="fe-due" label="Due date" type="date" value={f.due_date} onChange={set("due_date")} className="w-full" />
      <Field id="fe-paid" label="Paid on" type="date" value={f.paid_date} onChange={set("paid_date")} className="w-full" />
      <Field id="fe-cur" label="Currency" value={f.currency} onChange={(v) => set("currency")(v.toUpperCase())} className="w-full" />
      <Field id="fe-amount" label="Amount before tax" type="number" value={f.amount} onChange={set("amount")} className="w-full" required />
      <Field id="fe-tax" label="Tax" type="number" value={f.tax} onChange={set("tax")} className="w-full" />
      <Choose id="fe-pay" label="Payment" value={f.payment_status} onChange={set("payment_status")} options={codes(PAY_STATES)} className="w-full" />
      <Choose id="fe-borne" label="Borne by" value={f.borne_by} onChange={set("borne_by")} options={codes(BORNE)} className="w-full" />
      <Choose id="fe-plat" label="Platform" value={f.platform_id} onChange={set("platform_id")} options={platforms} none className="w-full" />
      <Choose id="fe-ent" label="Entity" value={f.entity_id} onChange={set("entity_id")} options={entities} none className="w-full" />
      <Field id="fe-op" label="Operation reference" value={f.operation_ref} onChange={set("operation_ref")} className="w-full" />
      <Field id="fe-src" label="Provider's reference" value={f.source_ref} onChange={set("source_ref")} className="w-full" />
      <LongField id="fe-notes" label="Notes" value={f.notes} onChange={set("notes")} />
    </FormDialog>
  );
}

function Costs({ me }: { me: CcMe }) {
  const [q, setQ] = useState<Query>(thisMonth());
  const set = (k: string, v: string | undefined) => setQ((p) => ({ ...p, [k]: v }));
  const data = useQuery({ queryKey: ["cc", "records", "costs", q], queryFn: () => recordsApi.costs(q) });
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <Period q={q} set={set} />
        {me.areas.costs?.export && <CsvButton path="/fees/costs.csv" q={q} name="service-costs.csv" />}
      </div>
      {data.data && <p className="text-xs text-muted-foreground">{data.data.note}</p>}
      <State q={data} empty={data.data?.providers.length === 0} />
      {data.data && data.data.providers.length > 0 && (
        <Table head={["Provider", "Services", "Fees", "Cost", "Revenue it brings", "Revenue less cost"]}>
          {data.data.providers.map((p) => (
            <tr key={p.provider.id} className={row}>
              <td className={cell}>
                <Name>{p.provider.name}</Name>
                {(p.without_rate > 0 || p.estimated > 0) && (
                  <div className="text-xs text-amber-700">
                    {p.without_rate > 0 && <span>{`${p.without_rate} without a rate`} </span>}
                    {p.estimated > 0 && <span>{`${p.estimated} estimated`}</span>}
                  </div>
                )}
              </td>
              <td className={cell}>
                <ul className="space-y-0.5">
                  {p.services.map((s) => (
                    <li key={s.service ?? "-"} className="text-xs">
                      <Name>{s.service ?? "—"}</Name> · <Usd v={s.cost_usd} />
                    </li>
                  ))}
                </ul>
              </td>
              <td className={cell}>{p.fees}</td>
              <td className={cell}>
                <Usd v={p.cost_usd} />
              </td>
              <td className={cell}>
                {p.revenue_kinds.length ? <Usd v={p.revenue_usd} /> : <span className="text-xs text-muted-foreground">Not linked to a revenue</span>}
              </td>
              <td className={cell}>{p.revenue_kinds.length ? <Usd v={p.margin_usd} /> : "—"}</td>
            </tr>
          ))}
        </Table>
      )}
    </div>
  );
}

function Providers({ me }: { me: CcMe }) {
  const data = useProviders();
  const [adding, setAdding] = useState(false);
  return (
    <div className="space-y-4">
      {acts(me.areas.costs) && (
        <Button size="sm" onClick={() => setAdding(true)}>
          <Plus className="h-4 w-4 me-1" aria-hidden="true" />
          New provider
        </Button>
      )}
      <State q={data} empty={data.data?.length === 0} />
      {data.data && data.data.length > 0 && (
        <Table head={["Reference", "Name", "Services", "Category", "Platform", "Fees", "Active"]}>
          {data.data.map((p) => (
            <tr key={p.id} className={row}>
              <td className={cell}>
                <Link to={`/control-center/records/providers/${p.id}`} className="font-medium hover:underline" dir="ltr">
                  {p.ref}
                </Link>
              </td>
              <td className={cell}>
                <Name>{p.name}</Name>
              </td>
              <td className={cell}>
                <Name>{p.services}</Name>
              </td>
              <td className={cell}>{nm(p.category)}</td>
              <td className={cell}>{nm(p.platform)}</td>
              <td className={cell}>{p.fees ?? 0}</td>
              <td className={cell}>{p.active ? "Yes" : "No"}</td>
            </tr>
          ))}
        </Table>
      )}
      {adding && <ProviderForm onClose={() => setAdding(false)} />}
    </div>
  );
}

function ProviderForm({ onClose, provider }: { onClose: () => void; provider?: ProviderRow }) {
  const setup = useSetup();
  const categories = useListOptions("service_category");
  const platforms = useListOptions("platform");
  const entities = useListOptions("entity");
  const [f, setF] = useState<Record<string, string | undefined>>(
    provider
      ? {
          name: provider.name,
          services: provider.services ?? undefined,
          category_id: provider.category?.id,
          account_ref: provider.account_ref ?? undefined,
          platform_id: provider.platform?.id,
          entity_id: provider.entity?.id,
          contact_name: provider.contact_name ?? undefined,
          contact_email: provider.contact_email ?? undefined,
          contact_phone: provider.contact_phone ?? undefined,
          admin_url: provider.admin_url ?? undefined,
          notes: provider.notes ?? undefined,
          active: provider.active ? "yes" : "no",
        }
      : { active: "yes" },
  );
  const [kinds, setKinds] = useState<string[]>(provider?.revenue_kinds ?? []);
  const set = (k: string) => (v: string | undefined) => setF((p) => ({ ...p, [k]: v || undefined }));
  const body = () => ({ ...f, revenue_kinds: kinds, active: f.active !== "no" });
  const save = useAct(
    () => (provider ? recordsApi.updateProvider(provider.id, body()) : recordsApi.addProvider(body())),
    onClose,
    "The provider is saved.",
  );
  return (
    <FormDialog
      open
      wide
      onOpenChange={(o) => !o && onClose()}
      title={provider ? `Edit ${provider.name}` : "New provider"}
      busy={save.isPending}
      onSubmit={() => save.mutate(undefined)}
    >
      <Field id="pr-name" label="Name" value={f.name} onChange={set("name")} className="w-full" required />
      <Field id="pr-services" label="Services" value={f.services} onChange={set("services")} className="w-full" />
      <Choose id="pr-cat" label="Category" value={f.category_id} onChange={set("category_id")} options={categories} none className="w-full" />
      <Field id="pr-acc" label="Account reference with the provider" value={f.account_ref} onChange={set("account_ref")} className="w-full" />
      <Choose id="pr-plat" label="Platform" value={f.platform_id} onChange={set("platform_id")} options={platforms} none className="w-full" />
      <Choose id="pr-ent" label="Contracting entity" value={f.entity_id} onChange={set("entity_id")} options={entities} none className="w-full" />
      <Field id="pr-cn" label="Contact name" value={f.contact_name} onChange={set("contact_name")} className="w-full" />
      <Field id="pr-ce" label="Contact email" type="email" value={f.contact_email} onChange={set("contact_email")} className="w-full" />
      <Field id="pr-cp" label="Contact phone" value={f.contact_phone} onChange={set("contact_phone")} className="w-full" />
      <Field id="pr-url" label="Dashboard address" value={f.admin_url} onChange={set("admin_url")} className="w-full" placeholder="https://" />
      {provider && <Choose id="pr-active" label="Active" value={f.active} onChange={set("active")} options={codes(["yes", "no"])} className="w-full" />}
      <div className="sm:col-span-2 space-y-2">
        <span className="text-sm font-medium">Revenue this provider serves</span>
        <p className="text-xs text-muted-foreground">Used to set the provider's cost against the revenue it brings.</p>
        <div className="grid gap-2 sm:grid-cols-2">
          {(setup.data?.revenue_kinds ?? []).map((k) => (
            <label key={k} className="flex items-center gap-2 text-sm">
              <Checkbox checked={kinds.includes(k)} onCheckedChange={(c) => setKinds((all) => (c ? [...all, k] : all.filter((x) => x !== k)))} />
              {WORD[k] ?? k}
            </label>
          ))}
        </div>
      </div>
      <LongField id="pr-notes" label="Notes" value={f.notes} onChange={set("notes")} />
    </FormDialog>
  );
}

function Imports() {
  const [file, setFile] = useState<File | null>(null);
  const [checked, setChecked] = useState<ImportResult | null>(null);
  const [since, setSince] = useState(thisMonth().start);
  const [np, setNp] = useState(thisMonth());
  const [month, setMonth] = useState(() => {
    const d = new Date();
    d.setDate(0);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
  });
  const check = useAct((commit: boolean) => recordsApi.importFees(file as File, commit), (r) => {
    setChecked(r);
    if (r.committed) toast.success(`${r.summary.added ?? 0} fees recorded.`);
  });
  const stripe = useAct(() => recordsApi.stripeFees(since), (r) =>
    toast.success(`${r.added ?? 0} added, ${r.already_recorded ?? 0} already recorded.`),
  );
  const nowp = useAct(() => recordsApi.estimate("nowpayments", np), (r) =>
    toast.success(`${r.added ?? 0} estimated, ${r.already_recorded ?? 0} already recorded, ${r.without_rate ?? 0} without a rate.`),
  );
  const sums = useAct(() => recordsApi.estimate("sumsub", { month }), (r) =>
    toast.success(`${r.verifications ?? 0} verifications: ${r.amount ?? ""} ${r.currency ?? ""}`),
  );
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Block title="A provider's statement (CSV or Excel)">
        <p className="text-sm text-muted-foreground">
          Fill the template, one fee per row. Check first: nothing is recorded until you confirm. A fee already recorded (same provider and reference) is skipped.
        </p>
        <div className="flex flex-wrap items-end gap-2">
          <Button
            size="sm"
            variant="outline"
            onClick={async () => {
              try {
                saveBlob(await recordsApi.feeTemplate(), "provider-fees-template.csv");
              } catch (e) {
                toast.error(errorText(e));
              }
            }}
          >
            <Download className="h-4 w-4 me-1" aria-hidden="true" />
            The template
          </Button>
          <div className="space-y-1">
            <Label htmlFor="imp-file">File</Label>
            <Input id="imp-file" type="file" accept=".csv,.xlsx" onChange={(e) => (setFile(e.target.files?.[0] ?? null), setChecked(null))} />
          </div>
          <Button size="sm" disabled={!file || check.isPending} onClick={() => check.mutate(false)}>
            <Upload className="h-4 w-4 me-1" aria-hidden="true" />
            Check the file
          </Button>
          {checked && !checked.committed && (checked.summary.new ?? 0) > 0 && (
            <Button size="sm" variant="secondary" disabled={check.isPending} onClick={() => check.mutate(true)}>
              {`Record the ${checked.summary.new} new fees`}
            </Button>
          )}
        </div>
        {checked && (
          <div className="space-y-2">
            <p className="text-sm">
              {`New: ${checked.summary.new ?? 0} · Recorded: ${checked.summary.added ?? 0} · Already recorded: ${checked.summary.already_recorded ?? 0} · Errors: ${checked.summary.error ?? 0}`}
            </p>
            <Table head={["Row", "Provider", "Reference", "Amount", "Result"]}>
              {checked.rows.map((r) => (
                <tr key={r.row} className={row}>
                  <td className={cell}>{r.row}</td>
                  <td className={cell}>
                    <Name>{r.provider}</Name>
                  </td>
                  <td className={cell}>
                    <Name>{r.reference}</Name>
                  </td>
                  <td className={cell}>
                    <Name>{r.amount}</Name>
                  </td>
                  <td className={cell}>
                    {r.result === "error" ? <span className="text-red-700">{r.error}</span> : <StateBadge code={r.result} />}
                  </td>
                </tr>
              ))}
            </Table>
          </div>
        )}
      </Block>
      <Block title="Stripe">
        <p className="text-sm text-muted-foreground">
          Reads Stripe's balance transactions and records each fee once, with the gross, the fee and the net.
        </p>
        <div className="flex flex-wrap items-end gap-2">
          <Field id="st-since" label="Since" type="date" value={since} onChange={setSince} />
          <Button size="sm" disabled={stripe.isPending} onClick={() => stripe.mutate(undefined)}>
            Read from Stripe
          </Button>
        </div>
      </Block>
      <Block title="NOWPayments estimate">
        <p className="text-sm text-muted-foreground">
          Each crypto payment that went through, times the agreed transaction rate: an estimate until the provider's statement is entered.
        </p>
        <div className="flex flex-wrap items-end gap-2">
          <Field id="np-from" label="From" type="date" value={np.start} onChange={(v) => setNp((p) => ({ ...p, start: v }))} />
          <Field id="np-to" label="To" type="date" value={np.end} onChange={(v) => setNp((p) => ({ ...p, end: v }))} />
          <Button size="sm" disabled={nowp.isPending} onClick={() => nowp.mutate(undefined)}>
            Estimate
          </Button>
        </div>
      </Block>
      <Block title="Sumsub estimate">
        <p className="text-sm text-muted-foreground">
          The month's verifications (each person once) times the agreed price per verification: one estimated fee for the month.
        </p>
        <div className="flex flex-wrap items-end gap-2">
          <Field id="ss-month" label="Month" type="month" value={month} onChange={setMonth} />
          <Button size="sm" disabled={sums.isPending} onClick={() => sums.mutate(undefined)}>
            Estimate
          </Button>
        </div>
      </Block>
    </div>
  );
}

// --- a fee's file ---------------------------------------------------------------------------- //
export function FeeFilePage({ me }: { me: CcMe }) {
  const { feeId = "" } = useParams();
  const data = useQuery({ queryKey: ["cc", "records", "fee", feeId], queryFn: () => recordsApi.fee(feeId) });
  const [dialog, setDialog] = useState<"edit" | "void" | null>(null);
  const voidIt = useAct((reason: string) => recordsApi.voidFee(feeId, reason), () => setDialog(null), "The fee is voided.");
  const f = data.data;
  if (!f) return <State q={data} />;
  return (
    <div className="space-y-6">
      <PageHero>
        <p className="text-sm opacity-80">
          <Link to="/control-center/records/fees" className="hover:underline">
            Service providers and fees
          </Link>
        </p>
        <h1 className="text-2xl font-bold" dir="ltr">
          {f.ref}
        </h1>
        <p className="text-sm opacity-90">
          <Name>{f.provider.name}</Name> · {w(f.kind)}
          {f.estimated && <span> · Estimated</span>}
          {f.void_reason && <span> · Voided</span>}
        </p>
        <div className="flex flex-wrap gap-2 pt-2">
          {f.may.edit && (
            <Button size="sm" variant="secondary" onClick={() => setDialog("edit")}>
              Edit
            </Button>
          )}
          {f.may.void && (
            <Button size="sm" variant="secondary" onClick={() => setDialog("void")}>
              Void the fee
            </Button>
          )}
        </div>
      </PageHero>
      <div className="grid gap-3 sm:grid-cols-3">
        <Figure label="Total" value={<Amount v={f.total} currency={f.currency} />} />
        <Figure label="Cost in USD" value={<Usd v={f.cost_usd} />} />
        <Figure label="Payment" value={w(f.payment_status)} />
      </div>
      <Block title="Details">
        <Facts
          items={[
            ["Service", <Name key="s">{f.service}</Name>],
            ["Charged", w(f.basis)],
            ["Fee date", day(f.fee_date)],
            ["Invoice date", day(f.invoice_date)],
            ["Due date", day(f.due_date)],
            ["Paid on", day(f.paid_date)],
            ["Amount before tax", <Amount key="a" v={f.amount} currency={f.currency} />],
            ["Tax", <Amount key="t" v={f.tax} currency={f.currency} />],
            ["Rate to USD", f.fx_rate ? <span dir="ltr">{`${f.fx_rate} (${f.fx_date ?? ""})`}</span> : "No rate yet"],
            ["Borne by", w(f.borne_by)],
            ["Platform", nm(f.platform)],
            ["Entity", nm(f.entity)],
            ["Gross of the operation", f.gross_amount ? <Amount key="g" v={f.gross_amount} currency={f.currency} /> : "—"],
            ["Net received", f.net_amount ? <Amount key="n" v={f.net_amount} currency={f.currency} /> : "—"],
            ["Operation reference", <Name key="o">{f.operation_ref}</Name>],
            ["Provider's reference", <Name key="r">{f.source_ref}</Name>],
            ["Source", w(f.source)],
            ["Investor", <Name key="i">{f.investor?.email}</Name>],
            ["Property", <Name key="p">{f.property?.title}</Name>],
            ["Period", f.period_start ? `${day(f.period_start)} – ${day(f.period_end)}` : "—"],
            [
              "Posted to the expense",
              f.expense ? (
                <Link key="e" to={`/control-center/records/expenses/${f.expense.id}`} className="hover:underline" dir="ltr">
                  {f.expense.ref}
                </Link>
              ) : (
                "—"
              ),
            ],
            ["Void reason", <Name key="v">{f.void_reason}</Name>],
            ["Notes", <Name key="no">{f.notes}</Name>],
          ]}
        />
      </Block>
      <Documents
        section="fee"
        recordId={f.id}
        files={f.files}
        canUpload={f.may.upload}
        canPreview={!!me.areas.costs?.preview}
        canDownload={views(me.areas.costs)}
      />
      <HistoryList items={f.history} />
      {dialog === "edit" && <FeeForm fee={f} onClose={() => setDialog(null)} />}
      <ReasonDialog
        open={dialog === "void"}
        onOpenChange={(o) => !o && setDialog(null)}
        title="Void the fee"
        submit="Void"
        busy={voidIt.isPending}
        onSubmit={(reason) => voidIt.mutate(reason)}
      />
    </div>
  );
}

// --- a provider's file ----------------------------------------------------------------------- //
export function ProviderFilePage({ me }: { me: CcMe }) {
  const { providerId = "" } = useParams();
  const data = useQuery({
    queryKey: ["cc", "records", "provider", providerId],
    queryFn: () => recordsApi.provider(providerId),
  });
  const [dialog, setDialog] = useState<"edit" | "rate" | null>(null);
  const p = data.data;
  if (!p) return <State q={data} />;
  const can = acts(me.areas.costs);
  return (
    <div className="space-y-6">
      <PageHero>
        <p className="text-sm opacity-80">
          <Link to="/control-center/records/fees" className="hover:underline">
            Service providers and fees
          </Link>
        </p>
        <h1 className="text-2xl font-bold">
          <Name>{p.name}</Name>
        </h1>
        <p className="text-sm opacity-90" dir="ltr">
          {p.ref}
        </p>
        {can && (
          <div className="flex flex-wrap gap-2 pt-2">
            <Button size="sm" variant="secondary" onClick={() => setDialog("edit")}>
              Edit
            </Button>
            <Button size="sm" variant="secondary" onClick={() => setDialog("rate")}>
              Add an agreed price
            </Button>
          </div>
        )}
      </PageHero>
      <Block title="Details">
        <Facts
          items={[
            ["Services", <Name key="s">{p.services}</Name>],
            ["Category", nm(p.category)],
            ["Account reference with the provider", <Name key="a">{p.account_ref}</Name>],
            ["Platform", nm(p.platform)],
            ["Contracting entity", nm(p.entity)],
            ["Contact", <Name key="c">{[p.contact_name, p.contact_email, p.contact_phone].filter(Boolean).join(" · ")}</Name>],
            [
              "Dashboard address",
              p.admin_url ? (
                <a key="u" href={p.admin_url} target="_blank" rel="noreferrer noopener" className="hover:underline" dir="ltr">
                  {p.admin_url}
                </a>
              ) : (
                "—"
              ),
            ],
            ["Revenue it serves", p.revenue_kinds.length ? p.revenue_kinds.map((k) => WORD[k] ?? k).join(" · ") : "—"],
            ["Active", p.active ? "Yes" : "No"],
            ["Notes", <Name key="n">{p.notes}</Name>],
          ]}
        />
      </Block>
      <Block title="Agreed prices">
        {p.rates.length === 0 ? (
          <p className="text-sm text-muted-foreground">No agreed price recorded.</p>
        ) : (
          <Table head={["Service", "Charged", "Price", "Percent", "From", "To", "Note"]}>
            {p.rates.map((r) => (
              <tr key={r.id} className={row}>
                <td className={cell}>
                  <Name>{r.service}</Name>
                </td>
                <td className={cell}>{w(r.basis)}</td>
                <td className={cell}>
                  <Amount v={r.price} currency={r.currency} />
                </td>
                <td className={cell} dir="ltr">
                  {r.percent ? `${r.percent}%` : "—"}
                </td>
                <td className={cell}>{day(r.effective_from)}</td>
                <td className={cell}>{day(r.effective_to)}</td>
                <td className={cell}>
                  <Name>{r.note}</Name>
                </td>
              </tr>
            ))}
          </Table>
        )}
      </Block>
      <Documents
        section="provider"
        recordId={p.id}
        files={p.files}
        canUpload={can}
        canPreview={!!me.areas.costs?.preview}
        canDownload={views(me.areas.costs)}
      />
      {dialog === "edit" && <ProviderForm provider={p} onClose={() => setDialog(null)} />}
      {dialog === "rate" && <RateForm provider={p} onClose={() => setDialog(null)} />}
    </div>
  );
}

function RateForm({ provider, onClose }: { provider: ProviderFile; onClose: () => void }) {
  const [f, setF] = useState<Record<string, string | undefined>>({
    basis: "transaction",
    currency: "USD",
    effective_from: new Date().toISOString().slice(0, 10),
  });
  const set = (k: string) => (v: string | undefined) => setF((p) => ({ ...p, [k]: v || undefined }));
  const save = useAct(() => recordsApi.addProviderRate(provider.id, f), onClose, "The price is saved.");
  return (
    <FormDialog open onOpenChange={(o) => !o && onClose()} title="Add an agreed price" busy={save.isPending} onSubmit={() => save.mutate(undefined)}>
      <Field id="r-service" label="Service" value={f.service} onChange={set("service")} className="w-full" required />
      <Choose id="r-basis" label="Charged" value={f.basis} onChange={set("basis")} options={codes(BASES)} className="w-full" />
      <Field id="r-cur" label="Currency" value={f.currency} onChange={(v) => set("currency")(v.toUpperCase())} className="w-full" />
      <Field id="r-price" label="Price" type="number" value={f.price} onChange={set("price")} className="w-full" />
      <Field id="r-pct" label="Percent of the operation" type="number" value={f.percent} onChange={set("percent")} className="w-full" />
      <Field id="r-from" label="From" type="date" value={f.effective_from} onChange={set("effective_from")} className="w-full" required />
      <Field id="r-to" label="To" type="date" value={f.effective_to} onChange={set("effective_to")} className="w-full" />
      <LongField id="r-note" label="Note" value={f.note} onChange={set("note")} />
    </FormDialog>
  );
}
