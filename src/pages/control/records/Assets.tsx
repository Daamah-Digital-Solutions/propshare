/** Technical assets, subscriptions and renewals (AST-1 … AST-8): the register, what is due for
 * renewal, the yearly commitments, and an asset's file with its renewals, access records (shown
 * only on request, and audited), linked rights, documents and history. */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { KeyRound, Plus } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { CcMe } from "@/lib/controlApi";
import { recordsApi, type AssetFile, type Query, type Renewal } from "@/lib/recordsApi";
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
  Documents,
  Facts,
  Field,
  FormDialog,
  HistoryList,
  LongField,
  Name,
  nm,
  StateBadge,
  Usd,
  useAct,
  useListOptions,
  usePeopleOptions,
  views,
  w,
} from "./common";

const CRITICALITY = ["critical", "high", "medium", "low"];
const CYCLES = ["monthly", "quarterly", "yearly", "one_time", "usage", "free"];
const STATUSES = ["active", "suspended", "cancelled"];
const SHOWN = ["active", "due", "overdue", "suspended", "cancelled"];
const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

export function AssetsPage({ me }: { me: CcMe }) {
  return (
    <div className="space-y-6">
      <PageHero>
        <h1 className="text-2xl font-bold">Technical assets and subscriptions</h1>
        <p className="text-sm opacity-90">
          Domains, servers, hosting, email, software and services: who runs each, what it costs,
          when it renews, and where its access and backups are kept.
        </p>
      </PageHero>
      <Tabs defaultValue="list">
        <TabsList>
          <TabsTrigger value="list">The register</TabsTrigger>
          <TabsTrigger value="renewals">Renewals</TabsTrigger>
          <TabsTrigger value="commitments">Commitments</TabsTrigger>
        </TabsList>
        <TabsContent value="list" className="pt-4">
          <Register me={me} />
        </TabsContent>
        <TabsContent value="renewals" className="pt-4">
          <Renewals me={me} />
        </TabsContent>
        <TabsContent value="commitments" className="pt-4">
          <CommitmentsView />
        </TabsContent>
      </Tabs>
    </div>
  );
}

function Register({ me }: { me: CcMe }) {
  const [q, setQ] = useState<Query>({});
  const set = (k: string, v: string | undefined) => setQ((p) => ({ ...p, [k]: v }));
  const [adding, setAdding] = useState(false);
  const categories = useListOptions("asset_category");
  const data = useQuery({ queryKey: ["cc", "records", "assets", q], queryFn: () => recordsApi.assets(q) });
  const prefill = useAct(recordsApi.prefill, (r) =>
    toast.success(r.added ? `${r.added} assets added to fill in.` : "The usual assets are already in the register."),
  );
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <Choose id="a-cat" label="Category" value={q.category} onChange={(v) => set("category", v)} options={categories} all />
        <Choose id="a-crit" label="Criticality" value={q.criticality} onChange={(v) => set("criticality", v)} options={codes(CRITICALITY)} all />
        <Choose id="a-shown" label="State" value={q.shown} onChange={(v) => set("shown", v)} options={codes(SHOWN)} all />
        <Choose id="a-cycle" label="Billing" value={q.cycle} onChange={(v) => set("cycle", v)} options={codes(CYCLES)} all />
        <Field id="a-q" label="Search" value={q.q} onChange={(v) => set("q", v || undefined)} placeholder="Name, reference, subscription number" className="w-56" />
      </div>
      <div className="flex flex-wrap gap-2">
        {acts(me.areas.tech) && (
          <>
            <Button size="sm" onClick={() => setAdding(true)}>
              <Plus className="h-4 w-4 me-1" aria-hidden="true" />
              New asset
            </Button>
            <Button size="sm" variant="outline" disabled={prefill.isPending} onClick={() => prefill.mutate(undefined)}>
              Add the usual assets to fill in
            </Button>
          </>
        )}
        {me.areas.tech?.export && <CsvButton path="/assets/export.csv" q={q} name="technical-assets.csv" />}
      </div>
      <State q={data} empty={data.data?.rows.length === 0} />
      {data.data && data.data.rows.length > 0 && (
        <Table head={["Reference", "Name", "Category", "Criticality", "Provider", "Ends / renews", "Cost", "Owner", "State"]}>
          {data.data.rows.map((a) => (
            <tr key={a.id} className={row}>
              <td className={cell}>
                <Link to={`/control-center/records/assets/${a.id}`} className="font-medium hover:underline" dir="ltr">
                  {a.ref}
                </Link>
              </td>
              <td className={cell}>
                <Name>{a.name}</Name>
              </td>
              <td className={cell}>{nm(a.category)}</td>
              <td className={cell}>
                <StateBadge code={a.criticality} />
              </td>
              <td className={cell}>
                <Name>{a.provider?.name}</Name>
              </td>
              <td className={`${cell} whitespace-nowrap`}>
                {day(a.next_renewal?.due_date ?? a.renewal_date ?? a.end_date)}
                {a.days_left !== null && (
                  <div className="text-xs text-muted-foreground">{a.days_left < 0 ? `${-a.days_left} days late` : `in ${a.days_left} days`}</div>
                )}
              </td>
              <td className={cell}>
                <Amount v={a.cost} currency={a.currency} /> <span className="text-xs text-muted-foreground">{w(a.billing_cycle)}</span>
              </td>
              <td className={cell}>
                <Name>{a.owner?.email}</Name>
              </td>
              <td className={cell}>
                <StateBadge code={a.shown_status} />
              </td>
            </tr>
          ))}
        </Table>
      )}
      {adding && <AssetForm onClose={() => setAdding(false)} />}
    </div>
  );
}

function AssetForm({ onClose, asset }: { onClose: () => void; asset?: AssetFile }) {
  const categories = useListOptions("asset_category");
  const platforms = useListOptions("platform");
  const entities = useListOptions("entity");
  const people = usePeopleOptions();
  const providers = useQuery({ queryKey: ["cc", "records", "providers"], queryFn: recordsApi.providers });
  const keys = [
    "name",
    "description",
    "administrators",
    "provider_contact",
    "admin_url",
    "subscription_no",
    "start_date",
    "end_date",
    "renewal_date",
    "billing_cycle",
    "currency",
    "cost",
    "secret_vault",
    "secret_holders",
    "backup_owner",
    "backup_location",
    "backup_frequency",
    "last_restore_test",
    "last_restore_result",
    "notes",
    "criticality",
    "status",
  ] as const;
  const [f, setF] = useState<Record<string, string | undefined>>(() => {
    if (!asset) return { billing_cycle: "yearly", currency: "USD", criticality: "medium" };
    const out: Record<string, string | undefined> = {};
    for (const k of keys) {
      const v = asset[k as keyof AssetFile];
      out[k] = v === null || v === undefined ? undefined : String(v);
    }
    out.category_id = asset.category?.id;
    out.provider_id = asset.provider?.id;
    out.entity_id = asset.entity?.id;
    out.owner_id = asset.owner?.id;
    out.alert_days = asset.alert_days?.join(", ");
    return out;
  });
  const [plats, setPlats] = useState<string[]>(asset?.platforms.map((p) => p.id) ?? []);
  const [autoRenew, setAutoRenew] = useState(asset?.auto_renew ?? false);
  const set = (k: string) => (v: string | undefined) => setF((p) => ({ ...p, [k]: v || undefined }));
  const statusChanged = asset && f.status !== asset.status;
  const body = () => ({
    ...f,
    platform_ids: plats,
    auto_renew: autoRenew,
    alert_days: f.alert_days
      ? f.alert_days
          .split(/[,\s،]+/)
          .filter(Boolean)
          .map(Number)
      : null,
  });
  const save = useAct(
    () => (asset ? recordsApi.updateAsset(asset.id, body()) : recordsApi.addAsset(body())),
    onClose,
    "The asset is saved.",
  );
  return (
    <FormDialog
      open
      wide
      onOpenChange={(o) => !o && onClose()}
      title={asset ? `Edit ${asset.ref}` : "New asset"}
      busy={save.isPending || (statusChanged && !f.reason?.trim())}
      onSubmit={() => save.mutate(undefined)}
    >
      <Field id="as-name" label="Name" value={f.name} onChange={set("name")} className="w-full" required />
      <Choose id="as-cat" label="Category" value={f.category_id} onChange={set("category_id")} options={categories} none className="w-full" />
      <Choose
        id="as-prov"
        label="Provider"
        value={f.provider_id}
        onChange={set("provider_id")}
        options={(providers.data ?? []).map((p) => ({ value: p.id, label: p.name }))}
        none
        className="w-full"
      />
      <Choose id="as-crit" label="Criticality" value={f.criticality} onChange={set("criticality")} options={codes(CRITICALITY)} className="w-full" />
      <Choose id="as-ent" label="Contracting entity" value={f.entity_id} onChange={set("entity_id")} options={entities} none className="w-full" />
      <Choose id="as-owner" label="Responsible" value={f.owner_id} onChange={set("owner_id")} options={people} none className="w-full" />
      <div className="sm:col-span-2 space-y-1">
        <span className="text-sm font-medium">Platforms it serves</span>
        <div className="flex flex-wrap gap-4">
          {platforms.map((p) => (
            <label key={p.value} className="flex items-center gap-2 text-sm">
              <Checkbox checked={plats.includes(p.value)} onCheckedChange={(c) => setPlats((all) => (c ? [...all, p.value] : all.filter((x) => x !== p.value)))} />
              {p.label}
            </label>
          ))}
        </div>
      </div>
      <Field id="as-sub" label="Subscription or account number" value={f.subscription_no} onChange={set("subscription_no")} className="w-full" />
      <Field id="as-url" label="Control panel address" value={f.admin_url} onChange={set("admin_url")} className="w-full" placeholder="https://" />
      <Field id="as-admins" label="Administrators" value={f.administrators} onChange={set("administrators")} className="w-full" />
      <Field id="as-contact" label="Provider contact" value={f.provider_contact} onChange={set("provider_contact")} className="w-full" />
      <Field id="as-start" label="Start date" type="date" value={f.start_date} onChange={set("start_date")} className="w-full" />
      <Field id="as-end" label="End date" type="date" value={f.end_date} onChange={set("end_date")} className="w-full" />
      <Field id="as-renew" label="Renewal date" type="date" value={f.renewal_date} onChange={set("renewal_date")} className="w-full" />
      <Choose id="as-cycle" label="Billing" value={f.billing_cycle} onChange={set("billing_cycle")} options={codes(CYCLES)} className="w-full" />
      <Field id="as-cur" label="Currency" value={f.currency} onChange={(v) => set("currency")(v.toUpperCase())} className="w-full" />
      <Field id="as-cost" label="Cost per period" type="number" value={f.cost} onChange={set("cost")} className="w-full" />
      <div className="flex items-center gap-2">
        <Checkbox id="as-auto" checked={autoRenew} onCheckedChange={(c) => setAutoRenew(!!c)} />
        <Label htmlFor="as-auto">Renews automatically</Label>
      </div>
      <Field id="as-alerts" label="Alert days before (e.g. 30, 15, 7)" value={f.alert_days} onChange={set("alert_days")} className="w-full" />
      <Field id="as-vault" label="Where the access is kept (vault)" value={f.secret_vault} onChange={set("secret_vault")} className="w-full" />
      <Field id="as-holders" label="Who holds the access" value={f.secret_holders} onChange={set("secret_holders")} className="w-full" />
      <Field id="as-secret" label="Access reference (never a password)" value={f.secret_ref} onChange={set("secret_ref")} className="w-full" placeholder={asset?.secret_ref_set ? "Kept; type to replace" : ""} />
      <Field id="as-bowner" label="Backup owner" value={f.backup_owner} onChange={set("backup_owner")} className="w-full" />
      <Field id="as-bloc" label="Backup location" value={f.backup_location} onChange={set("backup_location")} className="w-full" />
      <Field id="as-bfreq" label="Backup frequency" value={f.backup_frequency} onChange={set("backup_frequency")} className="w-full" />
      <Field id="as-rtest" label="Last restore test" type="date" value={f.last_restore_test} onChange={set("last_restore_test")} className="w-full" />
      <Field id="as-rres" label="Restore test result" value={f.last_restore_result} onChange={set("last_restore_result")} className="w-full" />
      {asset && <Choose id="as-status" label="Status" value={f.status} onChange={set("status")} options={codes(STATUSES)} className="w-full" />}
      {statusChanged && <Field id="as-reason" label="Reason for the change of status" value={f.reason} onChange={set("reason")} className="w-full" required />}
      <LongField id="as-desc" label="Description" value={f.description} onChange={set("description")} />
      <LongField id="as-notes" label="Notes" value={f.notes} onChange={set("notes")} />
    </FormDialog>
  );
}

function Renewals({ me }: { me: CcMe }) {
  const [days, setDays] = useState("90");
  const data = useQuery({
    queryKey: ["cc", "records", "renewals", days],
    queryFn: () => recordsApi.renewals({ days }),
  });
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <Choose
          id="rn-days"
          label="Due within"
          value={days}
          onChange={(v) => setDays(v ?? "90")}
          options={["30", "60", "90", "180", "365"].map((d) => ({ value: d, label: `${d} days` }))}
        />
        {me.areas.tech?.export && <CsvButton path="/assets/renewals.csv" q={{ days }} name="renewals.csv" />}
      </div>
      {data.data && data.data.overdue > 0 && <p className="text-sm text-red-700">{`${data.data.overdue} overdue.`}</p>}
      <State q={data} empty={data.data?.rows.length === 0} />
      {data.data && data.data.rows.length > 0 && (
        <Table head={["Renewal", "Asset", "Criticality", "Due", "Amount", "Assigned to", "Renews automatically"]}>
          {data.data.rows.map((r) => (
            <tr key={r.id} className={row}>
              <td className={cell} dir="ltr">
                {r.ref}
              </td>
              <td className={cell}>
                <Link to={`/control-center/records/assets/${r.asset.id}`} className="hover:underline">
                  <Name>{r.asset.name}</Name>
                </Link>
              </td>
              <td className={cell}>
                <StateBadge code={r.asset.criticality} />
              </td>
              <td className={`${cell} whitespace-nowrap`}>
                {day(r.due_date)}
                <div className={`text-xs ${r.overdue ? "text-red-700" : "text-muted-foreground"}`}>
                  {r.overdue ? `${-r.days_left} days late` : `in ${r.days_left} days`}
                </div>
              </td>
              <td className={cell}>
                <Amount v={r.amount} currency={r.currency} />
              </td>
              <td className={cell}>
                <Name>{r.assignee?.email}</Name>
              </td>
              <td className={cell}>{r.asset.auto_renew ? "Yes" : "No"}</td>
            </tr>
          ))}
        </Table>
      )}
    </div>
  );
}

function CommitmentsView() {
  const data = useQuery({ queryKey: ["cc", "records", "commitments"], queryFn: recordsApi.commitments });
  const c = data.data;
  if (!c) return <State q={data} />;
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <Figure label="Per month (USD)" value={<Usd v={c.monthly_usd} />} />
        <Figure label="Per year (USD)" value={<Usd v={c.yearly_usd} />} />
      </div>
      <p className="text-xs text-muted-foreground">
        Active monthly, quarterly and yearly assets, at the kept exchange rate.
      </p>
      {c.by_category.length > 0 && (
        <Table head={["Category", "Assets", "Per month", "Per year"]}>
          {c.by_category.map((g, i) => (
            <tr key={g.category?.id ?? i} className={row}>
              <td className={cell}>{g.category ? nm(g.category) : "Not set"}</td>
              <td className={cell}>{g.assets}</td>
              <td className={cell}>
                <Usd v={g.monthly_usd} />
              </td>
              <td className={cell}>
                <Usd v={g.yearly_usd} />
              </td>
            </tr>
          ))}
        </Table>
      )}
      {c.without_rate.length > 0 && (
        <p className="text-sm text-amber-700">
          <span>Not counted, no exchange rate yet:</span> <span dir="ltr">{c.without_rate.join(", ")}</span>
        </p>
      )}
      {c.not_periodic.length > 0 && (
        <Block title="Not periodic (one time, by usage or free)">
          <ul className="text-sm space-y-1">
            {c.not_periodic.map((a) => (
              <li key={a.ref}>
                <span dir="ltr">{a.ref}</span> · <Name>{a.name}</Name> · {w(a.billing_cycle)} · <Amount v={a.cost} currency={a.currency} />
              </li>
            ))}
          </ul>
        </Block>
      )}
    </div>
  );
}

// --- an asset's file ------------------------------------------------------------------------- //
export function AssetFilePage({ me }: { me: CcMe }) {
  const { assetId = "" } = useParams();
  const data = useQuery({ queryKey: ["cc", "records", "asset", assetId], queryFn: () => recordsApi.asset(assetId) });
  const [editing, setEditing] = useState(false);
  const [secret, setSecret] = useState<{ secret_vault: string | null; secret_ref: string | null; secret_holders: string | null } | null>(null);
  const reveal = useAct(() => recordsApi.revealSecret(assetId), setSecret);
  const [renewal, setRenewal] = useState<{ r: Renewal; step: "done" | "cancel" | "edit" } | null>(null);
  const a = data.data;
  if (!a) return <State q={data} />;
  return (
    <div className="space-y-6">
      <PageHero>
        <p className="text-sm opacity-80">
          <Link to="/control-center/records/assets" className="hover:underline">
            Technical assets and subscriptions
          </Link>
        </p>
        <h1 className="text-2xl font-bold">
          <Name>{a.name}</Name>
        </h1>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span dir="ltr">{a.ref}</span>
          <StateBadge code={a.shown_status} />
          <StateBadge code={a.criticality} />
        </div>
        {a.may.edit && (
          <div className="pt-2">
            <Button size="sm" variant="secondary" onClick={() => setEditing(true)}>
              Edit
            </Button>
          </div>
        )}
      </PageHero>
      <Block title="Details">
        <Facts
          items={[
            ["Category", nm(a.category)],
            ["Provider", a.provider ? <Link key="p" to={`/control-center/records/providers/${a.provider.id}`} className="hover:underline"><Name>{a.provider.name}</Name></Link> : "—"],
            ["Platforms", a.platforms.length ? a.platforms.map(nm).join(" · ") : "—"],
            ["Contracting entity", nm(a.entity)],
            ["Responsible", <Name key="o">{a.owner?.email}</Name>],
            ["Administrators", <Name key="ad">{a.administrators}</Name>],
            ["Provider contact", <Name key="pc">{a.provider_contact}</Name>],
            [
              "Control panel",
              a.admin_url ? (
                <a key="u" href={a.admin_url} target="_blank" rel="noreferrer noopener" className="hover:underline" dir="ltr">
                  {a.admin_url}
                </a>
              ) : (
                "—"
              ),
            ],
            ["Subscription or account number", <Name key="s">{a.subscription_no}</Name>],
            ["Start date", day(a.start_date)],
            ["End date", day(a.end_date)],
            ["Renewal date", day(a.renewal_date)],
            ["Cost", <span key="c"><Amount v={a.cost} currency={a.currency} /> · {w(a.billing_cycle)}</span>],
            ["Renews automatically", a.auto_renew ? "Yes" : "No"],
            ["Alert days before", <span key="al" dir="ltr">{a.alert_days_used.join(", ")}</span>],
            ["Description", <Name key="d">{a.description}</Name>],
            ["Notes", <Name key="n">{a.notes}</Name>],
          ]}
        />
      </Block>
      <Block
        title="Access and backups"
        actions={
          a.may_reveal &&
          a.secret_ref_set &&
          !secret && (
            <Button size="sm" variant="outline" disabled={reveal.isPending} onClick={() => reveal.mutate(undefined)}>
              <KeyRound className="h-4 w-4 me-1" aria-hidden="true" />
              Show the access reference
            </Button>
          )
        }
      >
        <Facts
          items={[
            ["Where the access is kept", <Name key="v">{a.secret_vault}</Name>],
            ["Who holds the access", <Name key="h">{a.secret_holders}</Name>],
            [
              "Access reference",
              secret ? (
                <code key="r" dir="ltr" translate="no" className="break-all">
                  {secret.secret_ref ?? "—"}
                </code>
              ) : a.secret_ref_set ? (
                "Kept, shown on request"
              ) : (
                "—"
              ),
            ],
            ["Backup owner", <Name key="bo">{a.backup_owner}</Name>],
            ["Backup location", <Name key="bl">{a.backup_location}</Name>],
            ["Backup frequency", <Name key="bf">{a.backup_frequency}</Name>],
            ["Last restore test", day(a.last_restore_test)],
            ["Restore test result", <Name key="rr">{a.last_restore_result}</Name>],
          ]}
        />
        <p className="text-xs text-muted-foreground">Passwords are never kept here; only where they are kept. Showing the reference is recorded in the audit log.</p>
      </Block>
      <Block title="Renewals">
        {a.renewals.length === 0 ? (
          <p className="text-sm text-muted-foreground">No renewal: set an end or renewal date.</p>
        ) : (
          <Table head={["Renewal", "Due", "Amount", "Assigned to", "State", "Expense", ""]}>
            {a.renewals.map((r) => (
              <tr key={r.id} className={row}>
                <td className={cell} dir="ltr">
                  {r.ref}
                </td>
                <td className={cell}>{day(r.due_date)}</td>
                <td className={cell}>
                  <Amount v={r.amount} currency={r.currency} />
                </td>
                <td className={cell}>
                  <Name>{r.assignee?.email}</Name>
                </td>
                <td className={cell}>
                  <StateBadge code={r.status} />
                  {r.status === "done" && r.new_end_date && <div className="text-xs text-muted-foreground"><span>New end date</span> {day(r.new_end_date)}</div>}
                  {r.cancel_reason && <div className="text-xs text-muted-foreground"><Name>{r.cancel_reason}</Name></div>}
                </td>
                <td className={cell}>
                  {r.expense ? (
                    <Link to={`/control-center/records/expenses/${r.expense.id}`} className="hover:underline" dir="ltr">
                      {r.expense.ref}
                    </Link>
                  ) : (
                    "—"
                  )}
                </td>
                <td className={cell}>
                  {a.may.edit && r.status === "upcoming" && (
                    <div className="flex flex-wrap gap-1">
                      <Button size="sm" variant="outline" onClick={() => setRenewal({ r, step: "done" })}>
                        Renewed
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setRenewal({ r, step: "edit" })}>
                        Edit
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setRenewal({ r, step: "cancel" })}>
                        Not renewing
                      </Button>
                    </div>
                  )}
                </td>
              </tr>
            ))}
          </Table>
        )}
      </Block>
      {a.rights !== null && (
        <Block title="Rights over this asset">
          {a.rights.length === 0 ? (
            <p className="text-sm text-muted-foreground">No right recorded for this asset.</p>
          ) : (
            <ul className="text-sm space-y-1">
              {a.rights.map((r) => (
                <li key={r.id} className="flex flex-wrap items-center gap-2">
                  <Link to={`/control-center/records/rights/${r.id}`} className="hover:underline" dir="ltr">
                    {r.ref}
                  </Link>
                  <Name>{r.title}</Name> · {w(r.right_type)} <StateBadge code={r.status} />
                </li>
              ))}
            </ul>
          )}
        </Block>
      )}
      <Documents
        section="asset"
        recordId={a.id}
        files={a.files}
        canUpload={a.may.edit}
        canPreview={!!me.areas.tech?.preview}
        canDownload={views(me.areas.tech)}
      />
      <HistoryList items={a.history} />
      {editing && <AssetForm asset={a} onClose={() => setEditing(false)} />}
      {renewal?.step === "done" && <RenewalDone asset={a} renewal={renewal.r} onClose={() => setRenewal(null)} />}
      {renewal?.step === "edit" && <RenewalEdit renewal={renewal.r} onClose={() => setRenewal(null)} />}
      {renewal?.step === "cancel" && <RenewalCancel renewal={renewal.r} onClose={() => setRenewal(null)} />}
    </div>
  );
}

function RenewalDone({ asset, renewal, onClose }: { asset: AssetFile; renewal: Renewal; onClose: () => void }) {
  const [f, setF] = useState<Record<string, string | undefined>>({ amount: renewal.amount });
  const [expense, setExpense] = useState(asset.may.record_expense);
  const set = (k: string) => (v: string | undefined) => setF((p) => ({ ...p, [k]: v || undefined }));
  const done = useAct(
    () => recordsApi.renewalDone(renewal.id, { ...f, record_expense: expense }),
    onClose,
    "The renewal is recorded.",
  );
  return (
    <FormDialog open onOpenChange={(o) => !o && onClose()} title={`Renewal ${renewal.ref} done`} busy={done.isPending || !f.new_end_date} onSubmit={() => done.mutate(undefined)}>
      <Field id="rd-end" label="New end date" type="date" value={f.new_end_date} onChange={set("new_end_date")} className="w-full" required />
      <Field id="rd-next" label="Next renewal date (if not the end date)" type="date" value={f.next_renewal_date} onChange={set("next_renewal_date")} className="w-full" />
      <Field id="rd-amount" label={`Amount paid (${renewal.currency})`} type="number" value={f.amount} onChange={set("amount")} className="w-full" />
      {asset.may.record_expense && (
        <div className="flex items-center gap-2 sm:col-span-2">
          <Checkbox id="rd-exp" checked={expense} onCheckedChange={(c) => setExpense(!!c)} />
          <Label htmlFor="rd-exp">Record the cost as a draft expense</Label>
        </div>
      )}
      <LongField id="rd-note" label="Note" value={f.note} onChange={set("note")} />
    </FormDialog>
  );
}

function RenewalEdit({ renewal, onClose }: { renewal: Renewal; onClose: () => void }) {
  const people = usePeopleOptions();
  const [f, setF] = useState<Record<string, string | undefined>>({
    due_date: renewal.due_date,
    amount: renewal.amount,
    assignee_id: renewal.assignee?.id,
    note: renewal.note ?? undefined,
  });
  const set = (k: string) => (v: string | undefined) => setF((p) => ({ ...p, [k]: v || undefined }));
  const save = useAct(() => recordsApi.updateRenewal(renewal.id, f), onClose, "The renewal is saved.");
  return (
    <FormDialog open onOpenChange={(o) => !o && onClose()} title={`Edit ${renewal.ref}`} busy={save.isPending} onSubmit={() => save.mutate(undefined)}>
      <Field id="re-due" label="Due date" type="date" value={f.due_date} onChange={set("due_date")} className="w-full" />
      <Field id="re-amount" label={`Amount (${renewal.currency})`} type="number" value={f.amount} onChange={set("amount")} className="w-full" />
      <Choose id="re-who" label="Assigned to" value={f.assignee_id} onChange={set("assignee_id")} options={people} none className="w-full" />
      <LongField id="re-note" label="Note" value={f.note} onChange={set("note")} />
    </FormDialog>
  );
}

function RenewalCancel({ renewal, onClose }: { renewal: Renewal; onClose: () => void }) {
  const [reason, setReason] = useState("");
  const [end, setEnd] = useState(true);
  const act = useAct(() => recordsApi.renewalCancel(renewal.id, { reason, end_service: end }), onClose, "The renewal is cancelled.");
  return (
    <FormDialog open onOpenChange={(o) => !o && onClose()} title={`Not renewing ${renewal.ref}`} submit="Confirm" busy={act.isPending || !reason.trim()} onSubmit={() => act.mutate(undefined)}>
      <LongField id="rc-reason" label="Reason" value={reason} onChange={setReason} />
      <div className="flex items-center gap-2 sm:col-span-2">
        <Checkbox id="rc-end" checked={end} onCheckedChange={(c) => setEnd(!!c)} />
        <Label htmlFor="rc-end">The service ends (the asset is marked cancelled)</Label>
      </div>
    </FormDialog>
  );
}
