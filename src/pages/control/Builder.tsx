/** S-47 (P5-4): the report builder. A dataset of the library, its period and filters,
 * conditions on the values, grouping with totals or the columns to keep; a preview of the
 * result; the file (prepared in the background, under Downloads); and templates that run again
 * with the same result. The server checks every choice and runs the list under the person's
 * own rights, so what the preview shows is what the file holds. */
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { FileText, Plus, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  ccApi,
  type BuildCondition,
  type BuildOp,
  type BuildPreview,
  type BuildSpec,
  type BuildTemplate,
  type ExportFormat,
  type ReportDef,
} from "@/lib/controlApi";
import { errorText, lastMonth } from "./fileFormat";
import { State } from "./fileParts";
import {
  CHOICE_LABEL,
  choiceOrder,
  choiceWord,
  FORMAT,
  GROUPS,
  SCOPE,
  TITLE,
} from "./reportWords";
import { PageHero } from "./PageHero";

const OP_WORD: Record<BuildOp, string> = {
  is: "Is",
  is_not: "Is not",
  contains: "Contains",
  not_contains: "Does not contain",
  starts_with: "Starts with",
  gte: "At least",
  lte: "At most",
  empty: "Is empty",
  not_empty: "Is not empty",
};
const NO_VALUE: BuildOp[] = ["empty", "not_empty"];

/** The builder's choices as the form holds them. */
interface Form {
  dataset: string;
  record: string;
  choice: Record<string, string>;
  start: string;
  end: string;
  month: string;
  includeTest: boolean;
  conditions: BuildCondition[];
  groupBy: string[];
  totals: string[];
  columns: string[];
}

const EMPTY: Form = {
  dataset: "",
  record: "",
  choice: {},
  start: "",
  end: "",
  month: "",
  includeTest: false,
  conditions: [],
  groupBy: [],
  totals: [],
  columns: [],
};

function toSpec(f: Form): BuildSpec {
  return {
    dataset: f.dataset,
    record: f.record.trim() || null,
    choice: f.choice,
    start: f.start || null,
    end: f.end || null,
    ...(f.month ? { as_of: f.month } : {}),
    include_test: f.includeTest,
    conditions: f.conditions,
    group_by: f.groupBy,
    totals: f.totals,
    columns: f.groupBy.length || f.totals.length ? [] : f.columns,
  };
}

function fromSpec(s: BuildSpec): Form {
  return {
    dataset: s.dataset,
    record: s.record ?? "",
    choice: s.choice ?? {},
    start: s.start ?? "",
    end: s.end ?? "",
    month: s.as_of ?? "",
    includeTest: s.include_test ?? false,
    conditions: s.conditions ?? [],
    groupBy: s.group_by ?? [],
    totals: s.totals ?? [],
    columns: s.columns ?? [],
  };
}

function columnsOf(d: ReportDef | undefined, choice: Record<string, string>) {
  if (!d) return [];
  const p = d.params.find((x) => x.kind === "choice");
  const v = p ? (choice[p.name] ?? p.default) : "";
  return (v && d.columns_by[v]) || d.columns;
}

/** A column's name as the file names it: never translated. */
function Col({ name }: { name: string }) {
  return (
    <span dir="ltr" translate="no">
      {name}
    </span>
  );
}

function Picks({
  label,
  columns,
  chosen,
  most,
  onChange,
}: {
  label: string;
  columns: string[];
  chosen: string[];
  most: number;
  onChange: (v: string[]) => void;
}) {
  return (
    <div>
      <p className="text-sm text-muted-foreground mb-1">{label}</p>
      <div className="grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
        {columns.map((c) => (
          <label key={c} className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={chosen.includes(c)}
              disabled={!chosen.includes(c) && chosen.length >= most}
              onChange={(e) =>
                onChange(
                  e.target.checked
                    ? [...chosen, c]
                    : chosen.filter((x) => x !== c),
                )
              }
            />
            <Col name={c} />
          </label>
        ))}
      </div>
    </div>
  );
}

function Cell({ v }: { v: string | number | null }) {
  if (v === null || v === "")
    return <span className="text-muted-foreground">—</span>;
  return (
    <span dir="ltr" translate="no">
      {String(v)}
    </span>
  );
}

function Result({
  out,
  busy,
  onFile,
}: {
  out: BuildPreview;
  busy: boolean;
  onFile: (f: ExportFormat) => void;
}) {
  return (
    <section className="space-y-3 rounded-lg border p-4">
      <h2 className="text-lg font-semibold" dir="ltr" translate="no">
        {out.title}
      </h2>
      <p className="text-xs text-muted-foreground">
        <span>Filters and choices, as written in the file</span>
        {": "}
        <span dir="ltr" translate="no">
          {out.filters || "—"}
        </span>
      </p>
      <p className="text-sm">
        <span>Results</span>
        {": "}
        <span dir="ltr">{out.total.toLocaleString()}</span>
        {" · "}
        <span>Records read from the list</span>
        {": "}
        <span dir="ltr">{out.source_rows.toLocaleString()}</span>
      </p>
      {out.total > out.shown && (
        <p className="text-xs text-muted-foreground">
          The first <span dir="ltr">{out.shown}</span> results are shown. The
          file holds them all.
        </p>
      )}
      <p className="text-xs text-muted-foreground">
        <span>
          Result fingerprint: the same choices on the same data give the same
          fingerprint
        </span>
        {": "}
        <code dir="ltr" translate="no">
          {out.fingerprint.slice(0, 16)}
        </code>
      </p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-start">
              {out.header.map((h) => (
                <th key={h} className="px-2 py-1 text-start font-medium">
                  <Col name={h} />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {out.rows.map((r, i) => (
              <tr key={i} className="border-b last:border-0">
                {r.map((v, j) => (
                  <td key={j} className="px-2 py-1 align-top">
                    <Cell v={v} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        {out.rows.length === 0 && (
          <p className="py-3 text-sm text-muted-foreground">
            No record meets these choices.
          </p>
        )}
      </div>
      <div className="flex flex-wrap gap-2">
        {out.formats.map((f) => (
          <Button
            key={f}
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => onFile(f)}
          >
            <FileText className="h-4 w-4 me-2" aria-hidden="true" />
            <span dir="ltr">{FORMAT[f]}</span>
          </Button>
        ))}
      </div>
    </section>
  );
}

function Templates({
  list,
  busy,
  onOpen,
  onDelete,
}: {
  list: BuildTemplate[];
  busy: boolean;
  onOpen: (t: BuildTemplate) => void;
  onDelete: (t: BuildTemplate) => void;
}) {
  const [asked, setAsked] = useState<string | null>(null);
  if (list.length === 0)
    return (
      <p className="text-sm text-muted-foreground">
        No template yet. Build a report, preview it, then save it.
      </p>
    );
  return (
    <ul className="space-y-2">
      {list.map((t) => (
        <li
          key={t.id}
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3"
        >
          <div>
            <div className="font-medium" dir="auto" translate="no">
              {t.name}
            </div>
            <div className="text-xs text-muted-foreground">
              <span dir="ltr" className="me-1">
                {t.dataset}
              </span>
              <span>{TITLE[t.dataset] ?? t.dataset_title}</span>
              {t.shared && (
                <>
                  {" · "}
                  <span>
                    {t.mine ? "Shared with the team" : "Shared by a colleague"}
                  </span>
                </>
              )}
              {!t.usable && (
                <>
                  {" · "}
                  <span className="text-destructive">
                    Your role no longer downloads this dataset
                  </span>
                </>
              )}
            </div>
          </div>
          <div className="flex gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={busy || !t.usable}
              onClick={() => onOpen(t)}
            >
              Run again
            </Button>
            {t.mine &&
              (asked === t.id ? (
                <Button
                  size="sm"
                  variant="destructive"
                  disabled={busy}
                  onClick={() => {
                    setAsked(null);
                    onDelete(t);
                  }}
                >
                  Delete it
                </Button>
              ) : (
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy}
                  onClick={() => setAsked(t.id)}
                  aria-label="Delete the template"
                >
                  <Trash2 className="h-4 w-4" aria-hidden="true" />
                </Button>
              ))}
          </div>
        </li>
      ))}
    </ul>
  );
}

export default function Builder() {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["cc", "builder"],
    queryFn: () => ccApi.builder(),
  });
  const [form, setForm] = useState<Form>(EMPTY);
  const [out, setOut] = useState<BuildPreview | null>(null);
  const [editing, setEditing] = useState<BuildTemplate | null>(null);
  const [name, setName] = useState("");
  const [shared, setShared] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const datasets = useMemo(() => q.data?.datasets ?? [], [q.data]);
  const d = datasets.find((x) => x.code === form.dataset);
  const columns = columnsOf(d, form.choice);
  const limits = q.data?.limits;
  const grouped = form.groupBy.length > 0 || form.totals.length > 0;
  const patch = (p: Partial<Form>) => {
    setForm({ ...form, ...p });
    setOut(null);
  };

  const choose = (code: string) => {
    setForm({ ...EMPTY, dataset: code });
    setOut(null);
    setEditing(null);
    setError(null);
  };

  const run = async (go: () => Promise<BuildPreview>) => {
    setBusy(true);
    setError(null);
    try {
      const r = await go();
      setOut(r);
      setForm(fromSpec(r.spec));
    } catch (e) {
      setOut(null);
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const file = async (f: ExportFormat) => {
    setBusy(true);
    setError(null);
    try {
      // a template run again: the file is made from its saved choices
      if (out?.template) {
        await ccApi.downloadTemplate(out.template.id, f);
      } else {
        await ccApi.buildDownload(toSpec(form), f, name.trim());
      }
      toast.success("The report is being prepared.", {
        description: "You will find the file under Downloads.",
        action: {
          label: "Open Downloads",
          onClick: () => window.location.assign("/control-center/downloads"),
        },
      });
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const save = async (asNew: boolean) => {
    if (!name.trim()) {
      setError("Give the template a name.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const t = await ccApi.saveTemplate(
        { name: name.trim(), shared, spec: toSpec(form) },
        asNew ? undefined : editing?.id,
      );
      setEditing(t);
      setName(t.name);
      await qc.invalidateQueries({ queryKey: ["cc", "builder"] });
      toast.success("The template is saved.");
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  // the template's choices are in the form whether or not the run succeeds, so its owner can
  // mend one whose list has changed
  const open = (t: BuildTemplate) => {
    setForm(fromSpec(t.spec));
    setEditing(t.mine ? t : null);
    setName(t.mine ? t.name : "");
    setShared(t.mine ? t.shared : false);
    void run(() => ccApi.runTemplate(t.id));
  };

  const remove = async (t: BuildTemplate) => {
    setBusy(true);
    try {
      await ccApi.deleteTemplate(t.id);
      if (editing?.id === t.id) setEditing(null);
      await qc.invalidateQueries({ queryKey: ["cc", "builder"] });
      toast.success("The template is deleted.");
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const setCondition = (i: number, c: Partial<BuildCondition>) =>
    patch({
      conditions: form.conditions.map((x, j) => (j === i ? { ...x, ...c } : x)),
    });

  return (
    <div className="space-y-6">
      <PageHero>
        <h1 className="text-2xl font-semibold">Report builder</h1>
        <p className="text-sm text-muted-foreground">
          Build a report on one of the library's lists: its period and filters,
          conditions on the values, and grouping with totals or the columns to
          keep. The list is read under your role's rights, masked as on your
          screens, and every preview and file is written to the audit log.
        </p>
      </PageHero>
      <State q={q} empty={q.data !== undefined && datasets.length === 0} />

      {q.data && (
        <section className="space-y-3">
          <h2 className="text-lg font-semibold">Saved templates</h2>
          <Templates
            list={q.data.templates}
            busy={busy}
            onOpen={open}
            onDelete={(t) => void remove(t)}
          />
        </section>
      )}

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}

      {datasets.length > 0 && (
        <section className="space-y-4 rounded-lg border p-4">
          <h2 className="text-lg font-semibold">
            {editing ? "Template" : "New report"}
            {editing && (
              <>
                {": "}
                <span dir="auto" translate="no">
                  {editing.name}
                </span>
              </>
            )}
          </h2>
          <label className="block space-y-1 text-sm max-w-xl">
            <span className="block text-muted-foreground">Dataset</span>
            <select
              className="w-full rounded-md border bg-background px-2 py-2 text-sm"
              value={form.dataset}
              onChange={(e) => choose(e.target.value)}
            >
              <option value="">Choose a list</option>
              {GROUPS.map(([key, label]) => {
                // each option is the title alone, so it is translated as in the library
                const here = datasets.filter((x) => x.group === key);
                if (here.length === 0) return null;
                return (
                  <optgroup key={key} label={label}>
                    {here.map((x) => (
                      <option key={x.code} value={x.code}>
                        {TITLE[x.code] ?? x.title}
                      </option>
                    ))}
                  </optgroup>
                );
              })}
            </select>
          </label>

          {d && (
            <>
              <p className="text-xs text-muted-foreground">
                <span>Report</span>{" "}
                <span dir="ltr" translate="no">
                  {d.code}
                </span>
                {" · "}
                <span>{TITLE[d.code] ?? d.title}</span>
                {d.scope && (
                  <>
                    {" · "}
                    <span>About one record</span>
                  </>
                )}
              </p>
              {d.scope && (
                <div className="space-y-1 max-w-md">
                  <label className="block space-y-1 text-sm">
                    <span className="block text-muted-foreground">
                      {SCOPE[d.scope]}
                    </span>
                    <Input
                      dir="ltr"
                      value={form.record}
                      onChange={(e) => patch({ record: e.target.value })}
                    />
                  </label>
                  {d.screen && (
                    <Link
                      className="text-xs text-primary underline"
                      to={`/control-center/${d.screen}`}
                    >
                      Find it in the list
                    </Link>
                  )}
                </div>
              )}
              {d.params
                .filter((p) => p.kind === "choice")
                .map((p) => (
                  <label
                    key={p.name}
                    className="block space-y-1 text-sm max-w-md"
                  >
                    <span className="block text-muted-foreground">
                      {CHOICE_LABEL[p.label] ?? p.label}
                    </span>
                    <select
                      className="w-full rounded-md border bg-background px-2 py-2 text-sm"
                      value={form.choice[p.name] ?? p.default}
                      onChange={(e) =>
                        patch({
                          choice: { ...form.choice, [p.name]: e.target.value },
                          conditions: [],
                          groupBy: [],
                          totals: [],
                          columns: [],
                        })
                      }
                    >
                      {choiceOrder(p.name, p.choices).map((c) => (
                        <option key={c} value={c}>
                          {choiceWord(p.name, c)}
                        </option>
                      ))}
                    </select>
                  </label>
                ))}
              <div className="flex flex-wrap items-end gap-3">
                {d.params.some((p) => p.kind === "period") && (
                  <>
                    <label className="space-y-1 text-sm">
                      <span className="block text-muted-foreground">From</span>
                      <Input
                        type="date"
                        value={form.start}
                        onChange={(e) => patch({ start: e.target.value })}
                      />
                    </label>
                    <label className="space-y-1 text-sm">
                      <span className="block text-muted-foreground">To</span>
                      <Input
                        type="date"
                        value={form.end}
                        onChange={(e) => patch({ end: e.target.value })}
                      />
                    </label>
                  </>
                )}
                {d.params.some((p) => p.kind === "month") && (
                  <label className="space-y-1 text-sm">
                    <span className="block text-muted-foreground">Month</span>
                    <Input
                      type="month"
                      dir="ltr"
                      max={lastMonth()}
                      value={form.month}
                      onChange={(e) => patch({ month: e.target.value })}
                    />
                  </label>
                )}
                {d.params.some((p) => p.kind === "test") && (
                  <label className="flex items-center gap-2 text-sm pb-2">
                    <input
                      type="checkbox"
                      checked={form.includeTest}
                      onChange={(e) => patch({ includeTest: e.target.checked })}
                    />
                    Show test data
                  </label>
                )}
              </div>

              <div className="space-y-2">
                <p className="text-sm text-muted-foreground">
                  Conditions (all of them must hold). Values are matched as they
                  are shown to your role.
                </p>
                {form.conditions.map((c, i) => (
                  <div key={i} className="flex flex-wrap items-center gap-2">
                    <select
                      aria-label="Column"
                      className="rounded-md border bg-background px-2 py-2 text-sm"
                      value={c.column}
                      onChange={(e) =>
                        setCondition(i, { column: e.target.value })
                      }
                    >
                      {columns.map((x) => (
                        <option key={x} value={x} dir="ltr" translate="no">
                          {x}
                        </option>
                      ))}
                    </select>
                    <select
                      aria-label="Test"
                      className="rounded-md border bg-background px-2 py-2 text-sm"
                      value={c.op}
                      onChange={(e) =>
                        setCondition(i, { op: e.target.value as BuildOp })
                      }
                    >
                      {(Object.keys(OP_WORD) as BuildOp[]).map((op) => (
                        <option key={op} value={op}>
                          {OP_WORD[op]}
                        </option>
                      ))}
                    </select>
                    {!NO_VALUE.includes(c.op) && (
                      <Input
                        aria-label="Value"
                        className="w-56"
                        dir="auto"
                        value={c.value}
                        onChange={(e) =>
                          setCondition(i, { value: e.target.value })
                        }
                      />
                    )}
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label="Remove the condition"
                      onClick={() =>
                        patch({
                          conditions: form.conditions.filter((_, j) => j !== i),
                        })
                      }
                    >
                      <Trash2 className="h-4 w-4" aria-hidden="true" />
                    </Button>
                  </div>
                ))}
                <Button
                  size="sm"
                  variant="outline"
                  disabled={
                    columns.length === 0 ||
                    form.conditions.length >= (limits?.conditions ?? 10)
                  }
                  onClick={() =>
                    patch({
                      conditions: [
                        ...form.conditions,
                        { column: columns[0], op: "is", value: "" },
                      ],
                    })
                  }
                >
                  <Plus className="h-4 w-4 me-2" aria-hidden="true" />
                  Add a condition
                </Button>
              </div>

              <Picks
                label="Group by (at most 3 columns)"
                columns={columns.filter((c) => !form.totals.includes(c))}
                chosen={form.groupBy}
                most={limits?.group_by ?? 3}
                onChange={(v) => patch({ groupBy: v })}
              />
              <Picks
                label="Add up these columns in each group (numbers only)"
                columns={columns.filter((c) => !form.groupBy.includes(c))}
                chosen={form.totals}
                most={limits?.totals ?? 6}
                onChange={(v) => patch({ totals: v })}
              />
              {!grouped && (
                <Picks
                  label="Columns to keep. None ticked: every column."
                  columns={columns}
                  chosen={form.columns}
                  most={columns.length}
                  onChange={(v) => patch({ columns: v })}
                />
              )}

              <div className="flex flex-wrap items-end gap-3">
                <Button
                  disabled={busy}
                  onClick={() =>
                    void run(() => ccApi.buildPreview(toSpec(form)))
                  }
                >
                  Preview
                </Button>
              </div>
            </>
          )}
        </section>
      )}

      {out && (
        <>
          <Result out={out} busy={busy} onFile={(f) => void file(f)} />
          <section className="space-y-3 rounded-lg border p-4 max-w-xl">
            <h2 className="text-lg font-semibold">Save as a template</h2>
            <label className="block space-y-1 text-sm">
              <span className="block text-muted-foreground">Name</span>
              <Input
                dir="auto"
                maxLength={120}
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={shared}
                onChange={(e) => setShared(e.target.checked)}
              />
              Share with the team (each colleague runs it under their own
              rights)
            </label>
            <div className="flex flex-wrap gap-2">
              {editing && (
                <Button disabled={busy} onClick={() => void save(false)}>
                  Save changes
                </Button>
              )}
              <Button
                variant={editing ? "outline" : "default"}
                disabled={busy}
                onClick={() => void save(true)}
              >
                Save as a new template
              </Button>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
