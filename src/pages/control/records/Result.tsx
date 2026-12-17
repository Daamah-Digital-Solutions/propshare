/** The operating result (LNK-2, LNK-3): revenue less expenses and provider fees for a period, on
 * an accrual or a cash basis, for all platforms or one, with what is still incomplete. And the
 * records setup: the lists, the settings and the exchange rates the records sections use. */
import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import type { CcMe } from "@/lib/controlApi";
import { recordsApi, type Incomplete, type ListEntry, type ListKind, type Query } from "@/lib/recordsApi";
import { day } from "../fileFormat";
import { Figure, State, Table } from "../fileParts";
import { PageHero } from "../PageHero";
import {
  acts,
  Amount,
  Block,
  Choose,
  codes,
  CsvButton,
  Field,
  FormDialog,
  Name,
  nm,
  Period,
  thisMonth,
  Usd,
  useAct,
  useListOptions,
  useSetup,
  w,
} from "./common";

const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

const INCOMPLETE: { key: keyof ReturnType<typeof emptyIncomplete>; label: string; path: string }[] = [
  { key: "expenses_waiting_approval", label: "Expenses not approved yet (not counted)", path: "expenses" },
  { key: "expenses_without_rate", label: "Expenses without an exchange rate (not counted)", path: "expenses" },
  { key: "fees_without_rate", label: "Fees without an exchange rate (not counted)", path: "fees" },
  { key: "fees_estimated", label: "Fees estimated, not invoiced yet (counted)", path: "fees" },
];
function emptyIncomplete() {
  return {
    expenses_waiting_approval: [] as Incomplete[],
    expenses_without_rate: [] as Incomplete[],
    fees_without_rate: [] as Incomplete[],
    fees_estimated: [] as Incomplete[],
  };
}

export function ResultPage({ me }: { me: CcMe }) {
  const [q, setQ] = useState<Query>({ ...thisMonth(), basis: "accrual" });
  const set = (k: string, v: string | undefined) => setQ((p) => ({ ...p, [k]: v }));
  const platforms = useListOptions("platform");
  const data = useQuery({ queryKey: ["cc", "records", "result", q], queryFn: () => recordsApi.result(q) });
  const r = data.data;
  return (
    <div className="space-y-6">
      <PageHero>
        <h1 className="text-2xl font-bold">Operating result</h1>
        <p className="text-sm opacity-90">
          The platform's revenue less its expenses and service providers' fees, in USD, with the
          records that are not counted yet.
        </p>
      </PageHero>
      <div className="flex flex-wrap items-end gap-3">
        <Period q={q} set={set} />
        <Choose id="res-basis" label="Basis" value={q.basis} onChange={(v) => set("basis", v ?? "accrual")} options={codes(["accrual", "cash"])} />
        <Choose id="res-plat" label="Platform" value={q.platform} onChange={(v) => set("platform", v)} options={platforms} all />
        {me.areas.costs?.export && <CsvButton path="/result.csv" q={q} name="operating-result.csv" />}
      </div>
      <State q={data} />
      {r && (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Figure label="Revenue" value={r.revenue_included ? <Usd v={r.revenue.usd} /> : "Not counted"} />
            <Figure label="Expenses" value={<Usd v={r.expenses.usd} />} />
            <Figure label="Provider fees" value={<Usd v={r.fees.usd} />} />
            <Figure label="Operating result" value={<Usd v={r.result_usd} />} />
          </div>
          {!r.revenue_included && (
            <p className="text-sm text-muted-foreground">
              The revenue recorded here is PropShare's; for another platform only its costs are shown.
            </p>
          )}
          <p className="text-xs text-muted-foreground">{r.definition}</p>
          <div className="grid gap-4 lg:grid-cols-3">
            <Block title="Revenue by kind">
              {r.revenue.by_kind.length === 0 ? (
                <p className="text-sm text-muted-foreground">Nothing in the period.</p>
              ) : (
                <Table head={["Kind", "USD"]}>
                  {r.revenue.by_kind.map((k) => (
                    <tr key={k.kind} className={row}>
                      <td className={cell}>{w(k.kind)}</td>
                      <td className={cell}>
                        <Usd v={k.usd} />
                      </td>
                    </tr>
                  ))}
                </Table>
              )}
              {Number(r.promotions_usd) !== 0 && (
                <p className="text-xs text-muted-foreground">
                  <span>Promotions given (shown apart, not taken off):</span> <Usd v={r.promotions_usd} />
                </p>
              )}
            </Block>
            <Block title="Expenses by category">
              {r.expenses.by_category.length === 0 ? (
                <p className="text-sm text-muted-foreground">Nothing in the period.</p>
              ) : (
                <Table head={["Category", "Records", "USD"]}>
                  {r.expenses.by_category.map((c, i) => (
                    <tr key={i} className={row}>
                      <td className={cell}>{nm({ name: c.category.name, name_ar: c.category.name_ar })}</td>
                      <td className={cell}>{c.records}</td>
                      <td className={cell}>
                        <Usd v={c.usd} />
                      </td>
                    </tr>
                  ))}
                </Table>
              )}
            </Block>
            <Block title="Fees by provider">
              {r.fees.by_provider.length === 0 ? (
                <p className="text-sm text-muted-foreground">Nothing in the period.</p>
              ) : (
                <Table head={["Provider", "Records", "USD"]}>
                  {r.fees.by_provider.map((p) => (
                    <tr key={p.provider} className={row}>
                      <td className={cell}>
                        <Name>{p.provider}</Name>
                      </td>
                      <td className={cell}>{p.records}</td>
                      <td className={cell}>
                        <Usd v={p.usd} />
                      </td>
                    </tr>
                  ))}
                </Table>
              )}
            </Block>
          </div>
          <Block title="Not complete yet">
            {INCOMPLETE.every((s) => r.incomplete[s.key].length === 0) ? (
              <p className="text-sm text-muted-foreground">Every record in the period is counted.</p>
            ) : (
              <div className="grid gap-4 sm:grid-cols-2">
                {INCOMPLETE.filter((s) => r.incomplete[s.key].length > 0).map((s) => (
                  <div key={s.key}>
                    <h3 className="text-sm font-medium">{s.label}</h3>
                    <ul className="text-sm space-y-0.5 pt-1">
                      {r.incomplete[s.key].map((x) => (
                        <li key={x.id}>
                          <Link to={`/control-center/records/${s.path}/${x.id}`} className="hover:underline" dir="ltr">
                            {x.ref}
                          </Link>{" "}
                          · <Amount v={x.total} currency={x.currency} />
                          {x.status && <span className="text-muted-foreground"> · {w(x.status)}</span>}
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
              </div>
            )}
          </Block>
        </>
      )}
    </div>
  );
}

// --- records setup --------------------------------------------------------------------------- //
const KIND_WORD: Record<ListKind, string> = {
  platform: "Platforms",
  entity: "Entities",
  department: "Departments",
  expense_category: "Expense categories",
  service_category: "Service categories",
  asset_category: "Asset categories",
  payment_method: "Payment methods",
};

export function RecordsSetupPage({ me }: { me: CcMe }) {
  const setup = useSetup();
  const rates = useQuery({ queryKey: ["cc", "records", "fx"], queryFn: recordsApi.rates });
  const [entry, setEntry] = useState<{ kind: ListKind; e?: ListEntry } | null>(null);
  const [rate, setRate] = useState(false);
  const can = acts(me.areas.costs) || acts(me.areas.tech) || acts(me.areas.rights);
  const s = setup.data;
  const [days, setDays] = useState<string | undefined>(undefined);
  const saveSettings = useAct(
    (body: Record<string, unknown>) => recordsApi.updateSettings(body),
    () => setDays(undefined),
    "The setting is saved.",
  );
  if (!s) return <State q={setup} />;
  return (
    <div className="space-y-6">
      <PageHero>
        <h1 className="text-2xl font-bold">Records setup</h1>
        <p className="text-sm opacity-90">
          The lists the records sections choose from, their settings, and the exchange rates to USD.
        </p>
      </PageHero>
      <Block title="Settings">
        <div className="space-y-3">
          <label className="flex items-center gap-2 text-sm">
            <Checkbox
              checked={s.settings.separate_entry_approval}
              disabled={!can || saveSettings.isPending}
              onCheckedChange={(c) => saveSettings.mutate({ separate_entry_approval: !!c })}
            />
            The person who enters or sends an expense does not approve it
          </label>
          <div className="flex flex-wrap items-end gap-2">
            <Field
              id="set-days"
              label="Renewal alerts, days before"
              value={days ?? s.settings.alert_days.join(", ")}
              onChange={setDays}
              className="w-44"
            />
            {can && days !== undefined && (
              <Button
                size="sm"
                disabled={saveSettings.isPending}
                onClick={() =>
                  saveSettings.mutate({
                    alert_days: days
                      .split(/[,\s،]+/)
                      .filter(Boolean)
                      .map(Number),
                  })
                }
              >
                Save
              </Button>
            )}
          </div>
        </div>
      </Block>
      <div className="grid gap-4 lg:grid-cols-2">
        {(Object.keys(KIND_WORD) as ListKind[]).map((kind) => (
          <Block
            key={kind}
            title={KIND_WORD[kind]}
            actions={
              can && (
                <Button size="sm" variant="outline" onClick={() => setEntry({ kind })}>
                  <Plus className="h-4 w-4 me-1" aria-hidden="true" />
                  Add
                </Button>
              )
            }
          >
            <ul className="divide-y text-sm">
              {(s.lists[kind] ?? []).map((e) => (
                <li key={e.id} className="flex items-center justify-between gap-2 py-1.5">
                  <span className={e.active ? "" : "text-muted-foreground line-through"}>
                    <Name>{e.name}</Name>
                    {e.name_ar && (
                      <span className="text-muted-foreground">
                        {" "}
                        · <bdi translate="no">{e.name_ar}</bdi>
                      </span>
                    )}
                  </span>
                  {can && (
                    <Button size="sm" variant="ghost" onClick={() => setEntry({ kind, e })}>
                      Edit
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          </Block>
        ))}
      </div>
      <Block
        title="Exchange rates to USD"
        actions={
          can && (
            <Button size="sm" variant="outline" onClick={() => setRate(true)}>
              <Plus className="h-4 w-4 me-1" aria-hidden="true" />
              Add a rate
            </Button>
          )
        }
      >
        <p className="text-xs text-muted-foreground">
          A record in another currency takes the latest rate on or before its date, unless a rate is given on the record itself.
        </p>
        <State q={rates} empty={rates.data?.length === 0} />
        {rates.data && rates.data.length > 0 && (
          <Table head={["Currency", "Rate to USD", "Date", "Source"]}>
            {rates.data.map((x) => (
              <tr key={x.id} className={row}>
                <td className={cell} dir="ltr">
                  {x.currency}
                </td>
                <td className={cell} dir="ltr">
                  {x.rate_to_usd}
                </td>
                <td className={cell}>{day(x.rate_date)}</td>
                <td className={cell}>
                  <Name>{x.source}</Name>
                </td>
              </tr>
            ))}
          </Table>
        )}
      </Block>
      {entry && <EntryForm kind={entry.kind} entry={entry.e} onClose={() => setEntry(null)} />}
      {rate && <RateForm onClose={() => setRate(false)} />}
    </div>
  );
}

function EntryForm({ kind, entry, onClose }: { kind: ListKind; entry?: ListEntry; onClose: () => void }) {
  const [name, setName] = useState(entry?.name ?? "");
  const [nameAr, setNameAr] = useState(entry?.name_ar ?? "");
  const [active, setActive] = useState(entry?.active ?? true);
  const save = useAct(
    () =>
      entry
        ? recordsApi.updateListEntry(entry.id, { name, name_ar: nameAr, active })
        : recordsApi.addListEntry({ kind, name, name_ar: nameAr }),
    onClose,
    "Saved.",
  );
  return (
    <FormDialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={entry ? "Edit the entry" : `Add to ${KIND_WORD[kind]}`}
      busy={save.isPending || !name.trim()}
      onSubmit={() => save.mutate(undefined)}
    >
      <Field id="le-name" label="Name in English" value={name} onChange={setName} className="w-full" required />
      <Field id="le-name-ar" label="Name in Arabic" value={nameAr} onChange={setNameAr} className="w-full" />
      {entry && (
        <div className="flex items-center gap-2">
          <Checkbox id="le-active" checked={active} onCheckedChange={(c) => setActive(!!c)} />
          <Label htmlFor="le-active">In use</Label>
        </div>
      )}
    </FormDialog>
  );
}

function RateForm({ onClose }: { onClose: () => void }) {
  const [f, setF] = useState<Record<string, string | undefined>>({ rate_date: new Date().toISOString().slice(0, 10) });
  const set = (k: string) => (v: string | undefined) => setF((p) => ({ ...p, [k]: v || undefined }));
  const save = useAct(() => recordsApi.addRate(f), onClose, "The rate is saved.");
  return (
    <FormDialog open onOpenChange={(o) => !o && onClose()} title="Add a rate" busy={save.isPending} onSubmit={() => save.mutate(undefined)}>
      <Field id="fx-cur" label="Currency" value={f.currency} onChange={(v) => set("currency")(v.toUpperCase())} className="w-full" placeholder="EUR" required />
      <Field id="fx-rate" label="1 unit in USD" type="number" value={f.rate_to_usd} onChange={set("rate_to_usd")} className="w-full" required />
      <Field id="fx-date" label="Date" type="date" value={f.rate_date} onChange={set("rate_date")} className="w-full" required />
      <Field id="fx-src" label="Source" value={f.source} onChange={set("source")} className="w-full" placeholder="Central bank, bank statement …" />
    </FormDialog>
  );
}
