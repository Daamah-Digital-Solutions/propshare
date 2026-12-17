/** S-46 (P5-2): the library of ready reports. Each report is taken whole, by its filters, or as
 * chosen records and columns (REQ-103), as CSV, Excel or PDF where it has one (REQ-104); the file
 * is prepared in the background and found under Downloads. The investor statements are the
 * investor's own documents and download at once. */
import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import { ChevronDown, ChevronUp, FileText } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { saveBlob } from "@/lib/certificates";
import {
  ccApi,
  EXPORT_QUEUED,
  type ExportFormat,
  type ReportDef,
  type ReportParam,
} from "@/lib/controlApi";
import { ApiError } from "@/lib/api";
import {
  CHOICE_LABEL,
  choiceOrder,
  choiceWord,
  FORMAT,
  GROUPS,
  SCOPE,
  TITLE,
} from "./reportWords";
import { errorText, lastMonth } from "./fileFormat";
import { State } from "./fileParts";
import { PageHero } from "./PageHero";

const WAITS: Record<string, string> = {
  "Comes with the data quality page (P5-7).":
    "Comes with the data quality page (P5-7).",
};

type Mode = "whole" | "filters" | "chosen";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function Taker({ r }: { r: ReportDef }) {
  const [id, setId] = useState("");
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      r.params
        .filter((p) => p.kind === "choice")
        .map((p) => [p.name, p.default]),
    ),
  );
  const [mode, setMode] = useState<Mode>("whole");
  const [cols, setCols] = useState<string[]>([]);
  const [pickColumn, setPickColumn] = useState("");
  const [pickText, setPickText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const kind = values.kind;
  const columns = (kind && r.columns_by[kind]) || r.columns;
  const set = (name: string, v: string) => setValues({ ...values, [name]: v });

  // the filters always keep a choice param (it decides the list); the rest only when asked
  const query = () => {
    const q = new URLSearchParams();
    for (const p of r.params) {
      if (p.kind === "choice" && values[p.name]) q.set(p.name, values[p.name]);
      // which month the list is as at decides the list too, so it is always sent
      if (p.kind === "month" && values[p.name]) q.set(p.name, values[p.name]);
      if (mode === "whole" && !p.required) continue;
      if (p.kind === "period") {
        if (values.start) q.set("start", values.start);
        if (values.end) q.set("end", values.end);
      } else if (p.kind === "test" && values.include_test === "true") {
        q.set("include_test", "true");
      }
    }
    return q.toString();
  };

  const take = async (format: ExportFormat) => {
    setError(null);
    if (
      r.params.some((p) => p.kind === "period" && p.required) &&
      (!values.start || !values.end)
    ) {
      setError("Choose the first and the last day.");
      return;
    }
    if (r.scope && !id.trim()) {
      setError("Enter the id of the record this report is about.");
      return;
    }
    if (r.scope && !UUID.test(id.trim())) {
      setError("This is not a record id. Copy it from the record's page.");
      return;
    }
    const picks = pickText
      .split(/\r?\n/) // one value per line: a value may hold a comma
      .map((v) => v.trim())
      .filter(Boolean);
    if (mode === "chosen" && pickColumn && picks.length === 0) {
      setError("Enter at least one value of the records to keep.");
      return;
    }
    setBusy(true);
    try {
      if (r.statement) {
        const params: Record<string, string> = { format };
        if (values.start) params.start = values.start;
        if (values.end) params.end = values.end;
        const blob = await ccApi.investorStatement(
          id.trim(),
          r.statement,
          params,
        );
        saveBlob(blob, `${r.statement}-statement.${format}`);
        return;
      }
      const qs = query();
      const address =
        r.address.replace("{id}", encodeURIComponent(id.trim())) +
        (qs ? (r.address.includes("?") ? "&" : "?") + qs : "");
      await ccApi.requestExport(
        address,
        format,
        mode === "chosen"
          ? {
              ...(cols.length ? { columns: cols } : {}),
              ...(pickColumn && picks.length
                ? { pick_column: pickColumn, pick_values: picks }
                : {}),
            }
          : {},
      );
      toast.success("The report is being prepared.", {
        description: "You will find the file under Downloads.",
        action: {
          label: "Open Downloads",
          onClick: () => window.location.assign("/control-center/downloads"),
        },
      });
    } catch (e) {
      if (!(e instanceof ApiError && e.code === EXPORT_QUEUED))
        setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const filters = r.params.filter(
    (p) => p.kind !== "choice" && p.kind !== "month",
  );
  return (
    <div className="space-y-4 border-t pt-4">
      {r.scope && (
        <div className="space-y-1 max-w-md">
          <label className="block space-y-1 text-sm">
            <span className="block text-muted-foreground">
              {SCOPE[r.scope]}
            </span>
            <Input
              dir="ltr"
              value={id}
              onChange={(e) => setId(e.target.value)}
            />
          </label>
          {r.screen && (
            <Link
              className="text-xs text-primary underline"
              to={`/control-center/${r.screen}`}
            >
              Find it in the list
            </Link>
          )}
        </div>
      )}
      {r.params
        .filter((p) => p.kind === "choice")
        .map((p: ReportParam) => (
          <label key={p.name} className="block space-y-1 text-sm max-w-md">
            <span className="block text-muted-foreground">
              {CHOICE_LABEL[p.label] ?? p.label}
            </span>
            <select
              className="w-full rounded-md border bg-background px-2 py-2 text-sm"
              value={values[p.name] ?? p.default}
              onChange={(e) => {
                set(p.name, e.target.value);
                setCols([]);
                setPickColumn("");
              }}
            >
              {choiceOrder(p.name, p.choices).map((c) => (
                <option key={c} value={c}>
                  {choiceWord(p.name, c)}
                </option>
              ))}
            </select>
          </label>
        ))}

      {r.params
        .filter((p) => p.kind === "month")
        .map((p: ReportParam) => (
          <label key={p.name} className="block space-y-1 text-sm max-w-md">
            <span className="block text-muted-foreground">
              {CHOICE_LABEL[p.label] ?? p.label}
            </span>
            <Input
              type="month"
              dir="ltr"
              max={lastMonth()}
              value={values[p.name] ?? ""}
              onChange={(e) => set(p.name, e.target.value)}
            />
            <span className="block text-xs text-muted-foreground">
              Empty: the month that ended last.
            </span>
          </label>
        ))}

      {!r.statement && (
        <fieldset className="space-y-2 text-sm">
          <legend className="text-muted-foreground mb-1">
            What to download
          </legend>
          <label className="flex items-center gap-2">
            <input
              type="radio"
              checked={mode === "whole"}
              onChange={() => setMode("whole")}
            />
            The whole report
          </label>
          {filters.length > 0 && (
            <label className="flex items-center gap-2">
              <input
                type="radio"
                checked={mode === "filters"}
                onChange={() => setMode("filters")}
              />
              The results of these filters, every page of them
            </label>
          )}
          <label className="flex items-center gap-2">
            <input
              type="radio"
              checked={mode === "chosen"}
              onChange={() => setMode("chosen")}
            />
            Chosen records and columns
          </label>
        </fieldset>
      )}

      {(r.statement || mode !== "whole" || filters.some((p) => p.required)) &&
        filters.length > 0 && (
          <div className="flex flex-wrap items-end gap-3">
            {filters.some((p) => p.kind === "period") && (
              <>
                <label className="space-y-1 text-sm">
                  <span className="block text-muted-foreground">From</span>
                  <Input
                    type="date"
                    value={values.start ?? ""}
                    onChange={(e) => set("start", e.target.value)}
                  />
                </label>
                <label className="space-y-1 text-sm">
                  <span className="block text-muted-foreground">To</span>
                  <Input
                    type="date"
                    value={values.end ?? ""}
                    onChange={(e) => set("end", e.target.value)}
                  />
                </label>
              </>
            )}
            {filters.some((p) => p.kind === "test") && (
              <label className="flex items-center gap-2 text-sm pb-2">
                <input
                  type="checkbox"
                  checked={values.include_test === "true"}
                  onChange={(e) =>
                    set("include_test", e.target.checked ? "true" : "")
                  }
                />
                Show test data
              </label>
            )}
            {r.screen && !r.statement && (
              <Link
                className="text-xs text-primary underline pb-2"
                to={`/control-center/${r.screen}`}
              >
                More filters on the list's page
              </Link>
            )}
          </div>
        )}

      {mode === "chosen" && !r.statement && columns.length > 0 && (
        <div className="space-y-3">
          <div>
            <p className="text-sm text-muted-foreground mb-1">
              Columns (as named in the file). None ticked: every column.
            </p>
            <div className="grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
              {columns.map((c) => (
                <label key={c} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={cols.includes(c)}
                    onChange={(e) =>
                      setCols(
                        e.target.checked
                          ? [...cols, c]
                          : cols.filter((x) => x !== c),
                      )
                    }
                  />
                  {/* the column's name in the file, never translated */}
                  <span dir="ltr" translate="no">
                    {c}
                  </span>
                </label>
              ))}
            </div>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block space-y-1 text-sm">
              <span className="block text-muted-foreground">
                Keep only the records whose
              </span>
              <select
                className="w-full rounded-md border bg-background px-2 py-2 text-sm"
                value={pickColumn}
                onChange={(e) => setPickColumn(e.target.value)}
              >
                <option value="">Every record</option>
                {columns.map((c) => (
                  <option key={c} value={c} dir="ltr" translate="no">
                    {c}
                  </option>
                ))}
              </select>
            </label>
            {pickColumn && (
              <label className="block space-y-1 text-sm">
                <span className="block text-muted-foreground">
                  is one of these values (one per line)
                </span>
                <textarea
                  dir="ltr"
                  rows={4}
                  className="w-full rounded-md border bg-background px-2 py-2 text-sm"
                  value={pickText}
                  onChange={(e) => setPickText(e.target.value)}
                />
              </label>
            )}
          </div>
        </div>
      )}

      {error && <p className="text-sm text-destructive">{error}</p>}
      <div className="flex flex-wrap gap-2">
        {r.formats.map((f) => (
          <Button
            key={f}
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => take(f)}
          >
            <FileText className="h-4 w-4 me-2" aria-hidden="true" />
            <span dir="ltr">{FORMAT[f]}</span>
          </Button>
        ))}
      </div>
    </div>
  );
}

function Entry({ r }: { r: ReportDef }) {
  const [open, setOpen] = useState(false);
  return (
    <li className="rounded-lg border p-4 space-y-2">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="font-medium">
            <span className="text-muted-foreground me-2" dir="ltr">
              {r.code}
            </span>
            {TITLE[r.code] ?? r.title}
          </div>
          <div className="text-xs text-muted-foreground">
            {r.waits ? (
              (WAITS[r.waits] ?? r.waits)
            ) : (
              <>
                <span dir="ltr">
                  {r.formats.map((f) => FORMAT[f]).join(" · ")}
                </span>
                {r.scope && (
                  <>
                    {" · "}
                    <span>About one record</span>
                  </>
                )}
              </>
            )}
          </div>
        </div>
        {!r.waits && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setOpen(!open)}
            aria-expanded={open}
          >
            {open ? (
              <ChevronUp className="h-4 w-4 me-2" aria-hidden="true" />
            ) : (
              <ChevronDown className="h-4 w-4 me-2" aria-hidden="true" />
            )}
            Take this report
          </Button>
        )}
      </div>
      {open && <Taker r={r} />}
    </li>
  );
}

export default function Reports() {
  const q = useQuery({
    queryKey: ["cc", "reports"],
    queryFn: () => ccApi.reports(),
  });
  const all = q.data?.reports ?? [];
  const ready = all.filter((r) => !r.waits);
  return (
    <div className="space-y-6">
      <PageHero>
        <h1 className="text-2xl font-semibold">Reports library</h1>
        <p className="text-sm text-muted-foreground">
          The ready reports your role downloads. Each file starts with the
          platform's name, the period, the filters, the currency and when it was
          taken, and every download is written to the audit log. Files are
          prepared in the background and kept under Downloads.
        </p>
      </PageHero>
      <State q={q} empty={q.data !== undefined && ready.length === 0} />
      {GROUPS.map(([key, label]) => {
        const here = all.filter((r) => r.group === key);
        if (here.length === 0) return null;
        return (
          <section key={key} className="space-y-3">
            <h2 className="text-lg font-semibold">{label}</h2>
            <ul className="space-y-3">
              {here.map((r) => (
                <Entry key={r.code} r={r} />
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}
