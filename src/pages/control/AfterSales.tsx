/** S-42: after-sales in one place, one tab per kind (R-21). */
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Download, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { saveBlob } from "@/lib/certificates";
import { ccApi, type AfterFilters, type AfterKind, type CcMe } from "@/lib/controlApi";
import { cn } from "@/lib/utils";
import { day, errorText, money } from "./fileFormat";
import { Person, Pick, Shown, State, Table } from "./fileParts";
import { AFTER_KINDS, AMOUNT_WORD, FILE_TAB, KIND_WORD, PARTY_WORD, STATE_WORD } from "./afterSalesWords";
import { PageHero } from "./PageHero";

const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={cn("rounded-md border px-3 py-1.5 text-sm hover:border-primary", on && "border-primary bg-primary/10")}
    >
      {children}
    </button>
  );
}

export default function AfterSales({ me }: { me: CcMe }) {
  // a party's file links here with ?party=<id>
  const [params, setParams] = useSearchParams();
  const party = params.get("party") ?? undefined;
  const [kind, setKind] = useState<AfterKind>("installments");
  const [state, setState] = useState<string | null>(null);
  const [f, setF] = useState<Omit<AfterFilters, "party">>({});
  const [error, setError] = useState<string | null>(null);
  const filters: AfterFilters = { ...f, party };
  const sum = useQuery({
    queryKey: ["cc", "after-sales", "summary", filters],
    queryFn: () => ccApi.afterSalesSummary(filters),
  });
  const list = useQuery({
    queryKey: ["cc", "after-sales", kind, state, filters],
    queryFn: () => ccApi.afterSales(kind, state, filters),
  });
  const d = list.data;
  const words = STATE_WORD[kind];
  const canDownload = me.areas.after_sales?.export === true;
  const opensFiles = (me.areas.parties?.access ?? "none") !== "none";
  const pickKind = (k: AfterKind) => {
    setKind(k);
    setState(null);
  };
  const download = async () => {
    setError(null);
    try {
      saveBlob(await ccApi.afterSalesCsv(kind, state, filters), `after-sales-${kind}.csv`);
    } catch (e) {
      setError(errorText(e));
    }
  };
  const states = d ? Object.keys(d.counts).sort((a, b) => (d.counts[b] ?? 0) - (d.counts[a] ?? 0)) : [];
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold">After-sales</h1>
          {canDownload && (
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" variant="outline" onClick={download}>
                <Download className="h-4 w-4 me-2" aria-hidden="true" />
                Download CSV
              </Button>
              {error && <span className="text-sm text-destructive">{error}</span>}
            </div>
          )}
        </div>
      </PageHero>

      <div className="flex flex-wrap items-end gap-3">
        <label className="space-y-1 text-sm">
          <span className="block text-muted-foreground">From</span>
          <Input type="date" value={f.start ?? ""} onChange={(e) => setF({ ...f, start: e.target.value || undefined })} />
        </label>
        <label className="space-y-1 text-sm">
          <span className="block text-muted-foreground">To</span>
          <Input type="date" value={f.end ?? ""} onChange={(e) => setF({ ...f, end: e.target.value || undefined })} />
        </label>
        <Pick
          id="after-property"
          label="Property"
          value={f.property}
          onChange={(v) => setF({ ...f, property: v })}
          options={(sum.data?.properties ?? []).map((p) => ({ value: p.id, label: p.title }))}
        />
        <label className="flex items-center gap-2 text-sm pb-2">
          <input
            type="checkbox"
            checked={f.includeTest === true}
            onChange={(e) => setF({ ...f, includeTest: e.target.checked })}
          />
          Show test data
        </label>
      </div>
      {party && (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-muted-foreground">Only the records of</span>
          <Person me={me} who={sum.data?.party ?? { id: party, name: null, email: null }} />
          <Button size="sm" variant="ghost" onClick={() => setParams({}, { replace: true })}>
            <X className="h-4 w-4 me-1" aria-hidden="true" />
            Everyone
          </Button>
        </div>
      )}
      <p className="text-xs text-muted-foreground">
        Without dates: all time. An installment is counted on its due date, a return on its payment, the rest on the day
        they were made. Balances are as they stand now.
      </p>

      <div className="flex flex-wrap gap-2" role="tablist">
        {AFTER_KINDS.map((k) => (
          <Chip key={k} on={kind === k} onClick={() => pickKind(k)}>
            {KIND_WORD[k]} <span className="text-muted-foreground">({sum.data?.kinds[k] ?? "…"})</span>
          </Chip>
        ))}
      </div>

      <State q={list} />
      {d && (
        <>
          <div className="flex flex-wrap gap-2">
            <Chip on={state === null} onClick={() => setState(null)}>
              All <span className="text-muted-foreground">({Object.values(d.counts).reduce((a, b) => a + b, 0)})</span>
            </Chip>
            {states.map((s) => (
              <Chip key={s} on={state === s} onClick={() => setState(s)}>
                {words[s] ?? s} <span className="text-muted-foreground">({d.counts[s]})</span>
              </Chip>
            ))}
          </div>
          {d.rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">Nothing here yet.</p>
          ) : (
            <>
              <Shown shown={d.rows.length} total={d.total} />
              <Table
                head={[
                  kind === "installments" ? "Due (UTC)" : kind === "balances" ? "Last movement (UTC)" : "Date (UTC)",
                  "Reference",
                  "State",
                  PARTY_WORD[d.party_is] ?? d.party_is,
                  ...(d.other_is ? [PARTY_WORD[d.other_is] ?? d.other_is] : []),
                  "Property",
                  "Units",
                  ...(d.amount_is ? [AMOUNT_WORD[d.amount_is] ?? d.amount_is] : []),
                  "",
                ]}
              >
                {d.rows.map((r) => (
                  <tr key={r.id} className={row}>
                    <td className={cell}>{day(r.at)}</td>
                    <td className={cell} translate="no" dir="ltr">
                      {r.ref ?? "—"}
                    </td>
                    <td className={cell}>{words[r.state] ?? r.state}</td>
                    <td className={cell}>
                      <Person me={me} who={r.party} />
                    </td>
                    {d.other_is && (
                      <td className={cell}>
                        <Person me={me} who={r.other} />
                      </td>
                    )}
                    <td className={cell}>
                      {r.property_id ? (
                        <Link to={`/control-center/properties/${r.property_id}`} className="hover:underline">
                          <bdi translate="no">{r.property ?? r.property_id}</bdi>
                        </Link>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className={cell}>{r.units ?? "—"}</td>
                    {d.amount_is && (
                      <td className={cell}>{r.amount !== null ? <span dir="ltr">{money(r.amount, "USD")}</span> : "—"}</td>
                    )}
                    <td className={cell}>
                      {opensFiles && (r.party ?? r.other) && (
                        <Link
                          to={`/control-center/investors/${(r.party ?? r.other)?.id}${FILE_TAB[kind] === "overview" ? "" : `?tab=${FILE_TAB[kind]}`}`}
                          className="text-primary hover:underline"
                        >
                          Open the record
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
