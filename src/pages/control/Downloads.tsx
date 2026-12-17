/** S-49 (P5-1): the files a person asked to be prepared in the background, and their state. */
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { BadgeCheck, Download, FileSpreadsheet } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ccApi, type ExportFormat, type ExportJob } from "@/lib/controlApi";
import { saveBlob } from "@/lib/certificates";
import { errorText, plainDate } from "./fileFormat";
import { State, Table } from "./fileParts";
import { PageHero } from "./PageHero";

const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";

/** The list a download came from, by the start of its address. */
const LISTS: [string, string][] = [
  ["investors/", "Investor file"],
  ["investors", "Investors"],
  ["brokers/", "Broker statement"],
  ["brokers", "Brokers"],
  ["properties/", "Property file"],
  ["properties", "Properties"],
  ["secondary/trades", "Secondary market trades"],
  ["liquidity/requests", "Liquidity requests"],
  ["providers/", "Liquidity provider statement"],
  ["after-sales", "After-sales"],
  ["certificates", "Certificates"],
  ["payments", "Payments"],
  ["wallets", "Wallets"],
  ["bank/withdrawals", "Withdrawals"],
  ["reconciliation/lines", "Bank statement lines"],
  ["verification", "Identity verification"],
  ["support/requests", "Requests and support"],
  ["support/exceptions", "Exceptions"],
  ["audit", "Audit log"],
  ["money/revenue", "Platform revenue"],
  ["money/balances", "Client money and the parties' dues"],
  ["listers/sales", "Developer and owner sales"],
  ["kpis/", "Executive dashboard records"],
  ["executive-summary", "Executive summary"],
  ["funding-pack/internal", "Funding pack (internal)"],
  ["funding-pack/external", "Funding pack (external)"],
];

const FORMAT: Record<ExportJob["format"], string> = {
  csv: "CSV",
  xlsx: "Excel",
  pdf: "PDF",
};

const listName = (key: string) =>
  LISTS.find(([start]) => key.startsWith(start))?.[1] ?? key;

const STATUS: Record<ExportJob["status"], string> = {
  queued: "Waiting its turn",
  running: "Being prepared",
  done: "Ready",
  failed: "Failed",
  expired: "Deleted after its days",
};

const STATUS_TONE: Record<ExportJob["status"], string> = {
  queued: "text-muted-foreground",
  running: "text-muted-foreground",
  done: "text-emerald-600",
  failed: "text-destructive",
  expired: "text-muted-foreground",
};

const when = (iso: string | null) =>
  iso
    ? plainDate(
        new Date(iso).toLocaleString(undefined, {
          dateStyle: "medium",
          timeStyle: "short",
        }),
      )
    : "—";

const size = (n: number | null) => {
  if (n === null) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
};

export default function Downloads() {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ["cc", "exports"],
    queryFn: () => ccApi.exports(),
    // while a file is being prepared, look again every few seconds
    refetchInterval: (query) =>
      query.state.data?.rows.some(
        (j) => j.status === "queued" || j.status === "running",
      )
        ? 4000
        : false,
  });
  const rows = q.data?.rows ?? [];

  const get = async (j: ExportJob) => {
    setError(null);
    try {
      saveBlob(
        await ccApi.exportFile(j.id),
        j.file_name ?? `${j.id}.${j.format}`,
      );
    } catch (e) {
      setError(errorText(e));
      void qc.invalidateQueries({ queryKey: ["cc", "exports"] });
    }
  };
  const navigate = useNavigate();
  const [approving, setApproving] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [sending, setSending] = useState(false);
  const approve = async (j: ExportJob) => {
    if (sending) return;
    setError(null);
    setSending(true);
    try {
      await ccApi.approveExport(j.id, note.trim());
      setApproving(null);
      setNote("");
      toast.success("The report is approved and kept for good.", {
        action: {
          label: "Approved reports",
          onClick: () => navigate("/control-center/archive"),
        },
      });
      await qc.invalidateQueries({ queryKey: ["cc", "exports"] });
      await qc.invalidateQueries({ queryKey: ["cc", "archive"] });
    } catch (e) {
      setError(errorText(e));
    } finally {
      setSending(false);
    }
  };
  const again = async (j: ExportJob, format: ExportFormat) => {
    setError(null);
    try {
      // the same filters, records and columns as the first time
      await ccApi.exportAgain(j.id, format);
      await qc.invalidateQueries({ queryKey: ["cc", "exports"] });
    } catch (e) {
      setError(errorText(e));
    }
  };

  return (
    <div className="space-y-6">
      <PageHero>
        <h1 className="text-2xl font-semibold">Downloads</h1>
        <p className="text-sm text-muted-foreground">
          A list too long to download at once is prepared here in the background,
          with the same filters and what your role may see. You can keep working
          meanwhile. Only you can download your files.
        </p>
      </PageHero>
      {q.data && (
        <p className="text-xs text-muted-foreground">
          <span>Files are deleted after this many days:</span>{" "}
          <span dir="ltr">{q.data.keep_days}</span>
        </p>
      )}
      {error && <p className="text-sm text-destructive">{error}</p>}
      <State q={q} empty={q.data !== undefined && rows.length === 0} />
      {rows.length > 0 && (
        <Table
          head={[
            "Which list",
            "Asked for",
            "State",
            "Rows",
            "Size",
            "Kept until",
            "",
          ]}
        >
          {rows.map((j) => (
            <tr key={j.id} className={row}>
              <td className={cell}>
                <div>{listName(j.list)}</div>
                <div className="text-xs text-muted-foreground">
                  <span dir="ltr">{FORMAT[j.format]}</span>
                  {j.columns.length > 0 && (
                    <>
                      {" · "}
                      <span>Chosen columns:</span>{" "}
                      <span dir="ltr">{j.columns.length}</span>
                    </>
                  )}
                  {j.picked > 0 && (
                    <>
                      {" · "}
                      <span>Chosen records:</span>{" "}
                      <span dir="ltr">{j.picked}</span>
                    </>
                  )}
                  {j.built && (
                    <>
                      {" · "}
                      <span>Built in the report builder</span>
                      {j.built.name && (
                        <>
                          {": "}
                          <span dir="auto" translate="no">
                            {j.built.name}
                          </span>
                        </>
                      )}
                    </>
                  )}
                </div>
              </td>
              <td className={`${cell} min-w-32`}>{when(j.created_at)}</td>
              <td className={`${cell} min-w-48`}>
                <span className={STATUS_TONE[j.status]}>
                  {STATUS[j.status]}
                </span>
                {j.status === "failed" && j.error && (
                  <div className="text-xs text-destructive">{j.error}</div>
                )}
              </td>
              <td className={`${cell} whitespace-nowrap`}>
                <span dir="ltr">
                  {j.rows === null ? "—" : j.rows.toLocaleString()}
                </span>
              </td>
              <td className={`${cell} whitespace-nowrap`}>
                <span dir="ltr">{size(j.file_bytes)}</span>
              </td>
              <td className={`${cell} min-w-32`}>{when(j.expires_at)}</td>
              <td className={`${cell} whitespace-nowrap`}>
                {j.status === "done" && (
                  <Button size="sm" variant="outline" onClick={() => get(j)}>
                    <Download className="h-4 w-4 me-2" aria-hidden="true" />
                    Download
                  </Button>
                )}
                {j.status === "done" && j.format === "csv" && (
                  <Button
                    size="sm"
                    variant="ghost"
                    className="ms-2"
                    onClick={() => again(j, "xlsx")}
                  >
                    <FileSpreadsheet
                      className="h-4 w-4 me-2"
                      aria-hidden="true"
                    />
                    Also as Excel
                  </Button>
                )}
                {j.approved && (
                  <Link
                    className="ms-2 inline-flex items-center text-xs text-emerald-800 underline"
                    to="/control-center/archive"
                  >
                    <BadgeCheck className="h-4 w-4 me-1" aria-hidden="true" />
                    Approved
                  </Link>
                )}
                {j.status === "done" && !j.approved && j.may_approve && approving !== j.id && (
                  <Button
                    size="sm"
                    variant="ghost"
                    className="ms-2"
                    onClick={() => {
                      setApproving(j.id);
                      setNote("");
                    }}
                  >
                    Approve
                  </Button>
                )}
                {approving === j.id && (
                  <div className="mt-2 max-w-sm space-y-2 whitespace-normal">
                    <label className="block space-y-1 text-xs">
                      <span className="block text-muted-foreground">
                        What this report supports (a decision, a report to the
                        board)
                      </span>
                      <textarea
                        className="w-full rounded-md border px-2 py-1 text-sm"
                        rows={2}
                        maxLength={1000}
                        value={note}
                        onChange={(e) => setNote(e.target.value)}
                      />
                    </label>
                    <div className="flex gap-2">
                      <Button
                        size="sm"
                        disabled={!note.trim() || sending}
                        onClick={() => approve(j)}
                      >
                        Approve and keep
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setApproving(null)}
                      >
                        Cancel
                      </Button>
                    </div>
                  </div>
                )}
                {(j.status === "failed" || j.status === "expired") && (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => again(j, j.format)}
                  >
                    Prepare again
                  </Button>
                )}
              </td>
            </tr>
          ))}
        </Table>
      )}
    </div>
  );
}
