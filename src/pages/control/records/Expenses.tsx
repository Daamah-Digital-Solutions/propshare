/** Expenses (EXP-1 … EXP-12): the register with its totals, a summary by any dimension, the
 * recurring expenses, and an expense's file with its approval, payments, documents and history. */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { CcMe } from "@/lib/controlApi";
import {
  recordsApi,
  type ExpenseFile,
  type ExpenseTemplate,
  type Query,
} from "@/lib/recordsApi";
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
  Period,
  ReasonDialog,
  StateBadge,
  thisMonth,
  Usd,
  useAct,
  useListOptions,
  views,
  w,
} from "./common";

const STATES = ["draft", "in_review", "approved", "partly_paid", "paid", "rejected", "cancelled"];
const DIMENSIONS = ["category", "platform", "entity", "provider", "department", "month"];
const DIM_WORD: Record<string, string> = {
  category: "Category",
  platform: "Platform",
  entity: "Entity",
  provider: "Service provider",
  department: "Department",
  month: "Month",
};
const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

export function ExpensesPage({ me }: { me: CcMe }) {
  return (
    <div className="space-y-6">
      <PageHero>
        <h1 className="text-2xl font-bold">Expenses</h1>
        <p className="text-sm opacity-90">
          Every expense of the platforms and the companies behind them, its approval, its payments
          and its documents. Totals are in USD at each expense's own rate.
        </p>
      </PageHero>
      <Tabs defaultValue="list">
        <TabsList>
          <TabsTrigger value="list">The register</TabsTrigger>
          <TabsTrigger value="summary">Summary</TabsTrigger>
          <TabsTrigger value="recurring">Recurring expenses</TabsTrigger>
        </TabsList>
        <TabsContent value="list" className="pt-4">
          <Register me={me} />
        </TabsContent>
        <TabsContent value="summary" className="pt-4">
          <Summary me={me} />
        </TabsContent>
        <TabsContent value="recurring" className="pt-4">
          <Recurring me={me} />
        </TabsContent>
      </Tabs>
    </div>
  );
}

function Register({ me }: { me: CcMe }) {
  const [q, setQ] = useState<Query>(thisMonth());
  const set = (k: string, v: string | undefined) => setQ((p) => ({ ...p, [k]: v }));
  const [adding, setAdding] = useState(false);
  const data = useQuery({
    queryKey: ["cc", "records", "expenses", q],
    queryFn: () => recordsApi.expenses(q),
  });
  const categories = useListOptions("expense_category");
  const platforms = useListOptions("platform");
  const entities = useListOptions("entity");
  const t = data.data?.totals;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <Period q={q} set={set} />
        <Choose id="f-status" label="State" value={q.status} onChange={(v) => set("status", v)} options={codes(STATES)} all />
        <Choose id="f-cat" label="Category" value={q.category} onChange={(v) => set("category", v)} options={categories} all />
        <Choose id="f-plat" label="Platform" value={q.platform} onChange={(v) => set("platform", v)} options={platforms} all />
        <Choose id="f-ent" label="Entity" value={q.entity} onChange={(v) => set("entity", v)} options={entities} all />
        <Field id="f-q" label="Search" value={q.q} onChange={(v) => set("q", v || undefined)} placeholder="Reference, description, beneficiary" className="w-56" />
        <div className="flex items-center gap-2 pb-2">
          <Checkbox id="f-overdue" checked={q.overdue === "yes"} onCheckedChange={(c) => set("overdue", c ? "yes" : undefined)} />
          <Label htmlFor="f-overdue">Overdue only</Label>
        </div>
      </div>
      <div className="flex flex-wrap gap-2">
        {acts(me.areas.costs) && (
          <Button size="sm" onClick={() => setAdding(true)}>
            <Plus className="h-4 w-4 me-1" aria-hidden="true" />
            New expense
          </Button>
        )}
        {me.areas.costs?.export && (
          <>
            <CsvButton path="/expenses/export.csv" q={q} name="expenses.csv" />
            <CsvButton path="/expenses/payments.csv" q={q} name="expense-payments.csv" label="Payments (CSV)" />
          </>
        )}
      </div>
      {t && (
        <div className="grid gap-3 sm:grid-cols-3">
          <Figure label="Due (approved and after)" value={<Usd v={t.due_usd} />} />
          <Figure label="Paid" value={<Usd v={t.paid_usd} />} />
          <Figure label="Remaining" value={<Usd v={t.remaining_usd} />} />
        </div>
      )}
      {t && (t.without_rate > 0 || t.not_yet_approved > 0) && (
        <p className="text-sm text-amber-700">
          {t.without_rate > 0 && <span>{`${t.without_rate} without an exchange rate are not in the USD totals.`} </span>}
          {t.not_yet_approved > 0 && <span>{`${t.not_yet_approved} not approved yet are not counted as due.`}</span>}
        </p>
      )}
      <State q={data} empty={data.data?.rows.length === 0} />
      {data.data && data.data.rows.length > 0 && (
        <Table head={["Reference", "Date", "Description", "Category", "Platform", "Total", "In USD", "Paid", "State"]}>
          {data.data.rows.map((r) => (
            <tr key={r.id} className={row}>
              <td className={cell}>
                <Link to={`/control-center/records/expenses/${r.id}`} className="font-medium hover:underline" dir="ltr">
                  {r.ref}
                </Link>
              </td>
              <td className={`${cell} whitespace-nowrap`}>{day(r.expense_date)}</td>
              <td className={cell}>
                <Name>{r.description}</Name>
                {r.beneficiary && (
                  <div className="text-xs text-muted-foreground">
                    <Name>{r.beneficiary}</Name>
                  </div>
                )}
              </td>
              <td className={cell}>{nm(r.category)}</td>
              <td className={cell}>{nm(r.platform)}</td>
              <td className={cell}>
                <Amount v={r.total} currency={r.currency} />
              </td>
              <td className={cell}>
                <Usd v={r.total_usd} />
              </td>
              <td className={cell}>
                <Amount v={r.paid} currency={r.currency} />
              </td>
              <td className={cell}>
                <StateBadge code={r.status} />
              </td>
            </tr>
          ))}
        </Table>
      )}
      {data.data && data.data.total > data.data.rows.length && (
        <p className="text-xs text-muted-foreground">
          {`${data.data.rows.length} of ${data.data.total} shown. Narrow the filters or download the CSV for all.`}
        </p>
      )}
      {adding && <ExpenseForm onClose={() => setAdding(false)} />}
    </div>
  );
}

type Split = { platform_id?: string; amount?: string };

/** A new expense, or the editable fields of an existing one. */
function ExpenseForm({ onClose, expense }: { onClose: () => void; expense?: ExpenseFile }) {
  const categories = useListOptions("expense_category");
  const platforms = useListOptions("platform");
  const entities = useListOptions("entity");
  const departments = useListOptions("department");
  const providers = useQuery({ queryKey: ["cc", "records", "providers"], queryFn: recordsApi.providers });
  const [f, setF] = useState<Record<string, string | undefined>>(
    expense
      ? {
          expense_date: expense.expense_date,
          description: expense.description ?? undefined,
          category_id: expense.category?.id,
          platform_id: expense.platform?.id,
          entity_id: expense.entity?.id,
          department_id: expense.department?.id,
          provider_id: expense.provider?.id,
          beneficiary: expense.beneficiary ?? undefined,
          requested_by: expense.requested_by ?? undefined,
          project: expense.project ?? undefined,
          currency: expense.currency,
          amount: expense.amount,
          tax: expense.tax,
          due_date: expense.due_date ?? undefined,
          allocation_basis: expense.allocation_basis ?? undefined,
          notes: expense.notes ?? undefined,
        }
      : { expense_date: new Date().toISOString().slice(0, 10), currency: "USD", tax: "0" },
  );
  const [splits, setSplits] = useState<Split[]>(
    expense?.allocations.map((a) => ({ platform_id: a.platform?.id, amount: a.amount })) ?? [],
  );
  const set = (k: string) => (v: string | undefined) => setF((p) => ({ ...p, [k]: v || undefined }));
  const body = () => ({
    ...f,
    allocations: splits.filter((s) => s.platform_id && s.amount),
  });
  const save = useAct(
    () => (expense ? recordsApi.updateExpense(expense.id, body()) : recordsApi.addExpense(body())),
    onClose,
    expense ? "The expense is saved." : "The expense is recorded as a draft.",
  );
  return (
    <FormDialog
      open
      wide
      onOpenChange={(o) => !o && onClose()}
      title={expense ? `Edit ${expense.ref}` : "New expense"}
      busy={save.isPending}
      onSubmit={() => save.mutate(undefined)}
    >
      <Field id="e-date" label="Expense date" type="date" value={f.expense_date} onChange={set("expense_date")} className="w-full" required />
      <Field id="e-due" label="Due date" type="date" value={f.due_date} onChange={set("due_date")} className="w-full" />
      <Field id="e-desc" label="Description" value={f.description} onChange={set("description")} className="w-full" required />
      <Field id="e-ben" label="Beneficiary (paid to)" value={f.beneficiary} onChange={set("beneficiary")} className="w-full" />
      <Choose id="e-cat" label="Category" value={f.category_id} onChange={set("category_id")} options={categories} className="w-full" />
      <Choose id="e-ent" label="Entity" value={f.entity_id} onChange={set("entity_id")} options={entities} className="w-full" />
      <Choose id="e-plat" label="Platform" value={f.platform_id} onChange={set("platform_id")} options={platforms} className="w-full" />
      <Choose id="e-dep" label="Department" value={f.department_id} onChange={set("department_id")} options={departments} none className="w-full" />
      <Choose
        id="e-prov"
        label="Service provider"
        value={f.provider_id}
        onChange={set("provider_id")}
        options={(providers.data ?? []).map((p) => ({ value: p.id, label: p.name }))}
        none
        className="w-full"
      />
      <Field id="e-req" label="Requested by" value={f.requested_by} onChange={set("requested_by")} className="w-full" />
      <Field id="e-cur" label="Currency" value={f.currency} onChange={(v) => set("currency")(v.toUpperCase())} className="w-full" placeholder="USD" />
      <Field id="e-amount" label="Amount before tax" type="number" value={f.amount} onChange={set("amount")} className="w-full" required />
      <Field id="e-tax" label="Tax" type="number" value={f.tax} onChange={set("tax")} className="w-full" />
      <Field id="e-rate" label="Rate to USD (if not the kept rate)" type="number" value={f.fx_rate} onChange={set("fx_rate")} className="w-full" />
      <Field id="e-project" label="Project" value={f.project} onChange={set("project")} className="w-full" />
      <div className="sm:col-span-2 space-y-2 rounded-lg border p-3">
        <div className="flex items-center justify-between">
          <span className="text-sm font-medium">Split between platforms</span>
          <Button type="button" size="sm" variant="outline" onClick={() => setSplits((s) => [...s, {}])}>
            Add a share
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">
          For a shared expense: each platform's share, in the expense's currency. The shares must add up to the total.
        </p>
        {splits.length > 0 && (
          <Field id="e-basis" label="How it is split" value={f.allocation_basis} onChange={set("allocation_basis")} className="w-full" placeholder="Usage, users, revenue …" />
        )}
        {splits.map((s, i) => (
          <div key={i} className="flex flex-wrap items-end gap-2">
            <Choose
              id={`e-split-p-${i}`}
              label="Platform"
              value={s.platform_id}
              onChange={(v) => setSplits((all) => all.map((x, j) => (j === i ? { ...x, platform_id: v } : x)))}
              options={platforms}
            />
            <Field
              id={`e-split-a-${i}`}
              label="Amount"
              type="number"
              value={s.amount}
              onChange={(v) => setSplits((all) => all.map((x, j) => (j === i ? { ...x, amount: v } : x)))}
              className="w-32"
            />
            <Button type="button" size="icon" variant="ghost" aria-label="Remove the share" onClick={() => setSplits((all) => all.filter((_, j) => j !== i))}>
              <Trash2 className="h-4 w-4" aria-hidden="true" />
            </Button>
          </div>
        ))}
      </div>
      <LongField id="e-notes" label="Notes" value={f.notes} onChange={set("notes")} />
    </FormDialog>
  );
}

function Summary({ me }: { me: CcMe }) {
  const [q, setQ] = useState<Query>({ ...thisMonth(), by: "category" });
  const set = (k: string, v: string | undefined) => setQ((p) => ({ ...p, [k]: v }));
  const data = useQuery({
    queryKey: ["cc", "records", "expense-summary", q],
    queryFn: () => recordsApi.expenseSummary(q),
  });
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <Period q={q} set={set} />
        <Choose id="s-by" label="Group by" value={q.by} onChange={(v) => set("by", v ?? "category")} options={codes(DIMENSIONS, DIM_WORD)} />
        {me.areas.costs?.export && <CsvButton path="/expenses/summary.csv" q={q} name="expense-summary.csv" />}
      </div>
      <p className="text-xs text-muted-foreground">
        Approved expenses and after. By platform or entity, a split expense counts in each part's share.
      </p>
      <State q={data} empty={data.data?.groups.length === 0} />
      {data.data && data.data.groups.length > 0 && (
        <Table head={[DIM_WORD[data.data.by] ?? "Group", "Expenses", "Due", "Paid", "Remaining"]}>
          {data.data.groups.map((g) => (
            <tr key={g.key} className={row}>
              <td className={cell}>{typeof g.label === "string" ? <Name>{g.label}</Name> : g.label ? nm(g.label) : "Not set"}</td>
              <td className={cell}>{g.count}</td>
              <td className={cell}>
                <Usd v={g.due_usd} />
              </td>
              <td className={cell}>
                <Usd v={g.paid_usd} />
              </td>
              <td className={cell}>
                <Usd v={g.remaining_usd} />
              </td>
            </tr>
          ))}
          <tr className="font-semibold">
            <td className={cell}>Total</td>
            <td className={cell} />
            <td className={cell}>
              <Usd v={data.data.totals.due_usd} />
            </td>
            <td className={cell}>
              <Usd v={data.data.totals.paid_usd} />
            </td>
            <td className={cell}>
              <Usd v={data.data.totals.remaining_usd} />
            </td>
          </tr>
        </Table>
      )}
    </div>
  );
}

function Recurring({ me }: { me: CcMe }) {
  const data = useQuery({ queryKey: ["cc", "records", "templates"], queryFn: recordsApi.templates });
  const [editing, setEditing] = useState<ExpenseTemplate | "new" | null>(null);
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        A recurring expense is recorded as a draft on its date each period, for someone to check and send for approval.
      </p>
      {acts(me.areas.costs) && (
        <Button size="sm" onClick={() => setEditing("new")}>
          <Plus className="h-4 w-4 me-1" aria-hidden="true" />
          New recurring expense
        </Button>
      )}
      <State q={data} empty={data.data?.length === 0} />
      {data.data && data.data.length > 0 && (
        <Table head={["Reference", "Description", "Every", "Next date", "Amount", "Platform", "Active", ""]}>
          {data.data.map((t) => (
            <tr key={t.id} className={row}>
              <td className={cell} dir="ltr">
                {t.ref}
              </td>
              <td className={cell}>
                <Name>{t.description}</Name>
              </td>
              <td className={cell}>{w(t.every)}</td>
              <td className={cell}>{day(t.next_date)}</td>
              <td className={cell}>
                <Amount v={(Number(t.amount) + Number(t.tax)).toFixed(2)} currency={t.currency} />
              </td>
              <td className={cell}>{nm(t.platform)}</td>
              <td className={cell}>{t.active ? "Yes" : "No"}</td>
              <td className={cell}>
                {acts(me.areas.costs) && (
                  <Button size="sm" variant="ghost" onClick={() => setEditing(t)}>
                    Edit
                  </Button>
                )}
              </td>
            </tr>
          ))}
        </Table>
      )}
      {editing && <TemplateForm template={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </div>
  );
}

function TemplateForm({ template, onClose }: { template: ExpenseTemplate | null; onClose: () => void }) {
  const categories = useListOptions("expense_category");
  const platforms = useListOptions("platform");
  const entities = useListOptions("entity");
  const [f, setF] = useState<Record<string, string | undefined>>(
    template
      ? {
          description: template.description,
          every: template.every,
          next_date: template.next_date,
          end_date: template.end_date ?? undefined,
          due_days: template.due_days === null ? undefined : String(template.due_days),
          category_id: template.category?.id,
          platform_id: template.platform?.id,
          entity_id: template.entity?.id,
          beneficiary: template.beneficiary ?? undefined,
          currency: template.currency,
          amount: template.amount,
          tax: template.tax,
          active: template.active ? "yes" : "no",
        }
      : { every: "month", currency: "USD", tax: "0", active: "yes" },
  );
  const set = (k: string) => (v: string | undefined) => setF((p) => ({ ...p, [k]: v || undefined }));
  const save = useAct(
    () =>
      recordsApi.saveTemplate(template?.id ?? null, {
        ...f,
        due_days: f.due_days ? Number(f.due_days) : undefined,
        active: f.active !== "no",
      }),
    onClose,
    "The recurring expense is saved.",
  );
  return (
    <FormDialog
      open
      wide
      onOpenChange={(o) => !o && onClose()}
      title={template ? `Edit ${template.ref}` : "New recurring expense"}
      busy={save.isPending}
      onSubmit={() => save.mutate(undefined)}
    >
      <Field id="t-desc" label="Description" value={f.description} onChange={set("description")} className="w-full" required />
      <Choose id="t-every" label="Every" value={f.every} onChange={set("every")} options={codes(["month", "quarter", "year"])} className="w-full" />
      <Field id="t-next" label="Next date" type="date" value={f.next_date} onChange={set("next_date")} className="w-full" required />
      <Field id="t-end" label="Ends on" type="date" value={f.end_date} onChange={set("end_date")} className="w-full" />
      <Field id="t-due" label="Due after (days)" type="number" value={f.due_days} onChange={set("due_days")} className="w-full" />
      <Field id="t-ben" label="Beneficiary (paid to)" value={f.beneficiary} onChange={set("beneficiary")} className="w-full" />
      <Choose id="t-cat" label="Category" value={f.category_id} onChange={set("category_id")} options={categories} className="w-full" />
      <Choose id="t-ent" label="Entity" value={f.entity_id} onChange={set("entity_id")} options={entities} className="w-full" />
      <Choose id="t-plat" label="Platform" value={f.platform_id} onChange={set("platform_id")} options={platforms} className="w-full" />
      <Field id="t-cur" label="Currency" value={f.currency} onChange={(v) => set("currency")(v.toUpperCase())} className="w-full" />
      <Field id="t-amount" label="Amount before tax" type="number" value={f.amount} onChange={set("amount")} className="w-full" required />
      <Field id="t-tax" label="Tax" type="number" value={f.tax} onChange={set("tax")} className="w-full" />
      {template && (
        <Choose id="t-active" label="Active" value={f.active} onChange={set("active")} options={codes(["yes", "no"])} className="w-full" />
      )}
    </FormDialog>
  );
}

// --- an expense's file ---------------------------------------------------------------------- //
export function ExpenseFilePage({ me }: { me: CcMe }) {
  const { expenseId = "" } = useParams();
  const data = useQuery({
    queryKey: ["cc", "records", "expense", expenseId],
    queryFn: () => recordsApi.expense(expenseId),
  });
  const e = data.data;
  const [dialog, setDialog] = useState<"edit" | "reject" | "cancel" | "pay" | null>(null);
  const [reversing, setReversing] = useState<string | null>(null);
  const step = useAct(
    ({ name, body }: { name: string; body?: Record<string, unknown> }) =>
      recordsApi.expenseStep(expenseId, name, body),
    () => (setDialog(null), setReversing(null)),
    "Done.",
  );
  if (!e) return <State q={data} />;
  return (
    <div className="space-y-6">
      <PageHero>
        <p className="text-sm opacity-80">
          <Link to="/control-center/records/expenses" className="hover:underline">
            Expenses
          </Link>
        </p>
        <h1 className="text-2xl font-bold" dir="ltr">
          {e.ref}
        </h1>
        <p className="text-sm opacity-90">
          <Name>{e.description}</Name>
        </p>
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <StateBadge code={e.status} />
          {e.status_reason && (
            <span className="text-sm opacity-90">
              <Name>{e.status_reason}</Name>
            </span>
          )}
        </div>
        <div className="flex flex-wrap gap-2 pt-2">
          {e.may.edit && (
            <Button size="sm" variant="secondary" onClick={() => setDialog("edit")}>
              Edit
            </Button>
          )}
          {e.may.submit && (
            <Button size="sm" variant="secondary" disabled={step.isPending} onClick={() => step.mutate({ name: "submit" })}>
              Send for approval
            </Button>
          )}
          {e.may.approve && (
            <Button size="sm" variant="secondary" disabled={step.isPending} onClick={() => step.mutate({ name: "approve" })}>
              Approve
            </Button>
          )}
          {e.may.reject && (
            <Button size="sm" variant="secondary" onClick={() => setDialog("reject")}>
              Reject
            </Button>
          )}
          {e.may.to_draft && (
            <Button size="sm" variant="secondary" disabled={step.isPending} onClick={() => step.mutate({ name: "draft" })}>
              Back to draft
            </Button>
          )}
          {e.may.pay && (
            <Button size="sm" variant="secondary" onClick={() => setDialog("pay")}>
              Record a payment
            </Button>
          )}
          {e.may.cancel && (
            <Button size="sm" variant="secondary" onClick={() => setDialog("cancel")}>
              Cancel the expense
            </Button>
          )}
        </div>
        {e.status === "in_review" && !e.may.approve && e.separation && (
          <p className="text-xs opacity-80 pt-1">
            The person who entered or sent an expense does not approve it; another approver does.
          </p>
        )}
      </PageHero>

      <div className="grid gap-3 sm:grid-cols-4">
        <Figure label="Total" value={<Amount v={e.total} currency={e.currency} />} />
        <Figure label="In USD" value={<Usd v={e.total_usd} />} />
        <Figure label="Paid" value={<Amount v={e.paid} currency={e.currency} />} />
        <Figure label="Remaining" value={<Amount v={e.remaining} currency={e.currency} />} />
      </div>

      <Block title="Details">
        <Facts
          items={[
            ["Expense date", day(e.expense_date)],
            ["Due date", day(e.due_date)],
            ["Category", nm(e.category)],
            ["Platform", nm(e.platform)],
            ["Entity", nm(e.entity)],
            ["Department", nm(e.department)],
            ["Beneficiary", <Name key="b">{e.beneficiary}</Name>],
            ["Service provider", e.provider ? <Name key="p">{e.provider.name}</Name> : "—"],
            ["Requested by", <Name key="r">{e.requested_by}</Name>],
            ["Project", <Name key="pr">{e.project}</Name>],
            ["Amount before tax", <Amount key="a" v={e.amount} currency={e.currency} />],
            ["Tax", <Amount key="t" v={e.tax} currency={e.currency} />],
            ["Rate to USD", e.fx_rate ? <span dir="ltr">{`${e.fx_rate} (${e.fx_date ?? ""})`}</span> : "No rate yet"],
            ["Source", w(e.source)],
            ["Entered by", <Name key="c">{e.created_by?.email}</Name>],
            ["Sent for approval", e.submitted_at ? <span key="s">{day(e.submitted_at)} · <Name>{e.submitted_by?.email}</Name></span> : "—"],
            ["Approved", e.approved_at ? <span key="ap">{day(e.approved_at)} · <Name>{e.approved_by?.email}</Name></span> : "—"],
            ["Notes", <Name key="n">{e.notes}</Name>],
          ]}
        />
      </Block>

      {e.allocations.length > 0 && (
        <Block title="Split between platforms">
          {e.allocation_basis && (
            <p className="text-sm text-muted-foreground">
              <span>Split by</span> <Name>{e.allocation_basis}</Name>
            </p>
          )}
          <Table head={["Platform", "Entity", "Amount"]}>
            {e.allocations.map((a) => (
              <tr key={a.id} className={row}>
                <td className={cell}>{nm(a.platform)}</td>
                <td className={cell}>{nm(a.entity)}</td>
                <td className={cell}>
                  <Amount v={a.amount} currency={e.currency} />
                </td>
              </tr>
            ))}
          </Table>
        </Block>
      )}

      <Block title="Payments">
        {e.payments.length === 0 ? (
          <p className="text-sm text-muted-foreground">No payment recorded.</p>
        ) : (
          <Table head={["Paid on", "Amount", "In USD", "Method", "Account", "Transfer reference", "By", ""]}>
            {e.payments.map((p) => (
              <tr key={p.id} className={row}>
                <td className={cell}>{day(p.paid_on)}</td>
                <td className={cell}>
                  <Amount v={p.amount} currency={e.currency} />
                </td>
                <td className={cell}>
                  <Usd v={p.amount_usd} />
                </td>
                <td className={cell}>{nm(p.method)}</td>
                <td className={cell}>
                  <Name>{p.account}</Name>
                </td>
                <td className={cell}>
                  <Name>{p.transfer_ref}</Name>
                </td>
                <td className={cell}>
                  <Name>{p.by?.email}</Name>
                </td>
                <td className={cell}>
                  {e.may.pay && Number(p.amount) > 0 && (
                    <Button size="sm" variant="ghost" onClick={() => setReversing(p.id)}>
                      Reverse
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </Table>
        )}
      </Block>

      {(e.fees.length > 0 || e.renewals.length > 0) && (
        <Block title="Linked records">
          <ul className="text-sm space-y-1">
            {e.fees.map((x) => (
              <li key={x.id}>
                <span>Provider fee</span>{" "}
                <Link to={`/control-center/records/fees/${x.id}`} className="hover:underline" dir="ltr">
                  {x.ref}
                </Link>{" "}
                · <Amount v={x.total} currency={x.currency} />
              </li>
            ))}
            {e.renewals.map((x) => (
              <li key={x.id}>
                <span>Renewal</span>{" "}
                <Link to={`/control-center/records/assets/${x.asset_id}`} className="hover:underline" dir="ltr">
                  {x.ref}
                </Link>{" "}
                · {day(x.due_date)}
              </li>
            ))}
          </ul>
        </Block>
      )}

      <Documents
        section="expense"
        recordId={e.id}
        files={e.files}
        canUpload={e.may.upload}
        canPreview={!!me.areas.costs?.preview}
        canDownload={views(me.areas.costs)}
        payments={e.payments.map((p) => ({ id: p.id, label: `${p.paid_on} · ${p.amount} ${e.currency}` }))}
      />
      <HistoryList items={e.history} />

      {dialog === "edit" && <ExpenseForm expense={e} onClose={() => setDialog(null)} />}
      {dialog === "pay" && <PaymentForm expense={e} onClose={() => setDialog(null)} />}
      <ReasonDialog
        open={dialog === "reject"}
        onOpenChange={(o) => !o && setDialog(null)}
        title="Reject the expense"
        submit="Reject"
        busy={step.isPending}
        onSubmit={(reason) => step.mutate({ name: "reject", body: { reason } })}
      />
      <ReasonDialog
        open={dialog === "cancel"}
        onOpenChange={(o) => !o && setDialog(null)}
        title="Cancel the expense"
        submit="Cancel the expense"
        busy={step.isPending}
        onSubmit={(reason) => step.mutate({ name: "cancel", body: { reason } })}
      />
      <ReasonDialog
        open={reversing !== null}
        onOpenChange={(o) => !o && setReversing(null)}
        title="Reverse the payment"
        submit="Reverse"
        busy={step.isPending}
        onSubmit={(reason) => step.mutate({ name: "reverse-payment", body: { payment_id: reversing, reason } })}
      />
    </div>
  );
}

function PaymentForm({ expense, onClose }: { expense: ExpenseFile; onClose: () => void }) {
  const methods = useListOptions("payment_method");
  const [f, setF] = useState<Record<string, string | undefined>>({
    paid_on: new Date().toISOString().slice(0, 10),
    amount: expense.remaining,
  });
  const set = (k: string) => (v: string | undefined) => setF((p) => ({ ...p, [k]: v || undefined }));
  const pay = useAct(
    () => recordsApi.expenseStep(expense.id, "payments", f),
    onClose,
    "The payment is recorded.",
  );
  return (
    <FormDialog open onOpenChange={(o) => !o && onClose()} title="Record a payment" busy={pay.isPending} onSubmit={() => pay.mutate(undefined)}>
      <Field id="p-date" label="Paid on" type="date" value={f.paid_on} onChange={set("paid_on")} className="w-full" required />
      <Field id="p-amount" label={`Amount (${expense.currency})`} type="number" value={f.amount} onChange={set("amount")} className="w-full" required />
      <Choose id="p-method" label="Method" value={f.method_id} onChange={set("method_id")} options={methods} none className="w-full" />
      <Field id="p-account" label="Paid from (account)" value={f.account} onChange={set("account")} className="w-full" />
      <Field id="p-ref" label="Transfer reference" value={f.transfer_ref} onChange={set("transfer_ref")} className="w-full" />
      <LongField id="p-note" label="Note" value={f.note} onChange={set("note")} />
    </FormDialog>
  );
}
