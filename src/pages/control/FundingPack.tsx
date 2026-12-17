/** S-57 (P6-6, P6-7; REQ-116 … REQ-119): the funding pack. A dated pack of the platform's
 * figures, prepared in the background like any report: the internal one in detail, the
 * external one in totals only and checked for personal data before it is made. Approved in
 * Downloads, it is kept in Approved reports with its date and fingerprint. */
import { useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ccApi, type CcMe, type ExportFormat } from "@/lib/controlApi";
import { countryOptions } from "@/lib/residence";
import { errorText } from "./fileFormat";
import { PageHero } from "./PageHero";

const SECTIONS = [
  "Growth, sales, collection and revenue",
  "Property portfolio",
  "Investor activity",
  "Installments and arrears",
  "Secondary market, liquidity and brokerage",
  "Costs, service providers and technical commitments",
  "Financial reconciliation",
  "Ownership reconciliation",
];
const ATTACHMENTS = [
  "Indicator definitions and their sources (S-50)",
  "Data still being completed (S-51)",
  "Index of the operational documents behind the figures",
];

const iso = (d: Date) => d.toISOString().slice(0, 10);

/** The day a year before ``day`` (the first day of the year that ends on it). */
function yearBefore(day: string): string {
  const d = new Date(`${day}T00:00:00Z`);
  d.setUTCFullYear(d.getUTCFullYear() - 1);
  d.setUTCDate(d.getUTCDate() + 1);
  return iso(d);
}

export default function FundingPack({ me }: { me?: CcMe }) {
  const today = iso(new Date());
  const [end, setEnd] = useState(today);
  const [start, setStart] = useState(yearBefore(today));
  const [country, setCountry] = useState("all");
  const [test, setTest] = useState(false);
  const [busy, setBusy] = useState("");
  if (!me?.areas.reports?.export) {
    return (
      <p className="text-muted-foreground">
        Your role does not download from this part of the Control Center.
      </p>
    );
  }
  const take = async (kind: "internal" | "external", format: ExportFormat) => {
    setBusy(`${kind}-${format}`);
    try {
      await ccApi.fundingPack(kind, { start, end, country, includeTest: test }, format);
      toast.success("The report is being prepared.", {
        description: "You will find the file under Downloads.",
        action: {
          label: "Open Downloads",
          onClick: () => window.location.assign("/control-center/downloads"),
        },
      });
    } catch (e) {
      toast.error(errorText(e));
    } finally {
      setBusy("");
    }
  };
  const bad = !start || !end || start > end;
  return (
    <div className="space-y-6 max-w-4xl">
      <PageHero>
        <div>
          <h1 className="text-2xl font-semibold">Funding pack</h1>
          <p className="text-sm text-muted-foreground mt-1">
            A dated pack of the platform&apos;s figures for a funding or due diligence review. The
            reference date ends the period it covers; a figure of what stands now is as at the
            moment the file is made, and the file says so.
          </p>
        </div>
      </PageHero>

      <div className="grid gap-4 sm:grid-cols-2">
        <section className="rounded-lg border p-4 space-y-2">
          <h2 className="font-medium">What it holds</h2>
          <ul className="list-disc ps-5 text-sm space-y-1">
            {SECTIONS.map((s) => (
              <li key={s}>{s}</li>
            ))}
          </ul>
          <h3 className="font-medium text-sm pt-2">Attached</h3>
          <ul className="list-disc ps-5 text-sm space-y-1">
            {ATTACHMENTS.map((s) => (
              <li key={s}>{s}</li>
            ))}
          </ul>
        </section>
        <section className="rounded-lg border p-4 space-y-2 text-sm">
          <h2 className="font-medium">Two versions</h2>
          <p>
            <span className="font-medium">Internal (R-25):</span> in detail: each listing, each
            document and each approved report by name, the reconciliation checks one by one.
          </p>
          <p>
            <span className="font-medium">External (R-26):</span> totals only, for a reader outside
            the platform. No name, email, bank account, phone number, record id or link: the file
            is checked for them before it is made, and refused if any is found.
          </p>
          <p className="text-muted-foreground">
            Approve a pack in Downloads to keep it for good, with its date and fingerprint, in{" "}
            <Link className="underline" to="/control-center/archive">
              Approved reports
            </Link>
            .
          </p>
        </section>
      </div>

      <section className="rounded-lg border p-4 space-y-4">
        <h2 className="font-medium">The scope</h2>
        <div className="grid gap-3 sm:grid-cols-3">
          <label className="space-y-1 text-sm">
            <span className="block text-muted-foreground">From</span>
            <Input
              type="date"
              dir="ltr"
              value={start}
              max={end}
              onChange={(e) => setStart(e.target.value)}
            />
          </label>
          <label className="space-y-1 text-sm">
            <span className="block text-muted-foreground">Reference date</span>
            <Input
              type="date"
              dir="ltr"
              value={end}
              max={today}
              onChange={(e) => setEnd(e.target.value)}
            />
          </label>
          <label className="space-y-1 text-sm">
            <span className="block text-muted-foreground">Country of the property</span>
            <select
              className="w-full rounded-md border bg-background px-2 py-2 text-sm"
              value={country}
              onChange={(e) => setCountry(e.target.value)}
            >
              <option value="all">Every country</option>
              {countryOptions().map((c) => (
                <option key={c.code} value={c.code}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={test} onChange={(e) => setTest(e.target.checked)} />
          <span>Show test data</span>
        </label>
        {bad && <p className="text-sm text-destructive">The period is not valid.</p>}
        <div className="grid gap-3 sm:grid-cols-2">
          {(["internal", "external"] as const).map((kind) => (
            <div key={kind} className="space-y-2" data-pack={kind}>
              <p className="text-sm font-medium">
                {kind === "internal" ? "The internal pack (R-25)" : "The external pack (R-26)"}
              </p>
              <div className="flex flex-wrap gap-2">
                {(["pdf", "xlsx"] as const).map((format) => (
                  <Button
                    key={format}
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={bad || busy !== ""}
                    onClick={() => take(kind, format)}
                  >
                    {format === "pdf" ? "Prepare as PDF" : "Prepare as Excel"}
                  </Button>
                ))}
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
