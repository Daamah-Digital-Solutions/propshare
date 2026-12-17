/** S-51 (P5-7): data quality. The checks of the areas a person views, each with how many
 * records it finds now, a week and a month ago (a count not kept then is "not available",
 * never 0), the reports its field feeds, and its corrections. A record is corrected where it is
 * kept (its file, its desk); here the correction is recorded and shows as in effect once the
 * check no longer finds the record. R-24 is the download. */
import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { saveBlob } from "@/lib/certificates";
import { ApiError } from "@/lib/api";
import {
  ccApi,
  EXPORT_QUEUED,
  type QualityCheckRow,
  type QualityKind,
  type QualityRecord,
} from "@/lib/controlApi";
import { errorText } from "./fileFormat";
import { State } from "./fileParts";
import { PageHero } from "./PageHero";

const KIND: Record<QualityKind, string> = {
  missing: "Missing field",
  duplicate: "Duplicate",
  unlinked: "Not linked",
};
const KIND_STYLE: Record<QualityKind, string> = {
  missing: "bg-amber-100 text-amber-900",
  duplicate: "bg-violet-100 text-violet-900",
  unlinked: "bg-sky-100 text-sky-900",
};

const cell = "px-3 py-2 align-top text-start";
const code = "font-mono text-xs";

function Past({ n }: { n: number | null }) {
  return n === null ? (
    <span className="text-xs text-muted-foreground">Not available</span>
  ) : (
    <span dir="ltr">{n}</span>
  );
}

/** Where the record is corrected. */
function FixLink({
  fix,
  r,
  opens,
}: {
  fix: string;
  r: QualityRecord;
  opens: boolean;
}) {
  if (!opens && (fix === "investor" || fix === "property")) return null;
  if (fix === "investor" && r.person)
    return (
      <Link
        className="text-primary underline"
        to={`/control-center/investors/${r.person.id}`}
      >
        Open the file
      </Link>
    );
  if (fix === "property" && r.property)
    return (
      <Link
        className="text-primary underline"
        to={`/control-center/properties/${r.property.id}`}
      >
        Open the file
      </Link>
    );
  if (fix === "certificates")
    return (
      <Link
        className="text-primary underline"
        to="/control-center/certificates"
      >
        Certificates
      </Link>
    );
  if (fix === "reconciliation")
    return (
      <Link
        className="text-primary underline"
        to="/control-center/reconciliation"
      >
        Bank reconciliation
      </Link>
    );
  return null;
}

function CorrectionForm({
  checkKey,
  record,
  onDone,
}: {
  checkKey: string;
  record: QualityRecord;
  onDone: () => void;
}) {
  const [before, setBefore] = useState("");
  const [after, setAfter] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      const c = await ccApi.recordCorrection(checkKey, {
        record_id: record.record_id,
        before: before || undefined,
        after: after || undefined,
        reason,
      });
      toast.success(c.fixed_at ? "Recorded: already in effect" : "Recorded");
      onDone();
    } catch (e) {
      toast.error(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  const input = "w-full rounded-md border bg-background px-2 py-1 text-sm";
  return (
    <div className="grid gap-2 rounded-md border bg-muted/30 p-3 sm:grid-cols-3">
      <label className="text-xs">
        Value before
        <input
          className={input}
          value={before}
          onChange={(e) => setBefore(e.target.value)}
          maxLength={500}
        />
      </label>
      <label className="text-xs">
        Value after
        <input
          className={input}
          value={after}
          onChange={(e) => setAfter(e.target.value)}
          maxLength={500}
        />
      </label>
      <label className="text-xs sm:col-span-3">
        What was corrected and why
        <textarea
          className={input}
          rows={2}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          maxLength={1000}
        />
      </label>
      <div className="sm:col-span-3">
        <Button size="sm" disabled={busy || !reason.trim()} onClick={save}>
          Record the correction
        </Button>
      </div>
    </div>
  );
}

function Records({ check }: { check: QualityCheckRow }) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["cc", "quality", check.key],
    queryFn: () => ccApi.qualityRecords(check.key),
  });
  const [open, setOpen] = useState<string | null>(null);
  const data = q.data;
  const refresh = () => {
    setOpen(null);
    qc.invalidateQueries({ queryKey: ["cc", "quality"] });
  };
  return (
    <div className="space-y-2 border-t px-3 py-3">
      <State q={q} empty={data?.total === 0} />
      {data && data.total > data.shown && (
        <p className="text-xs text-muted-foreground">
          <span>The newest shown</span>{" "}
          <span dir="ltr">
            ({data.shown} / {data.total})
          </span>
        </p>
      )}
      {data && data.rows.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-xs text-muted-foreground">
              <tr>
                <th className={cell}>Record</th>
                <th className={cell}>Detail</th>
                <th className={cell}>Corrections</th>
                <th className={cell}>Correct it</th>
              </tr>
            </thead>
            <tbody>
              {data.rows.map((r) => (
                <tr key={r.record_id} className="border-t">
                  <td className={`${cell} min-w-48`}>
                    {r.person && (
                      <div>
                        <div>{r.person.name ?? "—"}</div>
                        <div
                          className="text-xs text-muted-foreground"
                          dir="ltr"
                        >
                          {r.person.email}
                        </div>
                      </div>
                    )}
                    {r.property && (
                      <div className="font-medium">
                        {r.property.title ?? "—"}
                      </div>
                    )}
                    {!r.person && !r.property && (
                      <span className={code} dir="ltr">
                        {r.record_id}
                      </span>
                    )}
                  </td>
                  <td className={cell}>
                    {r.detail ? (
                      <span dir="ltr" translate="no">
                        {r.detail}
                      </span>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className={`${cell} min-w-56`}>
                    {r.corrections.length === 0
                      ? "—"
                      : r.corrections.map((c) => (
                          <div key={c.id} className="text-xs">
                            <span
                              className={
                                c.fixed_at
                                  ? "text-emerald-700"
                                  : "text-amber-700"
                              }
                            >
                              {c.fixed_at ? "In effect" : "Still flagged"}
                            </span>
                            {": "}
                            {c.reason}
                          </div>
                        ))}
                  </td>
                  <td className={`${cell} min-w-40 space-y-1`}>
                    <FixLink fix={check.fix} r={r} opens={data.opens_file} />
                    {data.can_record && (
                      <div>
                        <button
                          className="text-xs text-primary underline"
                          onClick={() =>
                            setOpen(open === r.record_id ? null : r.record_id)
                          }
                        >
                          Record a correction
                        </button>
                      </div>
                    )}
                    {open === r.record_id && (
                      <CorrectionForm
                        checkKey={check.key}
                        record={r}
                        onDone={refresh}
                      />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function Corrections() {
  const q = useQuery({
    queryKey: ["cc", "quality", "corrections"],
    queryFn: ccApi.qualityCorrections,
  });
  return (
    <div className="space-y-2">
      <State q={q} empty={q.data?.rows.length === 0} />
      {q.data && q.data.rows.length > 0 && (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-xs text-muted-foreground">
              <tr>
                <th className={cell}>Check</th>
                <th className={cell}>Field</th>
                <th className={cell}>Before</th>
                <th className={cell}>After</th>
                <th className={cell}>What was corrected and why</th>
                <th className={cell}>Reports affected</th>
                <th className={cell}>By</th>
                <th className={cell}>State</th>
              </tr>
            </thead>
            <tbody>
              {q.data.rows.map((c) => (
                <tr key={c.id} className="border-t">
                  <td className={`${cell} min-w-48`}>
                    <div className={code} dir="ltr">
                      {c.check}
                    </div>
                    <div>{c.label}</div>
                  </td>
                  <td className={cell}>
                    <span className={code} dir="ltr" translate="no">
                      {c.field}
                    </span>
                  </td>
                  <td className={cell}>
                    <span dir="ltr">{c.before ?? "—"}</span>
                  </td>
                  <td className={cell}>
                    <span dir="ltr">{c.after ?? "—"}</span>
                  </td>
                  <td className={`${cell} min-w-56`}>{c.reason}</td>
                  <td className={`${cell} whitespace-nowrap`}>
                    <span dir="ltr">{c.reports.join(" · ") || "—"}</span>
                  </td>
                  <td className={cell}>
                    <span dir="ltr">{c.by ?? "—"}</span>
                  </td>
                  <td className={cell}>
                    {c.fixed_at ? (
                      <span className="text-emerald-700">In effect</span>
                    ) : (
                      <span className="text-amber-700">Still flagged</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export default function Quality() {
  const q = useQuery({ queryKey: ["cc", "quality"], queryFn: ccApi.quality });
  const [tab, setTab] = useState<"checks" | "corrections">("checks");
  const [shown, setShown] = useState<string | null>(null);
  const download = async () => {
    try {
      saveBlob(await ccApi.qualityCsv(), "data-quality.csv");
    } catch (e) {
      if (!(e instanceof ApiError && e.code === EXPORT_QUEUED))
        toast.error(errorText(e));
    }
  };
  const checks = q.data?.checks ?? [];
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-2xl font-semibold">Data quality</h1>
          <Button
            variant="outline"
            size="sm"
            className="ms-auto"
            onClick={download}
          >
            Download (R-24)
          </Button>
        </div>
        <p className="text-sm text-muted-foreground">
          Missing fields, duplicate records and records not linked to the event
          behind them, with how many each check finds now, a week and a month ago.
          Correct a record in its file, then record the correction here: it shows
          as in effect once the check no longer finds the record. Test data is
          left out.
        </p>
      </PageHero>
      <div role="tablist" className="flex gap-1">
        {(["checks", "corrections"] as const).map((t) => (
          <button
            key={t}
            role="tab"
            aria-selected={tab === t}
            className={`rounded-md border px-3 py-1.5 text-sm ${tab === t ? "bg-primary text-primary-foreground" : "bg-background"}`}
            onClick={() => setTab(t)}
          >
            {t === "checks" ? "Checks" : "Corrections"}
          </button>
        ))}
      </div>
      {tab === "corrections" ? (
        <Corrections />
      ) : (
        <>
          <State q={q} empty={q.data !== undefined && checks.length === 0} />
          <div className="space-y-2">
            {checks.map((c) => (
              <div key={c.key} className="rounded-lg border">
                <button
                  className="flex w-full flex-wrap items-start gap-3 px-3 py-3 text-start"
                  aria-expanded={shown === c.key}
                  onClick={() => setShown(shown === c.key ? null : c.key)}
                >
                  <span className={code} dir="ltr">
                    {c.key}
                  </span>
                  <span
                    className={`rounded px-2 py-0.5 text-xs font-medium ${KIND_STYLE[c.kind]}`}
                  >
                    {KIND[c.kind]}
                  </span>
                  <span className="min-w-56 flex-1">
                    <span className="block font-medium">{c.label}</span>
                    <span className="block text-xs text-muted-foreground">
                      {c.meaning}
                    </span>
                    <span
                      className={code + " block text-muted-foreground"}
                      dir="ltr"
                      translate="no"
                    >
                      {c.field}
                    </span>
                  </span>
                  <span className="grid grid-cols-3 gap-4 text-center text-sm">
                    <span>
                      <span className="block text-xs text-muted-foreground">
                        Now
                      </span>
                      <span
                        className={`block text-lg font-semibold ${c.count ? "" : "text-emerald-700"}`}
                        dir="ltr"
                      >
                        {c.count}
                      </span>
                    </span>
                    <span>
                      <span className="block text-xs text-muted-foreground">
                        A week ago
                      </span>
                      <Past n={c.week_ago} />
                    </span>
                    <span>
                      <span className="block text-xs text-muted-foreground">
                        A month ago
                      </span>
                      <Past n={c.month_ago} />
                    </span>
                  </span>
                  <span className="w-full text-xs text-muted-foreground sm:w-auto">
                    <span>Corrections</span>{" "}
                    <span dir="ltr">
                      {c.fixed}/{c.corrections}
                    </span>
                    {c.reports.length > 0 && (
                      <>
                        {" · "}
                        <span>Reports affected</span>{" "}
                        <span dir="ltr">{c.reports.join(" · ")}</span>
                      </>
                    )}
                  </span>
                </button>
                {shown === c.key && <Records check={c} />}
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
