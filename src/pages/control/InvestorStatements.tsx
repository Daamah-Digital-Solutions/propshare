/**
 * S-12 (P3-4): the investor's own statements, downloaded from their file. Shown to a role that
 * downloads from the investor file and sees personal data (a statement names the investor);
 * the wallet and withdrawal statements also need finance. The server checks all of it again
 * and logs every download.
 */
import { useState } from "react";
import { Download } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { saveBlob } from "@/lib/certificates";
import { ccApi, type CcMe, type InvestorPlan, type StatementKind } from "@/lib/controlApi";
import { errorText, useTab } from "./fileFormat";

const KINDS: { kind: StatementKind; label: string; finance: boolean; formats: string[] }[] = [
  { kind: "units", label: "Unit statement", finance: false, formats: ["pdf", "xlsx"] },
  { kind: "installments", label: "Installment plan", finance: false, formats: ["pdf", "xlsx"] },
  { kind: "wallet", label: "Wallet statement", finance: true, formats: ["pdf", "xlsx"] },
  { kind: "withdrawals", label: "Withdrawals", finance: true, formats: ["csv"] },
];
const FORMAT_LABEL: Record<string, string> = { pdf: "PDF", xlsx: "Excel", csv: "CSV" };

const iso = (d: Date) => d.toISOString().slice(0, 10);

function Plans({ id, value, onChange }: { id: string; value: string; onChange: (v: string) => void }) {
  const q = useTab<{ plans: InvestorPlan[] }>(id, "installments");
  const plans = q.data?.plans ?? [];
  if (q.isLoading) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (plans.length === 0) return <p className="text-sm text-muted-foreground">No installment plan.</p>;
  return (
    <div className="space-y-1">
      <Label htmlFor="st-plan">Plan</Label>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id="st-plan" className="w-64 h-9">
          <SelectValue placeholder="Choose a plan" />
        </SelectTrigger>
        <SelectContent>
          {plans.map((p) => (
            <SelectItem key={p.id} value={p.id}>
              <bdi>{p.property_title ?? p.id}</bdi>
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

export default function InvestorStatements({ id, me }: { id: string; me: CcMe }) {
  const finance = (me.areas.finance?.access ?? "none") !== "none";
  const kinds = KINDS.filter((k) => finance || !k.finance);
  const today = new Date();
  const [kind, setKind] = useState<StatementKind>(kinds[0].kind);
  const [format, setFormat] = useState("pdf");
  const [start, setStart] = useState(iso(new Date(Date.UTC(today.getUTCFullYear(), 0, 1))));
  const [end, setEnd] = useState(iso(today));
  const [plan, setPlan] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const chosen = KINDS.find((k) => k.kind === kind) ?? kinds[0];
  const fmt = chosen.formats.includes(format) ? format : chosen.formats[0];
  const ready = kind === "installments" ? plan !== "" : start !== "" && end !== "";

  const download = async () => {
    setBusy(true);
    setError(null);
    try {
      const blob = await ccApi.investorStatement(id, kind, {
        format: fmt,
        ...(kind === "installments" ? { plan_id: plan } : { start, end }),
      });
      const span = kind === "installments" ? plan.slice(0, 8) : `${start}_${end}`;
      saveBlob(blob, `${kind}-statement-${id.slice(0, 8)}-${span}.${fmt}`);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Statements</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-end gap-3">
          <div className="space-y-1">
            <Label htmlFor="st-kind">Statement</Label>
            <Select value={kind} onValueChange={(v) => setKind(v as StatementKind)}>
              <SelectTrigger id="st-kind" className="w-48 h-9">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {kinds.map((k) => (
                  <SelectItem key={k.kind} value={k.kind}>
                    {k.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          {kind === "installments" ? (
            <Plans id={id} value={plan} onChange={setPlan} />
          ) : (
            <>
              <div className="space-y-1">
                <Label htmlFor="st-start">From (UTC)</Label>
                <Input id="st-start" type="date" className="h-9 w-40" value={start} onChange={(e) => setStart(e.target.value)} />
              </div>
              <div className="space-y-1">
                <Label htmlFor="st-end">To (UTC)</Label>
                <Input id="st-end" type="date" className="h-9 w-40" value={end} onChange={(e) => setEnd(e.target.value)} />
              </div>
            </>
          )}
          {chosen.formats.length > 1 && (
            <div className="space-y-1">
              <Label htmlFor="st-format">File</Label>
              <Select value={fmt} onValueChange={setFormat}>
                <SelectTrigger id="st-format" className="w-28 h-9">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {chosen.formats.map((f) => (
                    <SelectItem key={f} value={f}>
                      {FORMAT_LABEL[f]}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          )}
          <Button size="sm" onClick={download} disabled={!ready || busy} className="h-9">
            <Download className="h-4 w-4 me-1" aria-hidden="true" />
            {busy ? "Preparing…" : "Download"}
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">The download is written to the audit log.</p>
        {error && <p className="text-sm text-destructive">{error}</p>}
      </CardContent>
    </Card>
  );
}
