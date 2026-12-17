/** S-53 (P5-9): approved reports. A file approved from Downloads is kept for good, with the
 * file's hash (it is checked on every download), a fingerprint of its figures, who approved it,
 * when and for what; the data corrections recorded after it that touch its figures; and a
 * "run again and compare" that says whether the same report still gives the same figures. */
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { saveBlob } from "@/lib/certificates";
import { ccApi, type ArchiveRun } from "@/lib/controlApi";
import { day, errorText } from "./fileFormat";
import { State } from "./fileParts";
import { TITLE } from "./reportWords";
import { PageHero } from "./PageHero";

const FORMAT: Record<ArchiveRun["format"], string> = {
  csv: "CSV",
  xlsx: "Excel",
  pdf: "PDF",
};

function Check({ r }: { r: ArchiveRun }) {
  if (r.check_same === null)
    return <span className="text-xs text-muted-foreground">Not run yet</span>;
  return (
    <div className="space-y-0.5 text-xs">
      {r.check_same ? (
        <span className="rounded bg-emerald-100 px-2 py-0.5 font-medium text-emerald-900">
          Same figures
        </span>
      ) : (
        <span className="rounded bg-amber-100 px-2 py-0.5 font-medium text-amber-900">
          The figures differ from the approved copy
        </span>
      )}
      {r.check_same && r.check_exact === false && (
        <div className="text-muted-foreground">
          Names or other text have changed since the approval.
        </div>
      )}
      <div className="text-muted-foreground">
        <span dir="ltr">{day(r.checked_at)}</span>
        {r.check_rows !== null && (
          <>
            {" · "}
            <span>Rows now</span> <span dir="ltr">{r.check_rows}</span>
          </>
        )}
      </div>
    </div>
  );
}

function Corrections({ r }: { r: ArchiveRun }) {
  if (r.corrections.length === 0)
    return (
      <span className="text-xs text-muted-foreground">None recorded since</span>
    );
  return (
    <ul className="space-y-1 text-xs">
      {r.corrections.map((c, i) => (
        <li key={i}>
          <span className="font-mono" dir="ltr">
            {c.check_key}
          </span>{" "}
          <span>{c.label}</span>
          <div className="text-muted-foreground">
            <span dir="ltr">{day(c.corrected_at)}</span>
            {" · "}
            <span translate="no" dir="auto">
              {c.reason}
            </span>
            {" · "}
            {c.fixed_at ? <span>In effect</span> : <span>Still flagged</span>}
          </div>
        </li>
      ))}
    </ul>
  );
}

export default function Archive() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["cc", "archive"], queryFn: ccApi.archive });
  const [busy, setBusy] = useState<string | null>(null);
  const rows = q.data?.rows ?? [];

  const get = async (r: ArchiveRun) => {
    try {
      saveBlob(await ccApi.archiveFile(r.id), r.file_name);
    } catch (e) {
      toast.error(errorText(e));
    }
  };
  const check = async (r: ArchiveRun) => {
    setBusy(r.id);
    try {
      const res = await ccApi.archiveCheck(r.id);
      if (res.same) toast.success("The report gives the same figures today.");
      else toast.warning("The figures differ from the approved copy.");
      await qc.invalidateQueries({ queryKey: ["cc", "archive"] });
    } catch (e) {
      toast.error(errorText(e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-6">
      <PageHero>
        <h1 className="text-2xl font-semibold">Approved reports</h1>
        <p className="text-sm text-muted-foreground">
          A report approved from Downloads is kept here for good, with its date,
          who approved it and what it supports, so the figures a decision rested
          on can always be found. Each copy is checked against its hash when
          downloaded, and the data corrections recorded after it are listed with
          it.
        </p>
        <p className="text-sm text-muted-foreground">
          Run again, a report reads the same period or month it covered. A month
          kept at its end gives the same figures; a list read live (balances, days
          late, open tickets) moves with time.
        </p>
      </PageHero>
      <State q={q} empty={q.data !== undefined && rows.length === 0} />
      <div className="space-y-3">
        {rows.map((r) => (
          <div key={r.id} className="space-y-3 rounded-lg border p-4">
            <div className="flex flex-wrap items-start gap-3">
              <div className="min-w-64 flex-1 space-y-1">
                <div className="font-medium">
                  {r.code && (
                    <span className="me-2 font-mono text-xs" dir="ltr">
                      {r.code}
                    </span>
                  )}
                  <span>{(r.code && TITLE[r.code]) || r.title}</span>
                </div>
                {r.code && TITLE[r.code] && (
                  <div className="text-sm" dir="auto">
                    {r.title}
                  </div>
                )}
                <div className="text-xs text-muted-foreground" dir="ltr">
                  {r.filters}
                </div>
                <p className="text-sm" dir="auto" translate="no">
                  {r.note}
                </p>
              </div>
              <div className="flex gap-2">
                <Button size="sm" variant="outline" onClick={() => get(r)}>
                  Download
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy === r.id}
                  onClick={() => check(r)}
                >
                  Run again and compare
                </Button>
              </div>
            </div>
            <dl className="grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <dt className="text-xs text-muted-foreground">Approved by</dt>
                <dd>
                  <span dir="ltr" translate="no">
                    {r.approved_by ?? "—"}
                  </span>
                  <div className="text-xs text-muted-foreground" dir="ltr">
                    {day(r.approved_at)}
                  </div>
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">File</dt>
                <dd>
                  <span dir="ltr">{FORMAT[r.format]}</span>
                  {" · "}
                  <span>Rows</span> <span dir="ltr">{r.rows}</span>
                  <div
                    className="font-mono text-xs text-muted-foreground"
                    dir="ltr"
                    title={r.sha256}
                  >
                    SHA-256 {r.sha256.slice(0, 16)}
                  </div>
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">
                  Run again and compare
                </dt>
                <dd>
                  <Check r={r} />
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">
                  Corrections recorded since
                </dt>
                <dd>
                  <Corrections r={r} />
                </dd>
              </div>
            </dl>
          </div>
        ))}
      </div>
    </div>
  );
}
