/** S-18: the property list with its counts; each count opens the listings it counts. */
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
import { saveBlob } from "@/lib/certificates";
import { ccApi, type CcMe, type PropertyFilters, type PropertySegment } from "@/lib/controlApi";
import { countryName } from "@/lib/residence";
import { cn } from "@/lib/utils";
import { errorText, money } from "./fileFormat";
import { Figure, Pick } from "./fileParts";
import { BUILD_STATE, LISTING_STATE } from "./propertyWords";
import { PageHero } from "./PageHero";

const PAGE = 50;

export default function Properties({ me }: { me: CcMe }) {
  const [filters, setFilters] = useState<PropertyFilters>({});
  const [text, setText] = useState("");
  const [segment, setSegment] = useState<PropertySegment>("all");
  const [offset, setOffset] = useState(0);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const canExport = me.areas.properties?.export === true;

  const counts = useQuery({
    queryKey: ["cc", "properties", "counts", filters],
    queryFn: () => ccApi.propertyCounts(filters),
    placeholderData: keepPreviousData,
  });
  const page = useQuery({
    queryKey: ["cc", "properties", "list", filters, segment, offset],
    queryFn: () => ccApi.properties(filters, segment, offset, PAGE),
    placeholderData: keepPreviousData,
  });
  const facets = useQuery({ queryKey: ["cc", "properties", "facets"], queryFn: ccApi.propertyFacets });

  const set = (patch: PropertyFilters) => {
    setFilters((f) => ({ ...f, ...patch }));
    setOffset(0);
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    set({ q: text.trim() || undefined });
  };
  const open = (s: PropertySegment) => {
    setSegment(s);
    setOffset(0);
  };
  const download = async () => {
    setDownloadError(null);
    try {
      const stamp = new Date().toISOString().slice(0, 10);
      saveBlob(await ccApi.propertiesCsv(filters, segment), `properties-${segment}-${stamp}.csv`);
    } catch (e) {
      setDownloadError(errorText(e));
    }
  };

  const stale = page.isPlaceholderData || (page.data !== undefined && page.data.segment !== segment);
  const total = stale ? 0 : (page.data?.total ?? 0);
  const chosen = counts.data?.counts.find((c) => c.segment === segment);
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-2xl font-semibold">Properties</h1>
            <p className="text-sm text-muted-foreground">
              Each number opens the listings it counts, with the same filters.
              {counts.data?.test_excluded !== false && " Test listings are left out."}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button asChild variant="outline" size="sm">
              <Link to="/control-center/projects">Projects</Link>
            </Button>
            <Button asChild variant="outline" size="sm">
              <Link to="/control-center/developers">Developers</Link>
            </Button>
            <Button asChild variant="outline" size="sm">
              <Link to="/control-center/owners">Property owners</Link>
            </Button>
            <Button asChild variant="outline" size="sm">
              <Link to="/control-center/owner-submissions">Listing submissions</Link>
            </Button>
          </div>
        </div>
      </PageHero>

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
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

      {counts.data && (
        <div className="grid gap-3 lg:grid-cols-3">
          <Card>
            <CardContent className="pt-4 space-y-2">
              <h2 className="text-sm font-medium">By listing state</h2>
              <ul className="text-sm space-y-1">
                {counts.data.by_status.map((s) => (
                  <li key={s.status} className="flex justify-between gap-2">
                    <button type="button" className="hover:underline" onClick={() => set({ status: s.status })}>
                      {LISTING_STATE[s.status] ?? s.label}
                    </button>
                    <span>{s.value.toLocaleString()}</span>
                  </li>
                ))}
              </ul>
            </CardContent>
          </Card>
          <Card>
            <CardContent className="pt-4 space-y-2">
              <h2 className="text-sm font-medium">By construction state</h2>
              <ul className="text-sm space-y-1">
                {counts.data.by_construction.map((s) => (
                  <li key={s.status} className="flex justify-between gap-2">
                    <button
                      type="button"
                      className="hover:underline"
                      onClick={() => set({ construction: s.status })}
                    >
                      {BUILD_STATE[s.status] ?? s.label}
                    </button>
                    <span>{s.value.toLocaleString()}</span>
                  </li>
                ))}
              </ul>
            </CardContent>
          </Card>
          <div className="space-y-2">
            {counts.data.offered.length === 0 ? (
              <Figure label="Value on offer (K-11)" value="—" />
            ) : (
              counts.data.offered.map((o) => (
                <Figure
                  key={o.currency}
                  label="Value on offer (K-11)"
                  value={<span dir="ltr">{money(o.value, o.currency)}</span>}
                />
              ))
            )}
            <p className="text-xs text-muted-foreground">
              The total value of the published listings, per currency.
            </p>
          </div>
        </div>
      )}

      <Card>
        <CardContent className="pt-6 space-y-4">
          <div className="flex flex-wrap items-end gap-3">
            <form onSubmit={submit} className="space-y-1">
              <Label htmlFor="prop-q">Name, address or id</Label>
              <div className="flex gap-2">
                <Input id="prop-q" value={text} onChange={(e) => setText(e.target.value)} className="w-56 h-9" />
                <Button type="submit" size="sm" variant="secondary" aria-label="Search">
                  <Search className="h-4 w-4" aria-hidden="true" />
                </Button>
              </div>
            </form>
            <Pick
              id="prop-status"
              label="Listing state"
              value={filters.status}
              onChange={(v) => set({ status: v })}
              options={(facets.data?.statuses ?? []).map((s) => ({
                value: s.value,
                label: LISTING_STATE[s.value] ?? s.label,
              }))}
            />
            <Pick
              id="prop-build"
              label="Construction state"
              value={filters.construction}
              onChange={(v) => set({ construction: v })}
              options={(facets.data?.construction ?? []).map((s) => ({
                value: s.value,
                label: BUILD_STATE[s.value] ?? s.label,
              }))}
            />
            <Pick
              id="prop-country"
              label="Country"
              value={filters.country}
              onChange={(v) => set({ country: v })}
              options={[
                ...(facets.data?.countries ?? []).map((c) => ({ value: c, label: countryName(c) })),
                { value: "none", label: "Not given" },
              ]}
            />
            <Pick
              id="prop-developer"
              label="Developer"
              value={filters.developer}
              onChange={(v) => set({ developer: v })}
              options={[
                ...(facets.data?.developers ?? []).map((d) => ({ value: d.id, label: d.name })),
                { value: "none", label: "None" },
              ]}
            />
            <Pick
              id="prop-project"
              label="Project"
              value={filters.project}
              onChange={(v) => set({ project: v })}
              options={[
                ...(facets.data?.projects ?? []).map((d) => ({ value: d.id, label: d.name })),
                { value: "none", label: "None" },
              ]}
            />
            <label className="flex items-center gap-2 text-sm h-9">
              <Checkbox
                checked={filters.include_test === true}
                onCheckedChange={(v) => set({ include_test: v === true || undefined })}
              />
              Include test listings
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
                  <th className="text-start font-medium py-2 pe-4">Property</th>
                  <th className="text-start font-medium py-2 pe-4">Listing state</th>
                  <th className="text-start font-medium py-2 pe-4">Construction state</th>
                  <th className="text-start font-medium py-2 pe-4">Total value</th>
                  <th className="text-start font-medium py-2 pe-4">Units sold</th>
                  <th className="text-start font-medium py-2 pe-4">Investors</th>
                  <th className="text-start font-medium py-2">Developer / project</th>
                </tr>
              </thead>
              <tbody>
                {page.data?.rows.map((r) => (
                  <tr key={r.id} className="border-b last:border-0 align-top">
                    <td className="py-2 pe-4">
                      <div className="flex flex-wrap items-center gap-2">
                        <Link to={`/control-center/properties/${r.id}`} className="font-medium hover:underline">
                          <bdi translate="no">{r.title}</bdi>
                        </Link>
                        {r.spv_document && <Badge variant="secondary">SPV on file</Badge>}
                        {r.test && <Badge variant="outline">Test data</Badge>}
                      </div>
                      <div className="text-xs text-muted-foreground">
                        <bdi translate="no">{r.location}</bdi>
                        {r.country && <span> · {countryName(r.country)}</span>}
                      </div>
                    </td>
                    <td className="py-2 pe-4">{LISTING_STATE[r.status] ?? r.status}</td>
                    <td className="py-2 pe-4">{BUILD_STATE[r.construction] ?? r.construction}</td>
                    <td className="py-2 pe-4" dir="ltr">
                      {money(r.total_value, r.currency)}
                    </td>
                    <td className="py-2 pe-4">
                      <span dir="ltr">
                        {r.sold_units.toLocaleString()} / {r.total_units.toLocaleString()}
                      </span>
                    </td>
                    <td className="py-2 pe-4">{r.investors.toLocaleString()}</td>
                    <td className="py-2">
                      <bdi translate="no">{r.developer?.name ?? "—"}</bdi>
                      {r.project && (
                        <div className="text-xs">
                          <Link to={`/control-center/projects/${r.project.id}`} className="hover:underline">
                            <bdi translate="no">{r.project.name}</bdi>
                          </Link>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {page.data && page.data.rows.length === 0 && (
              <p className="text-sm text-muted-foreground py-4">No listing matches these filters.</p>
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
                disabled={stale || offset + PAGE >= total}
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
