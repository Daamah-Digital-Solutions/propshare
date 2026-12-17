import { FormEvent, useState } from "react";
import { Link } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Download, Search } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError } from "@/lib/api";
import { saveBlob } from "@/lib/certificates";
import {
  ccApi,
  type CcMe,
  type InvestorFilters,
  type InvestorSegment,
} from "@/lib/controlApi";
import { countryName } from "@/lib/residence";
import { cn } from "@/lib/utils";
import { day } from "./fileFormat";
import { Pick } from "./fileParts";
import { PageHero } from "./PageHero";

const PAGE = 50;

const KYC_LABEL: Record<string, string> = {
  verified: "Verified",
  submitted: "Submitted",
  rejected: "Rejected",
  pending: "Not started",
  none: "No check",
};

const SOURCE_LABEL: Record<string, string> = {
  email: "Email",
  google: "Google",
  apple: "Apple",
  staff: "Opened by staff",
};

const errorText = (e: unknown) => (e instanceof ApiError ? e.message : "That did not work. Try again.");

export default function Investors({ me }: { me: CcMe }) {
  const [filters, setFilters] = useState<InvestorFilters>({});
  const [text, setText] = useState("");
  const [segment, setSegment] = useState<InvestorSegment>("registered");
  const [offset, setOffset] = useState(0);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const canExport = me.areas.parties?.export === true;
  const personal = me.sees.includes("personal");

  const counts = useQuery({
    queryKey: ["cc", "investors", "counts", filters],
    queryFn: () => ccApi.investorCounts(filters),
    placeholderData: keepPreviousData,
  });
  const page = useQuery({
    queryKey: ["cc", "investors", "list", filters, segment, offset],
    queryFn: () => ccApi.investors(filters, segment, offset, PAGE),
    placeholderData: keepPreviousData,
  });
  const facets = useQuery({ queryKey: ["cc", "investors", "facets"], queryFn: ccApi.investorFacets });

  const set = (patch: InvestorFilters) => {
    setFilters((f) => ({ ...f, ...patch }));
    setOffset(0);
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    set({ q: text.trim() || undefined });
  };
  const open = (s: InvestorSegment) => {
    setSegment(s);
    setOffset(0);
  };
  const download = async () => {
    setDownloadError(null);
    try {
      const stamp = new Date().toISOString().slice(0, 10);
      saveBlob(await ccApi.investorsCsv(filters, segment), `investors-${segment}-${stamp}.csv`);
    } catch (e) {
      setDownloadError(errorText(e));
    }
  };

  // the list shown is still the one before a change (a new card, filter or page): say so, and
  // keep the download and paging off until the list asked for arrives
  const stale = page.isPlaceholderData || (page.data !== undefined && page.data.segment !== segment);
  const total = stale ? 0 : (page.data?.total ?? 0);
  const chosen = counts.data?.counts.find((c) => c.segment === segment);
  return (
    <div className="space-y-6">
      <PageHero>
        <div>
          <h1 className="text-2xl font-semibold">Investors</h1>
          <p className="text-sm text-muted-foreground">
            Each number opens the investors it counts, with the same filters.
            {counts.data?.test_excluded !== false && " Test accounts are left out."}
            {counts.data?.closed_excluded !== false && " Closed accounts are left out."}
          </p>
        </div>
      </PageHero>

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {counts.data?.counts.map((c) => (
          <button
            key={c.segment}
            type="button"
            onClick={() => open(c.segment)}
            aria-pressed={segment === c.segment}
            className={cn(
              "text-start rounded-lg border bg-card p-4 transition-colors hover:border-primary",
              segment === c.segment && "border-primary ring-1 ring-primary",
            )}
          >
            <div className="text-sm text-muted-foreground">
              {c.label} <span translate="no">({c.key})</span>
            </div>
            <div className="text-3xl font-semibold mt-1">{c.value.toLocaleString()}</div>
            <p className="text-xs text-muted-foreground mt-2">{c.definition}</p>
          </button>
        ))}
      </div>
      {counts.error && <p className="text-sm text-destructive">{errorText(counts.error)}</p>}

      <Card>
        <CardContent className="pt-6 space-y-4">
          <div className="flex flex-wrap items-end gap-3">
            <form onSubmit={submit} className="space-y-1">
              <Label htmlFor="inv-q">{personal ? "Name, email or phone" : "Account id"}</Label>
              <div className="flex gap-2">
                <Input id="inv-q" value={text} onChange={(e) => setText(e.target.value)} className="w-56 h-9" />
                <Button type="submit" size="sm" variant="secondary" aria-label="Search">
                  <Search className="h-4 w-4" aria-hidden="true" />
                </Button>
              </div>
            </form>
            <Pick
              id="inv-country"
              label="Country of residence"
              value={filters.country}
              onChange={(v) => set({ country: v })}
              options={[
                ...(facets.data?.countries ?? []).map((c) => ({ value: c, label: countryName(c) })),
                { value: "none", label: "Not given" },
              ]}
            />
            <Pick
              id="inv-kyc"
              label="Identity check"
              value={filters.kyc}
              onChange={(v) => set({ kyc: v })}
              options={(facets.data?.kyc ?? []).map((k) => ({ value: k, label: KYC_LABEL[k] ?? k }))}
            />
            <Pick
              id="inv-source"
              label="Signed up through"
              value={filters.source}
              onChange={(v) => set({ source: v })}
              options={[
                ...(facets.data?.sources ?? []).map((s) => ({ value: s, label: SOURCE_LABEL[s] ?? s })),
                { value: "none", label: "Not known" },
              ]}
            />
            <Pick
              id="inv-broker"
              label="Broker"
              value={filters.broker}
              onChange={(v) => set({ broker: v })}
              options={(facets.data?.brokers ?? []).map((b) => ({
                value: b.id,
                label: b.name || b.email || b.id,
              }))}
            />
            <label className="flex items-center gap-2 text-sm h-9">
              <Checkbox
                checked={filters.include_test === true}
                onCheckedChange={(v) => set({ include_test: v === true || undefined })}
              />
              Include test accounts
            </label>
            <label className="flex items-center gap-2 text-sm h-9">
              <Checkbox
                checked={filters.include_closed === true}
                onCheckedChange={(v) => set({ include_closed: v === true || undefined })}
              />
              Include closed accounts
            </label>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="font-medium">
                {chosen?.label ?? ""}{" "}
                {!stale && (
                  <span className="text-muted-foreground font-normal">({total.toLocaleString()})</span>
                )}
              </h2>
              {chosen && <p className="text-xs text-muted-foreground">{chosen.definition}</p>}
            </div>
            {canExport && (
              <Button size="sm" variant="outline" onClick={download} disabled={total === 0}>
                <Download className="h-4 w-4 me-2" aria-hidden="true" />
                Download CSV
              </Button>
            )}
          </div>
          {downloadError && <p className="text-sm text-destructive">{downloadError}</p>}
          {page.error && <p className="text-sm text-destructive">{errorText(page.error)}</p>}
          {facets.error && <p className="text-sm text-destructive">{errorText(facets.error)}</p>}
          {(page.isLoading || stale) && <p className="text-sm text-muted-foreground">Loading…</p>}

          <div className={cn("overflow-x-auto transition-opacity", stale && "opacity-40")} aria-busy={stale}>
            <table className="w-full text-sm">
              <thead>
                <tr className="text-muted-foreground border-b">
                  <th className="text-start font-medium py-2 pe-4">Investor</th>
                  <th className="text-start font-medium py-2 pe-4">Country</th>
                  <th className="text-start font-medium py-2 pe-4">Identity check</th>
                  <th className="text-start font-medium py-2 pe-4">Signed up through</th>
                  <th className="text-start font-medium py-2 pe-4">Broker</th>
                  <th className="text-start font-medium py-2">Joined (UTC)</th>
                </tr>
              </thead>
              <tbody>
                {page.data?.rows.map((r) => (
                  <tr key={r.id} className="border-b last:border-0 align-top">
                    <td className="py-2 pe-4">
                      <div className="flex flex-wrap items-center gap-2">
                        <Link to={`/control-center/investors/${r.id}`} className="font-medium hover:underline">
                          <bdi translate="no">{r.name || r.email || r.id}</bdi>
                        </Link>
                        {r.holding && <Badge variant="secondary">Holding</Badge>}
                        {r.bought && !r.holding && <Badge variant="outline">Bought</Badge>}
                        {r.closed && <Badge variant="outline">Closed</Badge>}
                        {r.test && <Badge variant="outline">Test data</Badge>}
                      </div>
                      {r.name && r.email && (
                        <div className="text-xs text-muted-foreground" translate="no" dir="ltr">
                          {r.email}
                        </div>
                      )}
                    </td>
                    <td className="py-2 pe-4">{r.country ? countryName(r.country) : "—"}</td>
                    <td className="py-2 pe-4">{KYC_LABEL[r.kyc] ?? r.kyc}</td>
                    <td className="py-2 pe-4">{r.source ? (SOURCE_LABEL[r.source] ?? r.source) : "—"}</td>
                    <td className="py-2 pe-4">
                      <bdi translate="no">{r.broker ? r.broker.name || r.broker.email : "—"}</bdi>
                    </td>
                    <td className="py-2">{day(r.joined_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {page.data && page.data.rows.length === 0 && (
              <p className="text-sm text-muted-foreground py-4">No investor matches these filters.</p>
            )}
          </div>

          <div className="flex items-center justify-between">
            <span className="text-xs text-muted-foreground" dir="ltr">
              {total > 0 && `${offset + 1}–${Math.min(offset + PAGE, total)} / ${total.toLocaleString()}`}
            </span>
            <div className="flex gap-2">
              <Button
                size="sm"
                variant="outline"
                disabled={stale || offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE))}
              >
                Previous
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={offset + PAGE >= total}
                onClick={() => setOffset(offset + PAGE)}
              >
                Next
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
