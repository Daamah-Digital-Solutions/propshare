/** S-41: the certificates register and its watchlist (R-20). */
import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { saveBlob } from "@/lib/certificates";
import {
  ccApi,
  type CcMe,
  type CertificateRow,
  type CertFilters,
  type CertPayment,
  type CertState,
  type WatchKind,
} from "@/lib/controlApi";
import { cn } from "@/lib/utils";
import { day, errorText, money } from "./fileFormat";
import { Figure, Person, Pick, Shown, State, Table } from "./fileParts";
import { CERT_PAYMENT_WORD, CERT_SOURCE_WORD, CERT_STATE_WORD, WATCH_WORD, WHY_WORD } from "./certificateWords";
import { PageHero } from "./PageHero";

const row = "border-b last:border-0 align-top";
const cell = "py-2 pe-4";
const usd = (v: string) => <span dir="ltr">{money(v, "USD")}</span>;
const STATES: CertState[] = ["valid", "superseded", "revoked", "all"];
const PAYMENTS: CertPayment[] = ["final", "provisional", "unknown"];
const KINDS: WatchKind[] = ["missing", "outdated", "no_units"];

function Pills<T extends string>({
  keys,
  value,
  onChange,
  label,
  counts,
}: {
  keys: readonly T[];
  value: T | undefined;
  onChange: (v: T) => void;
  label: Record<string, string>;
  counts?: Partial<Record<T, number>>;
}) {
  return (
    <div className="flex flex-wrap gap-2">
      {keys.map((k) => (
        <button
          key={k}
          type="button"
          aria-pressed={value === k}
          onClick={() => onChange(k)}
          className={cn("rounded-md border px-3 py-1.5 text-sm hover:border-primary", value === k && "border-primary bg-primary/10")}
        >
          {label[k] ?? k} {counts && <span className="text-muted-foreground">({counts[k] ?? 0})</span>}
        </button>
      ))}
    </div>
  );
}

function Source({ c }: { c: CertificateRow }) {
  if (!c.source_type) return <span className="text-muted-foreground">—</span>;
  const label = CERT_SOURCE_WORD[c.source_type] ?? c.source_type;
  if (c.source_type === "secondary_trade" && c.source_id) {
    return (
      <Link to={`/control-center/secondary/trades/${c.source_id}`} className="hover:underline">
        {label}
      </Link>
    );
  }
  return <>{label}</>;
}

export default function Certificates({ me }: { me: CcMe }) {
  const [filters, setFilters] = useState<CertFilters>({ state: "valid" });
  const [kind, setKind] = useState<WatchKind>("missing");
  const [error, setError] = useState<string | null>(null);
  const reg = useQuery({ queryKey: ["cc", "certificates", filters], queryFn: () => ccApi.certificates(filters) });
  const watch = useQuery({
    queryKey: ["cc", "watchlist", kind, filters.includeTest === true, filters.property],
    queryFn: () => ccApi.watchlist(kind, filters.includeTest === true, filters.property),
  });
  const canDownload = me.areas.after_sales?.export === true;
  const d = reg.data;
  const download = async () => {
    setError(null);
    try {
      saveBlob(await ccApi.certificatesCsv(filters), "certificates.csv");
    } catch (e) {
      setError(errorText(e));
    }
  };
  return (
    <div className="space-y-6">
      <PageHero>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold">Certificates</h1>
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
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={filters.includeTest === true}
          onChange={(e) => setFilters({ ...filters, includeTest: e.target.checked })}
        />
        Show test data
      </label>
      <Pick
        id="cert-property"
        label="Property"
        value={filters.property}
        onChange={(v) => setFilters({ ...filters, property: v })}
        options={(d?.properties ?? []).map((p) => ({ value: p.id, label: p.title }))}
      />

      <h2 className="text-lg font-medium">Watchlist</h2>
      <p className="text-xs text-muted-foreground">
        A certificate is issued the moment units change hands. One that could not be issued then is issued when the
        holder opens Certificates; these lists show what is waiting.
      </p>
      <Pills<WatchKind> keys={KINDS} value={kind} onChange={setKind} label={WATCH_WORD} counts={watch.data?.counts} />
      <State q={watch} empty={watch.data?.rows.length === 0} />
      {watch.data && watch.data.rows.length > 0 && (
        <>
          <Shown shown={watch.data.rows.length} total={watch.data.total} />
          <Table head={["Holder", "Property", "Units held", "Certificate", "Units on it", "Why"]}>
            {watch.data.rows.map((x) => (
              <tr key={`${x.holder?.id}-${x.property_id}`} className={row}>
                <td className={cell}>
                  <Person me={me} who={x.holder} />
                </td>
                <td className={cell}>
                  <Link to={`/control-center/properties/${x.property_id}`} className="hover:underline">
                    <bdi translate="no">{x.property ?? x.property_id}</bdi>
                  </Link>
                </td>
                <td className={cell}>{x.units_held}</td>
                <td className={cell} translate="no" dir="ltr">
                  {x.certificate?.number ?? "—"}
                </td>
                <td className={cell}>{x.certificate?.units ?? "—"}</td>
                <td className={cell}>{x.why.length ? x.why.map((w) => WHY_WORD[w] ?? w).join(" · ") : "—"}</td>
              </tr>
            ))}
          </Table>
        </>
      )}

      <h2 className="text-lg font-medium">Certificates register</h2>
      {d && (
        <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
          <Figure label={CERT_STATE_WORD.valid} value={d.counts.valid} />
          <Figure label={CERT_STATE_WORD.superseded} value={d.counts.superseded} />
          <Figure label={CERT_STATE_WORD.revoked} value={d.counts.revoked} />
          <Figure label="Valid and final" value={d.valid_by_payment.final} />
          <Figure label="Valid and provisional" value={d.valid_by_payment.provisional} />
          <Figure label="Verified at least once" value={d.verified_once_or_more} />
        </div>
      )}
      <Pills<CertState>
        keys={STATES}
        value={filters.state}
        onChange={(state) => setFilters({ ...filters, state })}
        label={CERT_STATE_WORD}
        counts={d?.counts}
      />
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="text-muted-foreground">Final or provisional:</span>
        <Pills<CertPayment>
          keys={PAYMENTS}
          value={filters.payment}
          onChange={(payment) => setFilters({ ...filters, payment: filters.payment === payment ? undefined : payment })}
          label={CERT_PAYMENT_WORD}
        />
      </div>
      <State q={reg} empty={d?.rows.length === 0} />
      {d && d.rows.length > 0 && (
        <>
          <Shown shown={d.rows.length} total={d.total} />
          <Table
            head={[
              "Number",
              "Holder",
              "Property",
              "Units",
              "Ownership share",
              "Value",
              "State",
              "Final or provisional",
              "Comes from",
              "Issued (UTC)",
              "Verifications",
            ]}
          >
            {d.rows.map((c) => (
              <tr key={c.id} className={row}>
                <td className={cell} translate="no" dir="ltr">
                  {c.number}
                </td>
                <td className={cell}>
                  <Person me={me} who={c.holder} />
                </td>
                <td className={cell}>
                  <Link to={`/control-center/properties/${c.property_id}`} className="hover:underline">
                    <bdi translate="no">{c.property}</bdi>
                  </Link>
                </td>
                <td className={cell}>{c.units}</td>
                <td className={cell} dir="ltr">
                  {c.ownership}
                </td>
                <td className={cell}>{usd(c.value)}</td>
                <td className={cell}>
                  {c.state === "valid" ? (
                    CERT_STATE_WORD.valid
                  ) : (
                    <Badge variant="outline" title={c.revocation_reason ?? undefined}>
                      {CERT_STATE_WORD[c.state]}
                    </Badge>
                  )}
                </td>
                <td className={cell}>{CERT_PAYMENT_WORD[c.payment] ?? c.payment}</td>
                <td className={cell}>
                  <Source c={c} />
                </td>
                <td className={cell}>{day(c.issued_at)}</td>
                <td className={cell}>
                  {c.verifications}
                  {c.last_verified_at && <span className="text-xs text-muted-foreground"> · {day(c.last_verified_at)}</span>}
                </td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </div>
  );
}
