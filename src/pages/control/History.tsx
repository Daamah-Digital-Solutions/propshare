/** S-52 (P5-8): a list as it was at the end of a month: holdings, wallet balances or overdue
 * installments. A month kept by the month-end snapshot (DF-17) is read from it; a month before
 * the first snapshot is rebuilt from the ledger where the records allow it (holdings, balances)
 * and is "not available" where they do not (arrears), never 0. R-29 is the download. */
import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { saveBlob } from "@/lib/certificates";
import { ApiError } from "@/lib/api";
import {
  ccApi,
  EXPORT_QUEUED,
  type CcArea,
  type HistoryKind,
} from "@/lib/controlApi";
import { day, errorText, lastMonth, usd } from "./fileFormat";
import { State } from "./fileParts";
import { PageHero } from "./PageHero";

const KINDS: { kind: HistoryKind; label: string; area: CcArea }[] = [
  { kind: "holdings", label: "Holdings", area: "after_sales" },
  { kind: "wallets", label: "Wallet balances", area: "finance" },
  { kind: "arrears", label: "Overdue installments", area: "after_sales" },
];

const TOTALS: Record<string, string> = {
  members: "Members",
  units: "Units",
  value: "Value (USD)",
  amount: "Amount (USD)",
  installments: "Installments",
};
const MONEY = new Set(["value", "amount"]);
// the columns that hold amounts (shown as money) and numbers (left to right)
const AMOUNT = /\(USD\)$/;

const cell = "px-3 py-2 align-top text-start";
const th = "px-3 py-2 align-top text-start font-medium";

function Source({
  source,
  takenAt,
  late,
  firstSnapshot,
}: {
  source: "snapshot" | "ledger" | null;
  takenAt: string | null;
  late: boolean;
  firstSnapshot: string | null;
}) {
  if (source === "snapshot")
    return (
      <div className="space-y-1 text-sm">
        <p>
          <span className="rounded bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-900">
            Month-end snapshot
          </span>{" "}
          <span className="text-muted-foreground">Taken</span>{" "}
          <span dir="ltr">{day(takenAt)}</span>
        </p>
        {late && (
          <p className="text-xs text-amber-800">
            Taken more than a day after the month end: overdue installments read
            as they were when it was taken.
          </p>
        )}
      </div>
    );
  if (source === "ledger")
    return (
      <p className="text-sm">
        <span className="rounded bg-sky-100 px-2 py-0.5 text-xs font-medium text-sky-900">
          Rebuilt from the ledger
        </span>{" "}
        <span className="text-muted-foreground">
          No snapshot was kept for this month.
        </span>
      </p>
    );
  return (
    <div className="space-y-1 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm">
      <span className="inline-block rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900">
        Not available
      </span>
      <p className="text-muted-foreground">
        Overdue installments cannot be rebuilt for a month with no snapshot: the
        state of an installment at a past date is not recorded.
      </p>
      {firstSnapshot && (
        <p className="text-muted-foreground">
          <span>The first snapshot</span>{" "}
          <span dir="ltr">{firstSnapshot.slice(0, 7)}</span>
        </p>
      )}
    </div>
  );
}

export default function History() {
  const { data: me } = useQuery({
    queryKey: ["cc", "me"],
    queryFn: ccApi.me,
    retry: false,
  });
  const kinds = KINDS.filter(
    (k) => (me?.areas[k.area]?.access ?? "none") !== "none",
  );
  const [chosen, setKind] = useState<HistoryKind | null>(null);
  const kind = chosen ?? kinds[0]?.kind ?? "holdings";
  const latest = lastMonth();
  const [month, setMonth] = useState(latest);
  const [withTest, setWithTest] = useState(false);
  const params = { kind, as_of: month, include_test: withTest };
  const q = useQuery({
    queryKey: ["cc", "history", params],
    queryFn: () => ccApi.history(params),
    enabled: me !== undefined && kinds.length > 0,
  });
  const page = q.data;
  const download = async () => {
    try {
      saveBlob(await ccApi.historyCsv(params), `${kind}-${month}.csv`);
    } catch (e) {
      if (!(e instanceof ApiError && e.code === EXPORT_QUEUED))
        toast.error(errorText(e));
    }
  };
  const area = KINDS.find((k) => k.kind === kind)?.area;
  const exports = !!area && !!me?.areas[area]?.export;

  return (
    <div className="space-y-6">
      <PageHero>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-2xl font-semibold">As at a month end</h1>
          {exports && (
            <Button
              variant="outline"
              size="sm"
              className="ms-auto"
              onClick={download}
              disabled={!page || page.source === null}
            >
              Download (R-29)
            </Button>
          )}
        </div>
        <p className="text-sm text-muted-foreground">
          Holdings, wallet balances and overdue installments as they were at the
          end of a month. Each month is kept right after it ends; a month before
          the first snapshot is rebuilt from the ledger where the records allow
          it.
        </p>
      </PageHero>

      <div className="flex flex-wrap items-end gap-4">
        <div role="tablist" className="flex gap-1">
          {kinds.map((k) => (
            <button
              key={k.kind}
              role="tab"
              aria-selected={kind === k.kind}
              className={`rounded-md border px-3 py-1.5 text-sm ${kind === k.kind ? "bg-primary text-primary-foreground" : "bg-background"}`}
              onClick={() => setKind(k.kind)}
            >
              {k.label}
            </button>
          ))}
        </div>
        <label className="space-y-1 text-sm">
          <span className="block text-muted-foreground">Month</span>
          <input
            type="month"
            className="rounded-md border px-2 py-1"
            dir="ltr"
            value={month}
            max={latest}
            onChange={(e) => setMonth(e.target.value || latest)}
          />
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={withTest}
            onChange={(e) => setWithTest(e.target.checked)}
          />
          <span>Show test data</span>
        </label>
      </div>

      {me && kinds.length === 0 && (
        <p className="text-sm text-muted-foreground">
          Your role does not open these lists.
        </p>
      )}
      <State q={q} />
      {page && (
        <div className="space-y-4">
          <Source
            source={page.source}
            takenAt={page.taken_at}
            late={page.taken_late}
            firstSnapshot={page.first_snapshot}
          />
          {page.totals && (
            <div className="flex flex-wrap gap-3">
              {Object.entries(page.totals).map(([k, v]) => (
                <div key={k} className="min-w-32 rounded-lg border px-3 py-2">
                  <div className="text-xs text-muted-foreground">
                    {TOTALS[k] ?? k}
                  </div>
                  <div className="text-lg font-semibold" dir="ltr">
                    {MONEY.has(k) ? usd(String(v)) : Number(v).toLocaleString()}
                  </div>
                </div>
              ))}
            </div>
          )}
          {page.total === 0 && (
            <p className="text-sm text-muted-foreground">
              Nothing at the end of this month.
            </p>
          )}
          {page.total !== null && page.total > page.rows.length && (
            <p className="text-xs text-muted-foreground">
              <span>The first rows shown</span>{" "}
              <span dir="ltr">
                ({page.rows.length} / {page.total})
              </span>
            </p>
          )}
          {page.rows.length > 0 && (
            <div className="overflow-x-auto rounded-lg border">
              <table className="w-full text-sm">
                <thead className="bg-muted/50">
                  <tr>
                    {page.header.map((h) => (
                      <th key={h} className={th}>
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {page.rows.map((r, i) => (
                    <tr key={i} className="border-t">
                      {r.map((v, j) => (
                        <td key={j} className={cell}>
                          {j === 0 && page.opens_file ? (
                            <Link
                              className="font-mono text-xs text-primary underline"
                              dir="ltr"
                              to={`/control-center/investors/${v}`}
                            >
                              {String(v).slice(0, 8)}
                            </Link>
                          ) : j === 0 ? (
                            <span className="font-mono text-xs" dir="ltr">
                              {String(v).slice(0, 8)}
                            </span>
                          ) : AMOUNT.test(page.header[j]) && v !== "" ? (
                            <span dir="ltr">{usd(String(v))}</span>
                          ) : typeof v === "number" ? (
                            <span dir="ltr">{v.toLocaleString()}</span>
                          ) : (
                            <span translate={j <= 2 ? "no" : undefined}>
                              {v === "" ? "—" : v}
                            </span>
                          )}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {page.months.length > 0 && (
            <div className="space-y-2">
              <h2 className="text-lg font-semibold">Months kept</h2>
              <p className="text-xs text-muted-foreground">
                The rows kept each month, test data included.
              </p>
              <div className="overflow-x-auto rounded-lg border">
                <table className="w-full text-sm">
                  <thead className="bg-muted/50">
                    <tr>
                      <th className={th}>Month</th>
                      <th className={th}>Taken</th>
                      <th className={th}>Holdings</th>
                      <th className={th}>Wallet balances</th>
                      <th className={th}>Overdue installments</th>
                    </tr>
                  </thead>
                  <tbody>
                    {page.months.map((m) => (
                      <tr key={m.as_of} className="border-t">
                        <td className={cell}>
                          <button
                            className="text-primary underline"
                            dir="ltr"
                            onClick={() => setMonth(m.as_of.slice(0, 7))}
                          >
                            {m.as_of.slice(0, 7)}
                          </button>
                        </td>
                        <td className={cell}>
                          <span dir="ltr">{day(m.taken_at)}</span>
                        </td>
                        <td className={cell}>
                          <span dir="ltr">{m.holdings}</span>
                        </td>
                        <td className={cell}>
                          <span dir="ltr">{m.balances}</span>
                        </td>
                        <td className={cell}>
                          <span dir="ltr">{m.arrears}</span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
