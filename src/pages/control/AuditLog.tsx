import { FormEvent, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Download, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { ApiError } from "@/lib/api";
import { saveBlob } from "@/lib/certificates";
import { ccApi, type AuditFilters, type CcMe } from "@/lib/controlApi";
import { plainDate } from "./fileFormat";
import { PageHero } from "./PageHero";

const PAGE = 50;

/** A long id cut to its first 8 characters; the entry shows it whole. */
const short = (id: string) => (id.length > 12 ? `${id.slice(0, 8)}…` : id);

/** Times in UTC, as the From / To days and the downloaded file are. */
const when = (iso: string) =>
  `${plainDate(
    new Date(iso).toLocaleString(undefined, {
      dateStyle: "medium",
      timeStyle: "medium",
      timeZone: "UTC",
    }),
  )} UTC`;

function Values({ title, value }: { title: string; value: unknown }) {
  return (
    <div className="min-w-0">
      <h3 className="text-sm font-medium mb-1">{title}</h3>
      {value === null || value === undefined ? (
        <p className="text-sm text-muted-foreground">Nothing recorded</p>
      ) : (
        <pre
          dir="ltr"
          translate="no"
          className="text-xs bg-muted rounded-md p-3 overflow-auto max-h-80 whitespace-pre-wrap break-all"
        >
          {JSON.stringify(value, null, 2)}
        </pre>
      )}
    </div>
  );
}

function Entry({ id, onClose }: { id: string | null; onClose: () => void }) {
  const { data, error, isLoading } = useQuery({
    queryKey: ["cc", "audit", "entry", id],
    queryFn: () => ccApi.auditEntry(id as string),
    enabled: !!id,
  });
  return (
    <Sheet open={!!id} onOpenChange={(open) => !open && onClose()}>
      <SheetContent className="w-full sm:max-w-2xl overflow-y-auto">
        <SheetHeader>
          <SheetTitle>Audit entry</SheetTitle>
        </SheetHeader>
        {isLoading && <p className="text-sm text-muted-foreground mt-4">Loading…</p>}
        {error && <p className="text-sm text-destructive mt-4">{(error as Error).message}</p>}
        {data && (
          <div className="mt-4 space-y-4">
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
              <dt className="text-muted-foreground">When</dt>
              <dd>{when(data.created_at)}</dd>
              <dt className="text-muted-foreground">Who</dt>
              <dd>
                {data.actor_email ?? data.actor_id ? (
                  <bdi translate="no">{data.actor_email ?? data.actor_id}</bdi>
                ) : (
                  "The platform"
                )}
              </dd>
              <dt className="text-muted-foreground">Action</dt>
              <dd translate="no">{data.action}</dd>
              <dt className="text-muted-foreground">Record</dt>
              <dd translate="no" className="break-all">
                {data.entity_type}
                {data.entity_id ? ` · ${data.entity_id}` : ""}
              </dd>
              <dt className="text-muted-foreground">IP</dt>
              <dd translate="no">{data.ip ?? "—"}</dd>
            </dl>
            <div className="grid gap-4 md:grid-cols-2">
              <Values title="Before" value={data.before} />
              <Values title="After" value={data.after} />
            </div>
          </div>
        )}
      </SheetContent>
    </Sheet>
  );
}

export default function AuditLog({ me }: { me: CcMe }) {
  const [draft, setDraft] = useState<AuditFilters>({});
  const [filters, setFilters] = useState<AuditFilters>({});
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const canExport = me.areas.audit?.export ?? false;

  const facets = useQuery({ queryKey: ["cc", "audit", "facets"], queryFn: ccApi.auditFacets });
  const page = useQuery({
    queryKey: ["cc", "audit", filters, offset],
    queryFn: () => ccApi.audit(filters, PAGE, offset),
    placeholderData: keepPreviousData,
  });

  const apply = (e: FormEvent) => {
    e.preventDefault();
    setFilters(draft);
    setOffset(0);
  };
  const set = (k: keyof AuditFilters) => (e: { target: { value: string } }) =>
    setDraft((d) => ({ ...d, [k]: e.target.value }));

  const download = async () => {
    setDownloading(true);
    setDownloadError(null);
    try {
      const stamp = new Date().toISOString().slice(0, 10);
      saveBlob(await ccApi.auditCsv(filters), `audit-log-${stamp}.csv`);
    } catch (err) {
      setDownloadError(err instanceof ApiError ? err.message : "The download did not start.");
    } finally {
      setDownloading(false);
    }
  };

  const total = page.data?.total ?? 0;
  const error = page.error instanceof ApiError ? page.error.message : page.error ? "Could not load the log." : null;

  return (
    <div className="space-y-4">
      <PageHero>
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div>
            <h1 className="text-2xl font-semibold">Audit log</h1>
            <p className="text-sm text-muted-foreground">
              Who did what, to which record, and when. Each entry keeps the values before and after.
            </p>
          </div>
          {canExport && (
            <Button variant="outline" onClick={download} disabled={downloading}>
              <Download className="h-4 w-4 me-2" aria-hidden="true" />
              Download CSV
            </Button>
          )}
        </div>
      </PageHero>
      {downloadError && <p className="text-sm text-destructive">{downloadError}</p>}

      <Card>
        <CardContent className="pt-6">
          <form onSubmit={apply} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="space-y-1">
              <Label htmlFor="audit-actor">Who (email or id)</Label>
              <Input id="audit-actor" value={draft.actor ?? ""} onChange={set("actor")} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="audit-action">Action</Label>
              <Input
                id="audit-action"
                list="audit-actions"
                value={draft.action ?? ""}
                onChange={set("action")}
              />
              <datalist id="audit-actions">
                {facets.data?.actions.map((a) => <option key={a} value={a} />)}
              </datalist>
            </div>
            <div className="space-y-1">
              <Label htmlFor="audit-type">Record type</Label>
              <Input
                id="audit-type"
                list="audit-types"
                value={draft.entity_type ?? ""}
                onChange={set("entity_type")}
              />
              <datalist id="audit-types">
                {facets.data?.entity_types.map((t) => <option key={t} value={t} />)}
              </datalist>
            </div>
            <div className="space-y-1">
              <Label htmlFor="audit-id">Record id</Label>
              <Input id="audit-id" value={draft.entity_id ?? ""} onChange={set("entity_id")} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="audit-from">From (UTC)</Label>
              <Input id="audit-from" type="date" value={draft.from ?? ""} onChange={set("from")} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="audit-to">To (UTC)</Label>
              <Input id="audit-to" type="date" value={draft.to ?? ""} onChange={set("to")} />
            </div>
            <div className="flex items-center gap-2 pt-6">
              <Checkbox
                id="audit-money"
                checked={!!draft.money}
                onCheckedChange={(v) => setDraft((d) => ({ ...d, money: v === true }))}
              />
              <Label htmlFor="audit-money">Money only (balance changes)</Label>
            </div>
            <div className="flex items-end gap-2">
              <Button type="submit">
                <Search className="h-4 w-4 me-2" aria-hidden="true" />
                Search
              </Button>
              <Button
                type="button"
                variant="ghost"
                onClick={() => {
                  setDraft({});
                  setFilters({});
                  setOffset(0);
                }}
              >
                Clear
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      {error ? (
        <p className="text-sm text-destructive">{error}</p>
      ) : (
        <Card>
          <CardContent className="pt-6 overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-muted-foreground border-b">
                  <th className="text-start font-medium py-2 pe-4">When</th>
                  <th className="text-start font-medium py-2 pe-4">Who</th>
                  <th className="text-start font-medium py-2 pe-4">Action</th>
                  <th className="text-start font-medium py-2">Record</th>
                </tr>
              </thead>
              <tbody>
                {page.data?.rows.map((r) => (
                  <tr
                    key={r.id}
                    className="border-b last:border-0 hover:bg-muted/50 cursor-pointer"
                    onClick={() => setOpen(r.id)}
                  >
                    <td className="py-2 pe-4 whitespace-nowrap">{when(r.created_at)}</td>
                    <td className="py-2 pe-4">
                      {r.actor_email ?? r.actor_id ? (
                        <bdi translate="no">{r.actor_email ?? r.actor_id}</bdi>
                      ) : (
                        "The platform"
                      )}
                    </td>
                    <td className="py-2 pe-4" translate="no">
                      <button type="button" className="text-primary hover:underline text-start">
                        {r.action}
                      </button>
                    </td>
                    <td className="py-2 whitespace-nowrap" translate="no" title={r.entity_id ?? undefined}>
                      {r.entity_type}
                      {r.entity_id ? ` · ${short(r.entity_id)}` : ""}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {page.isLoading && <p className="text-sm text-muted-foreground py-4">Loading…</p>}
            {page.data && page.data.rows.length === 0 && (
              <p className="text-sm text-muted-foreground py-4">No entries match these filters.</p>
            )}
            <div className="flex items-center justify-between gap-2 pt-4 text-sm">
              <span className="text-muted-foreground" data-total={total}>
                {total === 0
                  ? "0 entries"
                  : `${offset + 1}–${Math.min(offset + PAGE, total)} of ${total}`}
              </span>
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={offset === 0}
                  onClick={() => setOffset((o) => Math.max(0, o - PAGE))}
                >
                  Newer
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={offset + PAGE >= total}
                  onClick={() => setOffset((o) => o + PAGE)}
                >
                  Older
                </Button>
              </div>
            </div>
          </CardContent>
        </Card>
      )}
      <Entry id={open} onClose={() => setOpen(null)} />
    </div>
  );
}
